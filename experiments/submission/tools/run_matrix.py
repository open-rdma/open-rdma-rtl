"""Bounded deterministic E1 single-factor matrix (not a full cross product)."""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
ROOT=Path('/home/ziheng/rdma-ji/open-rdma-rtl')
OUT=ROOT/'results/experiments/E1/matrix'
BASE=dict(messages=32,payload_size=1024,qps=1,dma_outstanding=4,dma_latency=20,
          completion_order='in_order',stall='none',pmtu=2)
cases={}
def add(name, **changes):
    cfg={**BASE,**changes}; cases[name]=cfg
add('baseline')
for n in (32,128): add(f'messages-{n}',messages=n)
for n in (64,1024,4096,16384): add(f'payload-{n}',payload_size=n)
for n in (1,2,4): add(f'qps-{n}',qps=n)
for n in (1,2,4,8): add(f'outstanding-{n}',dma_outstanding=n)
for n in (0,20,100): add(f'latency-{n}',dma_latency=n)
for n in ('in_order','reverse_batch'): add(f'order-{n}',completion_order=n)
for n in ('none','bounded'): add(f'stall-{n}',stall=n)
# Frozen service-rate sensitivity, identical semantics for every point.
for fetch in (8,16,32,64,128):
    for decode in (1,4,8): add(f'service-f{fetch}-d{decode}',nic_wqe_fetch_bytes_per_cycle=fetch,nic_decode_cycles=decode)
OUT.mkdir(parents=True,exist_ok=True)
write_json=lambda p,v:p.write_text(json.dumps(v,indent=2,sort_keys=True)+'\n')
write_json(OUT/'matrix-plan.json',{'design':'single-factor plus baseline and NIC service sensitivity; not full cross product','base':BASE,'cases':cases})
summary=[]
for name,cfg in cases.items():
    config_path=OUT/f'{name}.json'; write_json(config_path,cfg)
    for path in ('B0','B1'):
        run=OUT/f'{path.lower()}-{name}'
        if run.exists():
            raise FileExistsError(f"Refusing to overwrite existing evidence: {run}; use a new output root")
        cmd=[sys.executable,str(ROOT/'experiments/submission/tools/e1.py'),'model','--config',str(config_path),'--path',path,'--out',str(run)]
        result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        (run/'logs').mkdir(exist_ok=True)
        (run/'logs'/'model-command.log').write_text(' '.join(cmd)+'\n'+result.stdout)
        try: status=json.loads(result.stdout.strip().splitlines()[-1])['status']
        except Exception: status='FAILED'
        summary.append({'case':name,'path':path,'status':status,'returncode':result.returncode})
        print(name,path,status,flush=True)
write_json(OUT/'matrix-status.json',summary)
raise SystemExit(0 if all(x['status']=='PASS' for x in summary) else 1)
