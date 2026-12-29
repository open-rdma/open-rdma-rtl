"""Aggregate only freshly checked raw passive traces; no performance constants."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from check_passive_fifo import check


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--revision',required=True)
    p.add_argument('--pattern',default='l*-m128-r3')
    a=p.parse_args();root=a.root
    rows=[]
    for run in sorted(root.glob(a.pattern)):
        if not (run/'manifest.json').is_file():raise RuntimeError(f'Missing manifest: {run}')
        row=check(run)
        if row['status']!='PASS':raise RuntimeError(f"Invalid passive run: {run}: {row['errors']}")
        rows.append(row)
    rows.sort(key=lambda r:r['config']['dma_latency'])
    if not rows or rows[0]['config']['dma_latency']!=0:raise RuntimeError('No zero-latency reference')
    baseline=rows[0]['steady_payload_bits_per_cycle']
    for r in rows:
        r['relative_payload_goodput']=r['steady_payload_bits_per_cycle']/baseline
    window_key='mkContextChunkSynchronizer'
    baseline_pressure=rows[0]['production_active_windows'][window_key]['steady_wait_fraction']
    degraded=[r for r in rows if r['steady_payload_bits_per_cycle']<baseline and
              r['production_active_windows'][window_key]['steady_wait_fraction']>baseline_pressure]
    first=degraded[0] if degraded else None
    left=[r for r in rows if first and r['config']['dma_latency']<first['config']['dma_latency']]
    assessment={'definition':'First tested latency with lower middle-half payload endpoint rate than latency 0 AND increased production synchronizer active-ID full-with-pending-first fraction. The fixed eight-entry DMA/message-window chain is measured; this does not attribute stalls exclusively to the DMA scheduler free-slot gate or prove an analytic BDP theorem.',
        'fixed_legal_slots':8,'selection_pattern':a.pattern,'tested_latencies':[r['config']['dma_latency'] for r in rows],
        'zero_latency_steady_bits_per_cycle':baseline,
        'first_tested_credit_pressure_degradation_latency':first['config']['dma_latency'] if first else None,
        'bracket_cycles':[left[-1]['config']['dma_latency'],first['config']['dma_latency']] if first and left else None,
        'all_lower_tested_points_at_reference_rate':all(r['steady_payload_bits_per_cycle']==baseline for r in left),
        'limits':['Deterministic normalized QP1 128x1024B, legal 8 slots, middle-half endpoint interval.',
            'No inferred network RTT/physical throughput; no claim of complete chain FIFO coverage.',
            'No forced plateau/equality tolerance; report all rates and nonmonotonic points.']}
    out=root/f'passive-bdp-{a.revision}.json'
    if out.exists():raise FileExistsError(out)
    out.write_text(json.dumps({'status':'PASS','rows':rows,'assessment':assessment},indent=2)+'\n')
    flat=[]
    for r in rows:
        flat.append(dict(run_id=r['run_id'],series='B2 RTL-only; 8 slots',dma_latency_cycles=r['config']['dma_latency'],
            steady_payload_bits_per_cycle=r['steady_payload_bits_per_cycle'],
            steady_dma_request_bits_per_cycle=r['steady_dma_request_bits_per_cycle'],
            relative_payload_goodput=r['relative_payload_goodput'],
            production_slot_high_water=r['production_dma_slot_high_water'],
            production_slot_wait_cycles=r['production_dma_slot_demand_wait_cycles'],
            steady_slot_wait_fraction=r['steady_slot_demand_wait_fraction'],
            steady_active_id_wait_fraction=r['production_active_windows'][window_key]['steady_wait_fraction'],
            active_id_full_pending_cycles=r['production_active_windows'][window_key]['full_with_pending_first_cycles'],
            m1_issue_order_high_water=r['fifo_metrics']['issueOrderQ']['high_water'],
            m3_first_desc_high_water=r['fifo_metrics']['scheduler_firstDescQ_fifo']['high_water'],
            m3_first_desc_full_cycles=r['fifo_metrics']['scheduler_firstDescQ_fifo']['measurement_full_cycles']))
    csvpath=out.with_suffix('.csv')
    with csvpath.open('w',newline='') as stream:
        w=csv.DictWriter(stream,fieldnames=list(flat[0]));w.writeheader();w.writerows(flat)
    print(json.dumps(assessment,indent=2))


if __name__=='__main__':main()
