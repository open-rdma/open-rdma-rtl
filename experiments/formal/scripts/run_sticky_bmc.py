#!/usr/bin/env python3
"""Sticky-violation direct bounded SAT: prove only the final timestep, no induction."""
import pathlib,re,hashlib,subprocess
ROOT=pathlib.Path(__file__).resolve().parents[3];BASE=ROOT/'results/experiments/E4/integrity-reaudit'
SPECS=[('P1M',20,'P1L','experiments/formal/build/mkE4Decoder.v','e4_doorbell',['EN_in','EN_out']),('P2N',20,'P2L','experiments/formal/build/mkE4QpState.v','e4_qp_state',['EN_in','EN_out']),('P2O',24,'P2M','experiments/formal/build/mkE4QpStateSeam.v','e4_qp_concurrent',['EN_in','EN_out','EN_cfg','EN_cfg_deq']),('P3M',40,'P3L','experiments/formal/build/mkE4Ordered.v','e4_ordered',['EN_flag','EN_retire','EN_req_deq'])]
for pid,depth,srcpid,design,top,ens in SPECS:
 src=BASE/'direct-sat-v2'/srcpid/str(depth);d=BASE/'sticky-bmc'/pid/str(depth);d.mkdir(parents=True,exist_ok=False)
 text=(src/'harness.v').read_text();m=re.search(r' assign violation=(.*?);\nendmodule',text);assert m
 expr=m.group(1);text=text[:m.start()]+' endmodule'+text[m.end():]
 text=text.replace('endmodule',' reg violation_seen;\n always @(posedge CLK) begin\n  if (!RST_N) violation_seen<=1\'b0;\n  else if ('+expr+') violation_seen<=1\'b1;\n end\n assign violation=violation_seen || ('+expr+');\nendmodule')
 (d/'harness.v').write_text(text)
 inputs=[ROOT/design,d/'harness.v']
 for lib in ['FIFO2.v','SizedFIFO.v','RWire.v']:
  p=pathlib.Path('/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog')/lib
  if p.is_file():inputs.append(p)
 (d/'input-sha256.txt').write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p if p.is_absolute() else p.relative_to(ROOT)}\n' for p in inputs))
 cmds=['read_verilog -sv -formal '+str(p) for p in inputs]+['prep -top '+top,'flatten','async2sync','opt','memory_map']
 seq=f'sat -seq {depth} -prove-skip {depth-1} -prove violation 0 -set-assumes -set-init-zero -set-at 1 RST_N 0 -set-at {depth} RST_N 1'
 for en in ens:seq+=f' -set-at 1 {en} 0 -set-at {depth} {en} 0'
 (d/'safety-yosys-command.txt').write_text('\n'.join(cmds+[seq+' -show-inputs -show-public'])+'\n')
 with (d/'proof.log').open('w') as out:p=subprocess.run(['yosys','-Q','-T','-p','\n'.join(cmds+[seq+' -show-inputs -show-public'])],cwd=ROOT,stdout=out,stderr=subprocess.STDOUT)
 (d/'process-status.txt').write_text(f'exit_code={p.returncode}\n')
 log=(d/'proof.log').read_text();print(pid,p.returncode,[x for x in log.splitlines() if 'SAT proof finished' in x or 'ERROR:' in x],flush=True)
