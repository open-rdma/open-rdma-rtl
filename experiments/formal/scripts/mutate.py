#!/usr/bin/env python3
"""Run E4 mutation controls on disposable generated-Verilog copies only."""
import hashlib, json, pathlib, re, shutil, subprocess, tempfile, time
ROOT=pathlib.Path(__file__).resolve().parents[3]
F=ROOT/'experiments/formal'; OUT=ROOT/'results/experiments/E4'; LIB=pathlib.Path('/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog')
MUTS=[
 ('P1','decoder-duplicate-output','mkE4Decoder.v','assign dut_decodedQ$DEQ = EN_decodedOut_deq ;',"assign dut_decodedQ$DEQ = 1'b0;",'doorbell',20,['EN_in','EN_out']),
 ('P2','psn-response-duplicate','mkE4QpState.v','assign dut_nextPsn_0$EN =\n\t     WILL_FIRE_RL_dut_commitReserve &&','assign dut_nextPsn_0$EN =\n\t     WILL_FIRE_RL_dut_commitReserve && dut_packetCounts_responses$D_OUT[22:21] != 2\'d0 &&','qp_state',20,['EN_in','EN_out']),
 ('P3','ordered-force-valid','mkE4Ordered.v','assign dut_selectedValid$D_IN = !EN_flagRequestOut_deq ;',"assign dut_selectedValid$D_IN = 1'b1;",'ordered',20,['EN_flag','EN_retire','EN_req_deq']),
 ('P4','generation-lookup-truncate','mkE4ReplayLookup.v','probe_rows[26673:26642] == probe_handle','probe_rows[26673:26648] == probe_handle[31:6]','replay_lookup',4,[]),
 ('P5','ring-ready-bypass','mkE4SmallQueue3.v',"assign RDY_enq = dut_count != 2'd3 ;","assign RDY_enq = 1'b1;",'ring',20,['EN_enq','EN_deq','EN_clear']),]
def hashf(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def run(mut):
 pid,name,dut,old,new,top,depth,ens=mut
 d=OUT/'mutations'/pid; d.mkdir(parents=True,exist_ok=True)
 src=F/'build'/dut; text=src.read_text(); assert old in text,(pid,'mutation pattern missing')
 with tempfile.TemporaryDirectory(prefix='e4-mut-') as td:
  td=pathlib.Path(td); md=td/dut; md.write_text(text.replace(old,new,1))
  (d/'mutation.diff').write_text(f'--- a/{dut}\n+++ b/{dut}\n@@\n-{old}\n+{new}\n')
  (d/'mutation-metadata.json').write_text(json.dumps({'original':str(src),'original_sha256':hashf(src),'mutated_sha256':hashf(md),'old':old,'new':new,'temporary_copy':str(md),'preserved':True},indent=2)+'\n')
  reads=f'read_verilog -sv -formal {LIB}/FIFO2.v\nread_verilog -sv -formal {LIB}/SizedFIFO.v\nread_verilog -sv -formal {LIB}/RWire.v\nread_verilog -sv -formal {md}\n'
  reads+=f'read_verilog -sv -formal {F}/harness/e4_{top}.v\n'
  args=[]
  if top!='replay_lookup': args=['-set-at','1','RST_N','0','-set-at',str(depth),'RST_N','1']
  for e in ens: args += ['-set-at','1',e,'0','-set-at',str(depth),e,'0']
  if top=='replay_lookup':
   cmd=f'{reads}prep -top e4_replay_lookup\nflatten\nasync2sync\nopt\nmemory_map\nsat -verify -prove-asserts -set-assumes -seq {depth} -set-init-zero -show-inputs -show-regs'
  else:
   cmd=f'{reads}prep -top e4_{top}\nflatten\nasync2sync\nopt\nmemory_map\nsat -verify -prove-asserts -set-assumes -seq {depth} -set-init-zero '+ ' '.join(args)+' -show-inputs -show-regs'
  (d/'yosys-command.txt').write_text(cmd+'\n')
  t=time.time(); p=subprocess.run(['/usr/bin/yosys','-Q','-T','-p',cmd],cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=240)
  (d/'proof.log').write_text(p.stdout); (d/'process-status.txt').write_text(f'exit_code={p.returncode}\nelapsed_seconds={time.time()-t:.3f}\n')
  m=re.search(r'SAT proof finished - no model found: SUCCESS!',p.stdout)
  if m: status='ESCAPED'
  elif 'proof did fail' in p.stdout or re.search(r'SAT proof finished - model found: FAIL!',p.stdout): status='FAIL'
  elif 'ERROR:' in p.stdout: status='ERROR'
  else: status='UNKNOWN'
  relevant=status=='FAIL' and bool(re.search(r'\$formal\$.*e4_[A-Za-z0-9_]+\.v:[0-9]+\$[0-9]+_CHECK',p.stdout))
  return {'property':pid,'mutation':name,'depth':depth,'status':status,'relevant_counterexample':relevant,'diff':str((d/'mutation.diff').relative_to(ROOT)),'log':str((d/'proof.log').relative_to(ROOT))}
res=[run(m) for m in MUTS]
(OUT/'mutation-evidence.json').write_text(json.dumps(res,indent=2)+'\n')
print(json.dumps(res,indent=2))
