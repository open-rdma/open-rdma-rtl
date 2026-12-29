"""Independent conservation checker for passive simulation-only FIFO traces.

Reads raw sampled ENQ/DEQ/state, not simulator-maintained high-water summaries.
A full cycle or a nonempty non-dequeue cycle is a measured state, NOT a global
stall attribution. Only scheduler slot-wait has an explicit resource reason.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'shared/python'))
sys.path.insert(0,str(ROOT/'experiments/submission'))
from openrdma_flow_tb.evidence import read_json, read_jsonl, validate_run
from e1 import domain_check, normalized_workload
from model_wqe import SimConfig


def read_trace(path):
    with path.open() as stream:
        return [{k:int(v) for k,v in row.items()} for row in csv.DictReader(stream)]


def fifo_check(rows, name, depth, occupied=None, enq=None, deq=None, clear=None, window=None):
    if not rows: raise ValueError('Empty FIFO trace')
    enq=enq or name+'_enq'; deq=deq or name+'_deq'
    errors=[]; count=0; reset_seen=False; values=[]; predicted=[]
    pushes=pops=0; full=resident=0
    for row in rows:
        active=bool(row['resetn'])
        if not active:
            reset_seen=True
            count=0
            continue
        if not reset_seen: errors.append('No reset before live FIFO samples')
        if occupied and row[occupied]!=count:
            errors.append(f"{row['time_ns']}: occupancy {row[occupied]} != conservation {count}")
        if not 0<=count<=depth: errors.append(f"{row['time_ns']}: invalid occupancy {count}")
        if name+'_empty_n' in row and row[name+'_empty_n'] != int(count>0):
            errors.append(f"{row['time_ns']}: EMPTY_N mismatch")
        if name+'_full_n' in row and row[name+'_full_n'] != int(count<depth):
            errors.append(f"{row['time_ns']}: FULL_N mismatch")
        e,d=row[enq],row[deq]
        if e not in (0,1) or d not in (0,1): errors.append('Nonboolean handshake')
        if d and count==0: errors.append(f"{row['time_ns']}: dequeue empty")
        if e and count==depth: errors.append(f"{row['time_ns']}: enqueue full")
        values.append(count);predicted.append((row['time_ns'],count))
        measured=window is None or window[0]<=row['time_ns']<window[1]
        if measured:
            pushes+=e;pops+=d;full+=int(count==depth);resident+=int(count>0 and not d)
        count=0 if clear and row[clear] else count+e-d
    return {'status':'FAIL' if errors else 'PASS','errors':errors[:20], 'samples':len(values),
            'high_water':max(values) if values else None,'depth':depth,'final_occupancy':count,
            'measurement_enqueues':pushes,'measurement_dequeues':pops,
            'measurement_full_cycles':full,'measurement_nonempty_without_dequeue_cycles':resident,
            'reset_seen':reset_seen,'_occupancies':predicted}


def check(run):
    events=read_jsonl(run/'events.jsonl'); manifest=read_json(run/'manifest.json')
    cfg=SimConfig(**{k:v for k,v in manifest['parameters'].items() if k in SimConfig.__dataclass_fields__})
    errors=[]
    if cfg.payload_size!=1024 or cfg.dma_outstanding!=8 or cfg.qps!=1:
        errors.append('Passive BDP rate checker domain is exactly 1KiB / legal8 slots / QP1')
    v=validate_run(run)
    if v['status']!='PASS':errors+=v['errors']
    domain=domain_check(events,normalized_workload(cfg),'B2',read_json(run/'source-manifest.json'),
                        manifest['harness'],harness_snapshot_root=run/'harness-snapshot')
    if domain['status']!='PASS':errors+=domain['errors']
    begin=next(e['time'] for e in events if e['event']=='measurement_begin')*2
    end=next(e['time'] for e in events if e['event']=='measurement_end')*2
    window=(begin,end)
    traces={name:read_trace(run/f'passive.{name}.csv') for name in (
        'mkDmaCompletionReorder','mkOrderedDmaReadScheduler','mkDmaPhaseAIntegration','mkE1M0DoorbellChain')}
    for name in ('mkContextChunkSynchronizer','mkDmaChunkNormalizer'):
        if (run/f'passive.{name}.csv').is_file():traces[name]=read_trace(run/f'passive.{name}.csv')
    time_sets=[list(r['time_ns'] for r in rows) for rows in traces.values()]
    if any(t!=time_sets[0] for t in time_sets):errors.append('Sampler edge sets differ')
    if any(b-a!=2 for a,b in zip(time_sets[0],time_sets[0][1:])):errors.append('Sampler skipped clock edges')
    reorder=traces['mkDmaCompletionReorder'];top=traces['mkE1M0DoorbellChain'];m3=traces['mkDmaPhaseAIntegration']
    fifos={q:fifo_check(reorder,q,depth,clear=q+'_clr',window=window) for q,depth in (('dmaReqQ',2),('issueOrderQ',8))}
    qnames=[name[:-len('_occupied')] for name in m3[0] if name.endswith('_occupied')]
    for q in qnames:
        fifos[q]=fifo_check(m3,q,8 if q=='scheduler_commitQ_fifo' else 2,
                            occupied=q+'_occupied',enq=q+'_pushed',deq=q+'_popped',window=window)
    active_windows={}
    for module,qnames in [('mkContextChunkSynchronizer',('contextQ','chunkQ')),
                           ('mkDmaChunkNormalizer',('chunkQ','burstQ'))]:
        if module not in traces:continue
        data=traces[module];count=0
        for row in data:
            if not row['resetn']:count=0;continue
            if row['active_mask'].bit_count()!=count:errors.append(f'{module}: active-mask conservation mismatch')
            start=row['contextQ_deq'] if module=='mkContextChunkSynchronizer' else row['chunkQ_deq']*row['chunk_first']
            count+=start-row['release']
        active_rows=[r for r in data if r['resetn'] and begin<=r['time_ns']<end]
        pending=lambda r: bool(r['chunkQ_empty_n'] and r['chunk_first'] and not r['in_message'] and
                               (r.get('contextQ_empty_n',1)))
        active_windows[module]={'high_water':max(r['active_mask'].bit_count() for r in active_rows),
            'full_cycles':sum(r['active_mask']==255 for r in active_rows),
            'full_with_pending_first_cycles':sum(r['active_mask']==255 and pending(r) for r in active_rows)}
        for q in qnames:
            fifos[module+'.'+q]=fifo_check(data,q,2,clear=q+'_clr',window=window)
    for q,result in fifos.items():
        if result['status']!='PASS':errors += [q+': '+e for e in result['errors']]
    for row,(_,occupancy) in zip([r for r in reorder if r['resetn']],fifos['issueOrderQ']['_occupancies']):
        if sum(row[f'ctx{i}'] for i in range(8))!=occupancy:errors.append('Installed contexts != issue-order occupancy')
    raw_req=[r['time_ns']//2 for r in top if r['resetn'] and r['EN_dmaReadReqPipeOut_deq']]
    internal_req=[r['time_ns']//2 for r in reorder if r['resetn'] and r['dmaReqQ_deq']]
    if raw_req!=internal_req:errors.append('External DMA handshake differs from production dmaReqQ dequeue')
    observed_req=[e['time'] for e in events if e['event'] in ('dma_req_first','dma_req_beat')]
    # BFM emits the request event immediately before awaiting the next edge.
    if raw_req!=[t+1 for t in observed_req]: errors.append('DMA raw/observer time mismatch (expected one-cycle pre-edge event offset)')
    raw_db=[r['time_ns']//2 for r in top if r['resetn'] and r['EN_submissionPipeIn_enq']]
    event_db=[e['time'] for e in events if e['event']=='doorbell_accepted']
    if raw_db!=event_db:errors.append('Doorbell exact-edge observer mismatch')
    for row in top:
        if row['resetn']:
            for name in ('submissionPipeIn_enq','dmaReadReqPipeOut_deq','dmaCompletionPipeIn_enq'):
                if row['EN_'+name] and not row['RDY_'+name]:errors.append(f'Illegal external EN without RDY: {name}')
    slots=traces['mkOrderedDmaReadScheduler']
    allocated_count=0; slot_reset_seen=False
    for row in slots:
        if not row['resetn']:
            allocated_count=0;slot_reset_seen=True;continue
        if not slot_reset_seen:errors.append('No slot-mask reset samples')
        if 8-row['free_mask'].bit_count()!=allocated_count:
            errors.append(f"{row['time_ns']}: free-slot mask violates allocation/retire conservation")
        if row['allocate'] and row['free_mask']==0:errors.append('Allocate with no free DMA slot')
        allocated_count+=row['allocate']-row['retire']
        if not 0<=allocated_count<=8:errors.append('DMA slot count outside physical capacity')
    selected=[r for r in slots if r['resetn'] and begin<=r['time_ns']<end]
    slot_high=max(8-r['free_mask'].bit_count() for r in selected)
    slot_full=sum(r['free_mask']==0 for r in selected)
    slot_wait=sum(r['free_mask']==0 and r['burst_pending'] for r in selected)
    completions=sorted((e for e in events if e['event']=='payload_last'),key=lambda e:e['time'])
    if len(completions)!=cfg.messages:errors.append('Incomplete payload endpoint set')
    # Count endpoints (not total testcase wall time); exclude both startup and drain.
    low=len(completions)//4-1; high=3*len(completions)//4-1
    cycles=completions[high]['time']-completions[low]['time']
    if cycles<=0:raise ValueError('Nonpositive steady endpoint interval')
    bits=sum(e['attrs']['bytes']*8 for e in completions[low+1:high+1])
    steady_begin=completions[low]['time']*2
    steady_end=completions[high]['time']*2
    steady_slots=[r for r in slots if r['resetn'] and steady_begin<=r['time_ns']<steady_end]
    steady_wait=sum(r['free_mask']==0 and r['burst_pending'] for r in steady_slots)
    for module,result in active_windows.items():
        steady_rows=[r for r in traces[module] if r['resetn'] and steady_begin<=r['time_ns']<steady_end]
        result['steady_full_with_pending_first_cycles']=sum(r['active_mask']==255 and
            r['chunkQ_empty_n'] and r['chunk_first'] and not r['in_message'] and r.get('contextQ_empty_n',1)
            for r in steady_rows)
        result['steady_samples']=len(steady_rows)
        result['steady_wait_fraction']=result['steady_full_with_pending_first_cycles']/len(steady_rows)
    req_low=len(raw_req)//4-1;req_high=3*len(raw_req)//4-1
    req_cycles=raw_req[req_high]-raw_req[req_low]
    for result in fifos.values():result.pop('_occupancies',None)
    return {'run_id':run.name,'status':'FAIL' if errors else 'PASS','errors':errors[:40],
        'config':vars(cfg),'e5_status':v['status'],'domain_status':domain['status'],
        'harness_snapshot':domain['harness_verification'],
        'raw_trace_sha256':{name:hashlib.sha256((run/f'passive.{name}.csv').read_bytes()).hexdigest() for name in traces},
        'measurement_cycles':(end-begin)//2,'steady_payload_bits_per_cycle':bits/cycles,
        'steady_endpoint_interval':{'start_cycle':completions[low]['time'],'end_cycle':completions[high]['time'],
                                    'completed_messages':high-low,'payload_bits':bits},
        'production_dma_slot_high_water':slot_high,'production_dma_slot_full_cycles':slot_full,
        'production_dma_slot_demand_wait_cycles':slot_wait,
        'steady_dma_request_bits_per_cycle':(req_high-req_low)*cfg.payload_size*8/req_cycles,
        'steady_slot_demand_wait_cycles':steady_wait,'steady_slot_sample_cycles':len(steady_slots),
        'steady_slot_demand_wait_fraction':steady_wait/len(steady_slots),
        'production_active_windows':active_windows,
        'fifo_metrics':fifos,'external_dma_handshakes':len(raw_req),'external_doorbell_handshakes':len(raw_db),
        'limitations':['Selected production M1/M3 seams only; not all production FIFOs.',
            'Full cycles/nonempty-without-dequeue cycles are exact local states, not global causal stall attribution.',
            'Slot demand-wait means scheduler burst pending and freeMask zero; no claim of exclusive cause.',
            'RTL model cycles only; no hardware/PCIe/MAC performance.']}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args(); result=check(a.run);a.out.write_text(json.dumps(result,indent=2)+'\n')
    print(result['status'],result['errors']);raise SystemExit(0 if result['status']=='PASS' else 1)
