import argparse, json, os, subprocess, sys
from pathlib import Path
p=argparse.ArgumentParser(); p.add_argument('--config',required=True); p.add_argument('--out',required=True); a=p.parse_args()
root=Path('/home/ziheng/rdma-ji/open-rdma-rtl'); exp=root/'experiments/submission'; out=Path(a.out)
if out.exists() and (not out.is_dir() or any(out.iterdir())):
    raise SystemExit(f"Refusing to overwrite non-empty evidence directory: {out}")
out.mkdir(parents=True,exist_ok=True)
cfg=json.loads(Path(a.config).read_text()); env=dict(os.environ)
env.update(PYTHON=str(root/'../../.venvs/rdma-cocotb2/bin/python3'))
env.update(E1_MESSAGES=str(cfg['messages']),E1_PAYLOAD=str(cfg['payload_size']),E1_QPS=str(cfg['qps']),E1_OUTSTANDING=str(cfg['dma_outstanding']),E1_LATENCY=str(cfg['dma_latency']),E1_ORDER=cfg['completion_order'],E1_STALL=cfg['stall'],E1_EVENTS=str(out/'events.jsonl'))
env['PYTHONPATH']=str(root/'shared/python')+':'+str(root/'shared/generated/retx/python')+':'+str(root/'integrations/tx/cocotb')+':'+str(root/'integrations/tx')+':'+str(exp)+':'+str(exp/'cocotb')
env['PATH']='/home/ziheng/rdma-ji/open-rdma-rtl/shared/tools/verilator_helpers:/home/ziheng/.local/opt/rdma-sim/bin:'+env['PATH']; env['BSC']='/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc'
sys.path.insert(0,str(root/'shared/python'))
from openrdma_flow_tb.provenance import source_state
sys.path.insert(0,str(exp/'tools'))
from e1 import snapshot_harness
(out/'source-manifest.json').write_text(json.dumps(source_state(root),indent=2)+'\n')
snapshot_harness(out)
(out/'harness-snapshot.json').write_text(json.dumps({'path':'harness-snapshot','manifest':'harness-snapshot/snapshot-manifest.json'},indent=2)+'\n')
cmd=[env['PYTHON'],'-m','openrdma_flow_tb.sim.runner','--project-root',str(exp),'--config',str(exp/'sim_config.py'),'--target','e1','--suite','short']
with (out/'simulation.log').open('w') as log:
    result=subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT)
(out/'exit-code.txt').write_text(str(result.returncode)+'\n')
if result.returncode == 0 and (out/'events.jsonl').is_file():
    finalize=[env['PYTHON'],str(exp/'tools/e1.py'),'finalize-b2','--config',a.config,'--run',str(out)]
    completed=subprocess.run(finalize,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    (out/'logs').mkdir(exist_ok=True)
    (out/'logs'/'finalize.log').write_text(completed.stdout)
    sys.exit(completed.returncode)
sys.exit(result.returncode)
