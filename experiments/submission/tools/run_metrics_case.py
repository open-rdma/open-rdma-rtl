"""Run one small metrics/BDP successor case in a new evidence directory."""
from __future__ import annotations
import json, os, subprocess, sys
from pathlib import Path
ROOT=Path('/home/ziheng/rdma-ji/open-rdma-rtl'); EXP=ROOT/'experiments/submission'
config=Path(sys.argv[1]); out=Path(sys.argv[2])
if out.exists() and any(out.iterdir()): raise SystemExit(f"Refusing non-empty output: {out}")
out.mkdir(parents=True,exist_ok=True); cfg=json.loads(config.read_text()); env=dict(os.environ)
env.update(E1_MESSAGES=str(cfg['messages']),E1_PAYLOAD=str(cfg['payload_size']),E1_QPS=str(cfg['qps']),E1_OUTSTANDING=str(cfg['dma_outstanding']),E1_LATENCY=str(cfg['dma_latency']),E1_ORDER=cfg['completion_order'],E1_STALL=cfg['stall'],E1_EVENTS=str(out/'events.jsonl'))
env['PYTHONPATH']=':'.join(str(p) for p in (ROOT/'shared/python',ROOT/'shared/generated/retx/python',ROOT/'integrations/tx/cocotb',ROOT/'integrations/tx',EXP,EXP/'cocotb'))
env['PATH']=str(ROOT/'shared/tools/verilator_helpers')+':/home/ziheng/.local/opt/rdma-sim/bin:'+env['PATH']; env['BSC']='/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc'
env['MAKEFLAGS']='OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0'
os.environ['BSC']=env['BSC']
sys.path.insert(0,str(ROOT/'shared/python'))
from openrdma_flow_tb.provenance import source_state
from openrdma_flow_tb.evidence import write_json
sys.path.insert(0,str(EXP/'tools'))
from e1 import snapshot_harness
write_json(out/'source-manifest.json',source_state(ROOT)); write_json(out/'config.json',cfg)
snapshot_harness(out)
write_json(out/'harness-snapshot.json',{'path':'harness-snapshot','manifest':'harness-snapshot/snapshot-manifest.json'})
cmd=[sys.executable,'-m','openrdma_flow_tb.sim.runner','--project-root',str(EXP),'--config',str(EXP/'sim_config_metrics_o0.py'),'--target','e1','--suite','short']
# Materialize the Verilator makefile in the experiment-local O0 build path.
from cocotb_tools.runner import get_runner
from openrdma_flow_tb.sim.runner import bsc_verilog_library, PRIMITIVES
library=bsc_verilog_library();primitives=[library/n for n in PRIMITIVES if (library/n).is_file()]
verilog_dir=EXP/'build/metrics';build_dir=EXP/'build/metrics-o0/cocotb/verilator'
with (out/'simulation.log').open('w') as log:
    log.write('BUILD_OVERRIDE: MAKEFLAGS=OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0 (experiment-local)\n'); log.flush()
    result=subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT)
(out/'exit-code.txt').write_text(str(result.returncode)+'\n')
if result.returncode==0:
 final=[sys.executable,str(EXP/'tools/e1.py'),'finalize-b2','--config',str(config),'--run',str(out)]
 done=subprocess.run(final,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 (out/'logs').mkdir(exist_ok=True);(out/'logs/finalize.log').write_text(done.stdout);sys.exit(done.returncode)
sys.exit(result.returncode)
