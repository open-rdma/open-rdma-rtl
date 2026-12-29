"""Bounded B2 RTL matrix; refuses to overwrite any existing run directory."""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
ROOT=Path('/home/ziheng/rdma-ji/open-rdma-rtl')
OUT=ROOT/'results/experiments/E1/b2-matrix-r2'
BASE=dict(messages=32,payload_size=1024,qps=1,dma_outstanding=4,dma_latency=20,
          completion_order='in_order',stall='none',pmtu=2)
cases={}
def add(name, **changes): cases[name]={**BASE,**changes}
add('baseline')
for n in (32,128): add(f'messages-{n}',messages=n)
for n in (64,1024,4096,16384): add(f'payload-{n}',payload_size=n)
for n in (1,2,4): add(f'qps-{n}',qps=n)
for n in (1,2,4,8): add(f'outstanding-{n}',dma_outstanding=n)
for n in (0,20,100): add(f'latency-{n}',dma_latency=n)
for n in ('in_order','reverse_batch'): add(f'order-{n}',completion_order=n)
for n in ('none','bounded'): add(f'stall-{n}',stall=n)
for lat in (0,20,100):
 for out in (1,2,4,8): add(f'combo-l{lat}-o{out}',dma_latency=lat,dma_outstanding=out)
OUT.mkdir(parents=True,exist_ok=True)
plan=OUT/'matrix-plan.json'
if plan.exists(): raise SystemExit(f"Refusing to overwrite matrix plan: {plan}")
plan.write_text(json.dumps({'design':'bounded single-factor plus combined latency/outstanding; not full cross product','base':BASE,'cases':cases},indent=2)+'\n')
summary=[]
for name,cfg in cases.items():
 config=OUT/f'{name}.json'; config.write_text(json.dumps(cfg,indent=2)+'\n')
 run=OUT/name
 cmd=[sys.executable,str(ROOT/'experiments/submission/tools/run_b2.py'),'--config',str(config),'--out',str(run)]
 result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 status='FAILED'
 validation=run/'validation.json'
 if validation.is_file():
  try: status=json.loads(validation.read_text())['status']
  except Exception: pass
 summary.append({'case':name,'status':status,'returncode':result.returncode})
 print(name,status,flush=True)
 (OUT/'matrix-status.json').write_text(json.dumps(summary,indent=2)+'\n')
raise SystemExit(0 if all(x['status']=='PASS' for x in summary) else 1)
