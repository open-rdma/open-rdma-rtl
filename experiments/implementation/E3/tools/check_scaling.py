"""Check slot-table semantics and M9 capacity traces, independently of cocotb."""
import argparse
import hashlib
import json
import random
from collections import Counter, deque
from pathlib import Path
import xml.etree.ElementTree as ET


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def slots(events):
    rng=random.Random(771)
    expected=[]
    config=[]
    for _ in range(3):
        entries=[3<<217 | rng.getrandbits(217) for i in range(16)]
        config.extend(enumerate(entries))
        expected.extend((s,entries[s]) for s in list(range(16))+[rng.randrange(16) for i in range(48)])
    queue=deque()
    latencies=[]
    observed=[]
    writes=[]
    for e in events:
        if e['event']=='write':
            require(not queue and len(observed)==64*(len(writes)//16),'configuration during read')
            writes.append((e['slot'],e['value']))
        elif e['event']=='issue':
            require(len(writes)==16*(1+(len(observed)+len(queue))//64),'wrong configuration generation')
            queue.append(e)
        elif e['event']=='read':
            issue=queue.popleft()
            require(issue['slot']==e['slot'] and issue['cycle']<e['cycle'],'out-of-order read')
            observed.append((e['slot'],e['value']))
            latencies.append(e['cycle']-issue['cycle'])
        else:
            raise ValueError('unexpected event')
    require(not queue and observed==expected and writes==config,'slot response/entry mismatch')
    return dict(writes=len(writes),reads=len(observed),min_response_cycles=min(latencies),
                max_response_cycles_with_stalls=max(latencies),
                semantic_sha256=hashlib.sha256(json.dumps(observed).encode()).hexdigest())


def journal(events,w):
    def rows(k):
        return [r for r in events if r['event']==k]
    n=w*4
    require(Counter(e['event'] for e in events)==Counter(wqeRegisterIn=4,wqeRegisterRespOut=4,
        packetReserveIn=n+4,packetGrantOut=n+4,allocation=n,sentEventIn=n,snapshotReqIn=4,
        snapshotHdrOut=4,snapshotEntryOut=n,feedbackIn=4,releaseOut=n,retire=n),'event coverage')
    releases=set()
    tags=set()
    for q in range(4):
        wr=rows('wqeRegisterRespOut')[q]
        handle=wr['recordHandle']
        require(wr['ok']==1 and handle==q,'initial record identity')
        hdr=rows('snapshotHdrOut')[q]
        require((hdr['qpn'],hdr['qpEpoch'],hdr['holeCount'],hdr['entryCount'],hdr['outstandingCount'],hdr['ackPsn'])==
                (q+10,1,w,w,w,0xfffffb),'incorrect wrap snapshot')
        for j in range(w+1):
            k=q*(w+1)+j
            req,grant=rows('packetReserveIn')[k],rows('packetGrantOut')[k]
            i=w if j==0 else j-1
            psn=(0xfffffc+i)&0xffffff
            require((req['qpn'],req['psn'],req['recordHandle'],req['packetIndex'])==(q+10,psn,handle,i)
                    and req['cycle']<grant['cycle'],'wrong reserve input')
            if j==0:
                require((grant['ok'],grant['reason'])==(0,3),'W+1 incorrectly accepted')
                continue
            idx=q*w+i
            tag=64+idx
            a,send,hole=rows('allocation')[idx],rows('sentEventIn')[idx],rows('snapshotEntryOut')[idx]
            require((grant['ok'],grant['replayHandle'],a['handle'],a['length'])==(1,tag,tag,128),'slot identity')
            require((send['qpn'],send['psn'],send['replayHandle'],send['recordHandle'])==(q+10,psn,tag,handle),'sent identity')
            require((hole['psn'],hole['record_handle'],hole['packet_index'],hole['message_offset'])==
                    (psn,handle,i,i*128),'hole metadata')
            require(a['cycle']<send['cycle']<hdr['cycle']<hole['cycle'],'snapshot order')
            releases.add((q+10,psn,handle))
            tags.add(tag)
    require(max(e['cycle'] for e in rows('snapshotEntryOut')) < min(e['cycle'] for e in rows('feedbackIn')),
            'did not fill all rows before ACK')
    require({(r['qpn'],r['psn'],r['recordHandle']) for r in rows('releaseOut')}==releases,'release set')
    require({r['handle'] for r in rows('retire')}==tags,'retire set')
    for q in range(4):
        ack=rows('feedbackIn')[q]
        require((ack['qpn'],ack['ackPsn'])==(10+q,(0xfffffc+w-1)&0xffffff),'cumulative ACK')
        require(all(e['cycle']>ack['cycle'] for e in rows('releaseOut') if e['qpn']==q+10),'early release')
        require(all(e['cycle']>ack['cycle'] for e in rows('retire') if (e['handle']-64)//w==q),'early retire')
    return dict(qps=4,window=w,allocated=n,invalid_window_rejections=4,releases=n,retire_requests=n)


def check(run):
    manifest=json.loads((run/'manifest.json').read_text())
    require(manifest['status']=='COMPLETED' and manifest['run_id']==run.name,'manifest')
    cfg=json.loads((run/'config.json').read_text())
    point=cfg['point']
    dut='rtl/'+cfg['top']+'.v'
    require({dut,'events.jsonl','config.json','simulation.log','results.xml'}<=set(manifest['artifacts']),'missing hashes')
    for name,digest in manifest['artifacts'].items():
        p=run/name
        require(p.resolve().is_relative_to(run.resolve()) and sha(p)==digest,name)
    xml=ET.parse(run/'results.xml')
    tests=list(xml.iter('testcase'))
    require(len(tests)==1 and tests[0].get('name')=='capacity' and
            not any(list(xml.iter(k)) for k in ('failure','error','skipped')),'JUnit')
    require('Traceback' not in (run/'simulation.log').read_text(),'traceback')
    events=[json.loads(x) for x in (run/'events.jsonl').read_text().splitlines()]
    require(events[-1]['event']=='terminal' and all(x['cycle']<=y['cycle'] for x,y in zip(events,events[1:])),'terminal/order')
    if point in ('register','bram'):
        require(('BRAM1 #(' in (run/dut).read_text())==(point=='bram'),'wrong storage primitive')
        metrics=slots(events[:-1])
    else:
        require(point in ('w8','w16') and cfg['window']==int(point[1:]),'capacity')
        if point=='w8':
            require(sha(run/'RetxStateManager.bsv')==cfg['source'],'variant source')
        metrics=journal(events[:-1],cfg['window'])
    return dict(run_id=run.name,status='PASS',functional_only=True,manifest_sha256=sha(run/'manifest.json'),**metrics)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs',type=Path,nargs='+')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    results=[]
    for run in args.runs:
        try:
            results.append(check(run))
        except Exception as exc:
            results.append(dict(run_id=run.name,status='FAIL',error=repr(exc)))
    with args.output.open('x') as f:
        json.dump(results,f,indent=2)
    print(json.dumps(results,indent=2))
    raise SystemExit(int(any(r['status']!='PASS' for r in results)))
