"""Render metrics/BDP figures only from the corrected analysis-r2 aggregate.

The shared plot_aggregate.py renderer supplies the SVG conventions. Nested
analysis fields are flattened into a derived CSV; every figure cites the
original corrected JSON filename and full SHA-256, never hand-copied values.
"""
from __future__ import annotations
import argparse, csv, hashlib, importlib.util, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'shared/python'))
from openrdma_flow_tb.evidence import read_json, write_json

MODULE=ROOT/'shared/tools/plot_aggregate.py'
SPEC=importlib.util.spec_from_file_location('shared_plot_aggregate',MODULE)
PLOT=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(PLOT)

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);a=p.parse_args();root=Path(a.root)
    source=root/'metrics-bdp-summary-analysis-r2.json'
    raw=source.read_bytes();digest=hashlib.sha256(raw).hexdigest();payload=json.loads(raw)
    if payload.get('revision')!='analysis-r2': raise RuntimeError('only corrected analysis-r2 is accepted')
    rows=payload['rows']
    if len(rows)!=4 or any(r['status']!='PASS' or not r['wrapper_seam_metrics'] for r in rows):
        raise RuntimeError('corrected aggregate must contain four validated rows with wrapper metrics')
    flat=[]
    for r in rows:
        flat.append({
            'series':'RTL-only B2', 'run_id':r['run_id'],
            'outstanding':r['config']['dma_outstanding'],
            'goodput_bits_per_cycle':r['payload_goodput_bits_per_cycle'],
            'test_side_dma_high_water':r['test_side_dma_high_water'],
            'test_side_input_blocked_cycles':r['test_side_dma_input_blocked_cycles'],
            'wrapper_request_blocked_cycles':r['wrapper_seam_metrics']['metricRequestForwardBlocked'],
            'wrapper_context_blocked_cycles':r['wrapper_seam_metrics']['metricContextForwardBlocked'],
            'wrapper_chunk_blocked_cycles':r['wrapper_seam_metrics']['metricChunkForwardBlocked'],
            'evidence_level':r['evidence_level'],'analysis_revision':payload['revision'],
        })
    plotdir=root/'plots';plotdir.mkdir(exist_ok=True)
    derived=plotdir/'metrics-bdp-analysis-r2-plot-input.csv'
    with derived.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(flat[0]));w.writeheader();w.writerows(flat)
    assessment=read_json(root/'bdp-assessment-analysis-r2.json')
    if assessment['saturated_at_max_supported'] or assessment['distinct_boundary_established']:
        raise RuntimeError('unexpected saturation/boundary claim in corrected assessment')
    note=('RTL-only; model cycles. Test-side/wrapper metrics are not production FIFO occupancy. '
          'No saturation or exact BDP boundary established within outstanding<=8. '
          f'Corrected source: {source.name} SHA-256 {digest}')
    figures={}
    specs=[
        ('goodput-vs-outstanding.svg','goodput_bits_per_cycle','Payload goodput vs DMA outstanding',
         'abstract DMA outstanding','payload goodput (bits/model cycle)'),
        ('test-side-blocked-vs-outstanding.svg','test_side_input_blocked_cycles','Test-side DMA input blocked cycles vs outstanding',
         'abstract DMA outstanding','test-side blocked model cycles'),
        ('wrapper-blocked-vs-outstanding.svg','wrapper_request_blocked_cycles','Wrapper request-forward blocked cycles vs outstanding',
         'abstract DMA outstanding','wrapper-seam blocked model cycles'),
    ]
    for filename,y,title,xlabel,ylabel in specs:
        svg=PLOT.line_chart(flat,'outstanding',y,'series',title,xlabel,ylabel,source.name,digest)
        svg=svg.replace('</svg>',f'<desc>{PLOT.esc(note)}</desc><metadata>source_sha256={digest}</metadata></svg>')
        output=plotdir/filename;PLOT.render_svg(svg,output)
        figures[filename]={'path':str(output.relative_to(root)),'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),
                           'source':source.name,'source_sha256':digest}
    write_json(plotdir/'metrics-figures.json',{'analysis_revision':'analysis-r2','source':source.name,
        'source_sha256':digest,'derived_csv':derived.name,'figures':figures,'note':note})
    print(json.dumps(figures,indent=2))
if __name__=='__main__':main()
