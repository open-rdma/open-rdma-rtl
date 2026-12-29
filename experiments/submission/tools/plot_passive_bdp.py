"""Static figures generated only from a validated passive BDP aggregate."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('plot_aggregate',ROOT/'shared/tools/plot_aggregate.py')
plot=importlib.util.module_from_spec(spec);spec.loader.exec_module(plot)


def main():
    p=argparse.ArgumentParser();p.add_argument('--aggregate',type=Path,required=True);a=p.parse_args()
    data=json.loads(a.aggregate.read_text());digest=hashlib.sha256(a.aggregate.read_bytes()).hexdigest()
    if data['status']!='PASS' or any(r['status']!='PASS' for r in data['rows']):raise RuntimeError('Unvalidated aggregate')
    rows=[{'run_id':r['run_id'],'series':'B2 RTL-only; 8 slots','latency':r['config']['dma_latency'],
           'goodput':r['steady_payload_bits_per_cycle'],'slot_wait':r['production_active_windows']['mkContextChunkSynchronizer']['steady_wait_fraction']*100}
          for r in data['rows']]
    out=a.aggregate.parent/'plots';out.mkdir(exist_ok=True)
    figures={}
    for field,title,ylabel in [('goodput','Fixed-window latency sensitivity','Payload bits / model cycle'),
                               ('slot_wait','Production active-ID window pressure','Active-ID wait (steady cycles, %)')]:
        svg=plot.line_chart(rows,'latency',field,'series',title,'Abstract DMA latency (model cycles)',ylabel,a.aggregate.name,digest)
        caption='128 x 1024 B; QP1; 8 slots; in-order; no injected stall; middle-half completion interval; 2 ns model cycle.'
        svg=svg.replace('Model/measurement boundary is defined by the source aggregate; no interpolation or synthetic points.',caption)
        svg=svg.replace('</svg>',f'<metadata>{plot.esc(json.dumps({"source":a.aggregate.name,"sha256":digest,"rows":rows},sort_keys=True))}</metadata></svg>')
        path=out/(field+'-'+a.aggregate.stem+'.svg');plot.render_svg(svg,path)
        figures[path.name]=hashlib.sha256(path.read_bytes()).hexdigest()
    (out/(a.aggregate.stem+'-figures.json')).write_text(json.dumps({'source':a.aggregate.name,'source_sha256':digest,'figures':figures},indent=2)+'\n')


if __name__=='__main__':main()
