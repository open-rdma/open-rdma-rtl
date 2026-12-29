"""Independently reconcile BSC rule firings against the host-side ABI trace."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET


def need(condition, message):
    if not condition:
        raise ValueError(message)


def ledger(events, log):
    # BSC emits system tasks on the falling edge before the transfer.
    transfers = [(int(t)//1000 + 1, kind, int(tag), int(arg)) for t,kind,tag,arg in
                 re.findall(r'^OWNER (\d+) (\w+) (\d+) (\d+)\s*$', log, re.M)]
    need(len(transfers)==18, 'expected 4 allocations, 4 retire pairs, 2 fetches and 4 beats')
    need(len(events)>0 and events[-1]['event']=='terminal' and
         all(a['time_ns']<=b['time_ns'] for a,b in zip(events,events[1:])), 'terminal or time order')
    rows=[]
    records=set()
    for epoch in range(1,5):
        current=[x for x in events if x['epoch']==epoch]
        def all_of(name):
            return [x for x in current if x['event']==name]
        def one(name):
            matches=all_of(name)
            need(len(matches)==1, f'epoch {epoch}: {name} count')
            return matches[0]
        def time(name):
            return one(name)['time_ns']
        handle=one('wqeRegisterRespOut')['recordHandle']
        tag=one('packetGrantOut')['replayHandle']
        need(handle not in records and tag==epoch*64 and one('packetGrantOut')['ok']==1, 'generation mismatch')
        records.add(handle)
        release=one('releaseOut')
        need((release['recordHandle'],release['qpn'],release['qpEpoch'],release['psn'])==(handle,7,epoch,100),'wrong release')
        start=time('wqeRegisterIn')
        finish=time('reset_complete')
        segment=[r for r in transfers if start<=r[0]<=finish]
        kinds=['allocate','retire','retired']
        retry=epoch in (2,4)
        if retry:
            kinds[1:1]=['fetch','beat','beat']
        need([row[1] for row in segment]==kinds,'wrong transfer order')
        alloc,retire,ack=segment[0],segment[-2],segment[-1]
        need(alloc[2:]==(tag,256) and retire[2]==ack[2]==tag,'retirement identity')
        need(alloc[0]<=time('packetGrantOut')<time('reset')<time('releaseOut') and
             time('reset')<retire[0]<time('resume_ack')<=ack[0]<finish,'premature reset or retire')
        need(time('ack_blocked')-time('releaseOut')>=200 and one('ack_blocked')['cycles']==100,'short ACK block')
        if rows:
            need(start>rows[-1]['complete_ns'],'reuse before retirement')
        captured=all_of('capture')
        if epoch>1:
            need(captured[0]['tag']==tag-64 and captured[0]['data']==int('ee'*128,16) and
                 one('feedbackIn')['qpEpoch']==epoch-1,'missing stale generation control')
            captured=captured[1:]
            hdr=one('reportHeaderOut')
            need(hdr['hole_count']==1 and hdr['ack_psn']==99 and hdr['qp_epoch']==epoch and
                 one('reportEntryOut')['record_handle']==handle and one('notificationOut')['qpEpoch']==epoch,'old ACK or wrong snapshot')
        need([(x['tag'],x['index'],x['data']) for x in captured]==[(tag,i,int.from_bytes(bytes([2*epoch+i])*128,'big'))
             for i in range(1 if epoch==1 else 2)],'capture bytes')
        if epoch==3:
            need(time('reportHeaderOut')<time('reset')<time('reportEntryOut')<time('notificationOut'),'reset not between report endpoints')
        if retry:
            fetch,first,last=segment[1:4]
            need(fetch[2]==tag and first[2:]==(fetch[3],0) and last[2:]==(fetch[3],1),'fetch identity')
            need(fetch[0]<=time('reset') and time('resume_fetch')-time('reset')>=200 and
                 time('resume_fetch')<=first[0]<last[0]<retire[0],'lease retire order')
            need(one('lease_done')['tag']==tag and [(r['status'],r['resultSequence'],r['qpEpoch']) for r in all_of('resultOut')]==[(1,0,epoch),(2,1,epoch)], 'M11 result')
            need(one('m3DescOut')['requestId']==epoch and one('m3DescOut')['psn']==100,'descriptor')
            need([(b['data'],b['keep'],b['sop'],b['eop'],b['requestId']) for b in all_of('m3BeatOut')]==
                 [(x['data'],(1<<128)-1,1-i,i,epoch) for i,x in enumerate(captured)],'stale replay payload')
        else:
            need(not all_of('lease_done') and not all_of('resultOut') and not all_of('m3BeatOut'),'unexpected retry')
        rows.append(dict(epoch=epoch,record=handle,replay=tag,allocate_ns=alloc[0],reset_ns=time('reset'),
                         release_ns=time('releaseOut'),retire_ns=retire[0],retired_ns=ack[0],complete_ns=finish))
    return rows


def verify(dest):
    m=json.loads((dest/'manifest.json').read_text())
    need(m['status']=='COMPLETED' and m['top']=='mkLifecycle' and m['run_id']==dest.name,'bad manifest')
    need({'results.xml','simulation.log','events.jsonl','verilog/mkLifecycle.v','build/mkLifecycle'}<=set(m['artifacts']),'incomplete archive')
    need('experiments/lifecycle/Lifecycle.bsv' in m['files'],'missing DUT source')
    for base,group in [(dest,'artifacts'),(dest/'snapshot','files')]:
        for name,digest in m[group].items():
            p=base/name
            need(p.resolve().is_relative_to(base.resolve()) and hashlib.sha256(p.read_bytes()).hexdigest()==digest,name)
    xml=ET.parse(dest/'results.xml')
    cases=list(xml.iter('testcase'))
    need(len(cases)==1 and cases[0].get('name')=='lifecycle' and not any(list(xml.iter(k)) for k in ('skipped','failure','error')), 'JUnit')
    log=(dest/'simulation.log').read_text()
    need('Traceback' not in log and 'TESTS=1 PASS=1 FAIL=0 SKIP=0' in log,'simulation log')
    return ledger([json.loads(line) for line in (dest/'events.jsonl').read_text().splitlines()],log)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',type=Path)
    parser.add_argument('--save',action='store_true')
    args=parser.parse_args()
    try:
        result=dict(status='PASS',ledger=verify(args.run))
    except Exception as exc:
        result=dict(status='FAIL',errors=[repr(exc)])
    result.update(run_id=args.run.name,checker_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    print(json.dumps(result,indent=2))
    if args.save:
        with (args.run/'validation.json').open('x') as f:
            json.dump(result,f,indent=2)
    raise SystemExit(int(result['status']!='PASS'))
