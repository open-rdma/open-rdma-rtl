"""Independent raw-event analysis for the E1 metrics/BDP successor.

The production FIFO occupancy is not inferred. Wrapper stall counters are
reported only at their exact seam scope. The BDP boundary is evaluated only
within the RTL's supported abstract outstanding window 1/2/4/8.
"""
from __future__ import annotations
import argparse, csv, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'shared/python'))
from openrdma_flow_tb.evidence import aggregate_events, read_json, read_jsonl, validate_run, write_json

def analyze(run: Path) -> dict:
    validation=validate_run(run)
    if validation['status']!='PASS':
        raise RuntimeError(f"Unvalidated run {run}: {validation['errors']}")
    events=read_jsonl(run/'events.jsonl')
    cfg=read_json(run/'config.json')
    lifecycle=[e['attrs'] for e in events if e['event']=='lifecycle']
    wrapper_scope='wrapper_seam_only'
    wrapper=next((a for a in lifecycle if a.get('action')=='summary' and a.get('scope')==wrapper_scope),{})
    wrapper_endpoint=next((e.get('endpoint') for e in events if e['event']=='lifecycle' and e.get('attrs',{}).get('action')=='summary' and e.get('attrs',{}).get('scope')==wrapper_scope),None)
    if not wrapper:
        raise RuntimeError(f"missing wrapper seam metrics: {run.name}")
    if wrapper_endpoint!='wrapper.seam_metrics':
        raise RuntimeError(f"wrapper metric endpoint mismatch: {wrapper_endpoint}")
    high_water=next((a['value'] for a in lifecycle if a.get('action')=='high_water'),None)
    blocked=next((a['value'] for a in lifecycle if a.get('action')=='input_blocked_cycles'),None)
    req=[e for e in events if e['event'] in {'dma_req_first','dma_req_beat'}]
    cpl=[e for e in events if e['event'] in {'dma_cpl_first','dma_cpl_beat'}]
    doorbells=[e for e in events if e['event']=='doorbell_accepted']
    def ii(values):
        skip=max(1,len(values)//4); intervals=[b-a for a,b in zip(values[skip:],values[skip+1:])]
        return {'skipped':skip,'mean':sum(intervals)/len(intervals) if intervals else None,
                'min':min(intervals) if intervals else None,'max':max(intervals) if intervals else None}
    result={
        'run_id':run.name,'status':'PASS','implementation':'rtl','evidence_level':'RTL-only',
        'config':cfg,'validation_status':validation['status'],
        'steady_doorbell_ii_cycles':ii([e['time'] for e in doorbells]),
        'steady_dma_request_ii_cycles':ii([e['time'] for e in req]),
        'payload_goodput_bits_per_cycle':validation['oracle']['measurement']['payload_goodput_bits_per_cycle'],
        'test_side_dma_high_water':high_water,
        'test_side_dma_input_blocked_cycles':blocked,
        'wrapper_seam_metrics':wrapper,
        'production_fifo_occupancy':None,
        'production_fifo_occupancy_status':'BLOCKED: internal occupancy signals are not exposed by production interfaces; ready/notFull at wrapper seams cannot reconstruct individual FIFO depth',
        'production_stall_cycles':None,
        'production_stall_cycles_status':'BLOCKED: no production stall-reason/occupancy seam; wrapper seam blocked cycles are separately scoped',
        'bdp':{
            'latency_cycles':cfg['dma_latency'],'supported_outstanding':cfg['dma_outstanding'],
            'window_saturated':high_water==cfg['dma_outstanding'] if high_water is not None else None,
            'capacity_boundary_status':'WITHIN_SUPPORTED_WINDOW_ONLY' if cfg['dma_latency']==100 else 'NOT_100_CYCLE_CASE',
            'boundary_beyond_supported_window':'BLOCKED: no legal outstanding >8 seam/configuration',
        },
        'limitations':['No production FIFO depth or stall-reason inference.',
            'BDP saturation means the test-side abstract window filled, not that a production FIFO reached a measured capacity.',
            'Cycle metrics are model-time, not hardware/PCIe/wire performance.'],
    }
    return result

def plateau_pairs(bdp: list[dict]) -> list[list[int]]:
    """Return adjacent supported outstanding pairs with exactly equal goodput."""
    return [[left['config']['dma_outstanding'], right['config']['dma_outstanding']]
            for left, right in zip(bdp, bdp[1:])
            if right['payload_goodput_bits_per_cycle'] == left['payload_goodput_bits_per_cycle']]


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--revision',default='analysis-r1');a=p.parse_args();root=Path(a.root)
    rows=[]
    for run in sorted(p for p in root.iterdir() if p.is_dir() and (p/'manifest.json').is_file()):
        rows.append(analyze(run))
    write_json(root/f'metrics-bdp-summary-{a.revision}.json',{'revision':a.revision,'rows':rows,'count':len(rows)})
    fields=sorted(set().union(*(r.keys() for r in rows)))
    with (root/f'metrics-bdp-summary-{a.revision}.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in rows:w.writerow({k:json.dumps(v,sort_keys=True) if isinstance(v,dict) else v for k,v in r.items()})
    bdp=[r for r in rows if r['config']['dma_latency']==100]
    bdp.sort(key=lambda r:r['config']['dma_outstanding'])
    rates=[r['payload_goodput_bits_per_cycle'] for r in bdp]
    # A plateau requires at least two adjacent supported points whose goodput
    # is unchanged at the reported precision. Monotonic increase alone is not
    # saturation, and the maximum of a nonempty list is tautological.
    plateau_pairs_found=plateau_pairs(bdp)
    for row in bdp:
        if row['test_side_dma_high_water'] is None or row['test_side_dma_high_water']<=0:
            raise RuntimeError(f"Missing post-task DMA high-water evidence: {row['run_id']}")
        if row['test_side_dma_input_blocked_cycles'] is None or row['test_side_dma_input_blocked_cycles']<=0:
            raise RuntimeError(f"Missing post-task DMA blocked-cycle evidence: {row['run_id']}")
    assessment={
        'supported_points':[r['config']['dma_outstanding'] for r in bdp],
        'goodput_bits_per_cycle':rates,
        'monotonic_nondecreasing':all(b>=a for a,b in zip(rates,rates[1:])),
        'plateau_pairs':plateau_pairs_found,
        'saturated_at_max_supported':bool(plateau_pairs_found) and any(8 in pair for pair in plateau_pairs_found),
        'distinct_boundary_established':False,
        'reason':'No exact BDP boundary is established within outstanding<=8. A plateau would require at least two adjacent supported points with equal goodput; monotonic increase or being the maximum is not saturation. The transition is not bracketed beyond the largest supported value without another legal configuration or an internal credit/capacity seam.',
        'production_fifo_boundary':'BLOCKED: no internal capacity/occupancy seam',
    }
    write_json(root/f'bdp-assessment-{a.revision}.json',assessment)
    print(json.dumps(assessment,indent=2))
if __name__=='__main__':main()
