"""Run one immutable passive FIFO/BDP case, retaining failed attempts."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
EXP = ROOT/'experiments/submission'
sys.path.insert(0,str(ROOT/'shared/python'))
sys.path.insert(0,str(EXP))
from openrdma_flow_tb.provenance import source_state
from openrdma_flow_tb.evidence import artifact, read_json, sha256_file, validate_run, write_json
from openrdma_flow_tb.sim.runner import PRIMITIVES, bsc_verilog_library, validate_results
from cocotb_tools.runner import get_runner
from e1 import snapshot_harness
from passive_fifo import bsv_hash, scoped_changes


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--build',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--latency',type=int,required=True)
    p.add_argument('--messages',type=int,default=128)
    p.add_argument('--disable-sampler',action='store_true')
    p.add_argument('--plain-rtl',action='store_true',help='Compile untouched pristine BSC Verilog as a no-observer control')
    p.add_argument('--build-only',action='store_true')
    a=p.parse_args(); build=a.build.resolve(); out=a.out.resolve()
    if out.exists(): raise FileExistsError(f'Refusing existing run: {out}')
    out.mkdir(parents=True)
    cfg=dict(messages=a.messages,payload_size=1024,qps=1,dma_outstanding=8,
             dma_latency=a.latency,dma_latency_scan=True,completion_order='in_order',stall='none')
    write_json(out/'config.json',cfg)
    source=source_state(ROOT); write_json(out/'source-manifest.json',source)
    bm=read_json(build/'build-manifest.json')
    if bm['bsv_dependencies_sha256']!=bsv_hash(source):
        raise RuntimeError('Build BSV dependencies differ from current source')
    for name,entry in bm['files'].items():
        for variant in ('pristine','sampled'):
            if sha256_file(build/f'{variant}-verilog'/name)!=entry[f'{variant}_sha256']:
                raise RuntimeError(f'Changed generated simulation RTL: {variant}/{name}')
    snapshot_harness(out)
    write_json(out/'harness-snapshot.json',{'path':'harness-snapshot'})
    env=dict(os.environ)
    paths=[ROOT/'shared/python', ROOT/'shared/generated/retx/python', ROOT/'integrations/tx/cocotb',
           ROOT/'integrations/tx',EXP,EXP/'cocotb']
    env['PYTHONPATH']=':'.join(map(str,paths))
    env['PATH']=str(ROOT/'shared/tools/verilator_helpers')+':/home/ziheng/.local/opt/rdma-sim/bin:'+env['PATH']
    env['BSC']='/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc'
    env['MAKEFLAGS']='OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0'
    env.update({f'E1_{key}':str(value) for key,value in {
        'MESSAGES':cfg['messages'],'PAYLOAD':1024,'QPS':1,'OUTSTANDING':8,'LATENCY':a.latency,
        'LATENCY_SCAN':1,'ORDER':'in_order','STALL':'none','EVENTS':out/'events.jsonl'}.items()})
    os.environ.update(env)
    for path in paths:
        sys.path.insert(0,str(path))
    runner=get_runner('verilator')
    simdir=build/('plain-simulator' if a.plain_rtl else 'simulator')
    verilog=build/('pristine-verilog' if a.plain_rtl else 'sampled-verilog')
    library=bsc_verilog_library()
    # build() initializes runner metadata even when make reuses every object.
    runner.build(sources=[*[library/n for n in PRIMITIVES if (library/n).is_file()],
                          *sorted(verilog.glob('*.v'))],
                 hdl_toplevel='mkE1M0DoorbellChain', build_args=['--Wno-fatal','--timing'],
                 build_dir=simdir,always=False,timescale=('1ns','1ps'))
    if a.build_only: return 0
    shutil.copy2(build/'build-manifest.json',out/'simulation-build-manifest.json')
    write_json(out/'simulation-link.json',{'build':str(build.relative_to(ROOT)),
        'build_manifest_sha256':sha256_file(build/'build-manifest.json'),
        'simulator_sha256':sha256_file(simdir/'mkE1M0DoorbellChain'),
        'sampler_enabled':not (a.disable_sampler or a.plain_rtl), 'plain_rtl_control':a.plain_rtl})
    runner.test(test_module='test_e1',hdl_toplevel='mkE1M0DoorbellChain',build_dir=simdir,
                test_dir=out,extra_env=env,results_xml='junit.xml',
                plusargs=[] if (a.disable_sampler or a.plain_rtl) else [f'+E1_PASSIVE={out}/passive'])
    validate_results(out/'junit.xml','short')
    source_after=source_state(ROOT)
    write_json(out/'source-manifest-after.json',source_after)
    changes=scoped_changes(source,source_after)
    write_json(out/'source-freeze.json',{'before':source['source_sha256'],
        'after':source_after['source_sha256'],'dependencies_unchanged':True,
        'other_experiment_changes':changes,
        'allowed_other_experiments':['experiments/reliability','experiments/implementation','experiments/formal','experiments/lifecycle']})
    cmd=[sys.executable,str(EXP/'tools/e1.py'),'finalize-b2','--config',str(out/'config.json'),'--run',str(out)]
    result=subprocess.run(cmd,env=env,cwd=ROOT,capture_output=True,text=True)
    (out/'finalize.log').write_text(result.stdout+result.stderr)
    if result.returncode: return result.returncode
    manifest=read_json(out/'manifest.json')
    for path in [*sorted(out.glob('passive.*.csv')),out/'simulation-build-manifest.json',out/'simulation-link.json',out/'junit.xml',out/'source-manifest-after.json',out/'source-freeze.json']:
        manifest['artifacts'].append(artifact(path,out))
    write_json(out/'manifest.json',manifest)
    v=validate_run(out);write_json(out/'validation.json',v)
    return 0 if v['status']=='PASS' else 1


if __name__=='__main__':
    rc=1
    try:
        rc=main()
    finally:
        if '--out' in sys.argv:
            out=Path(sys.argv[sys.argv.index('--out')+1])
            if out.is_dir(): (out/'exit-code.txt').write_text(str(rc)+'\n')
    raise SystemExit(rc)
