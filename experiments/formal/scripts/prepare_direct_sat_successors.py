#!/usr/bin/env python3
"""Prepare direct SAT safety checks using explicit violation predicates (no induction)."""
import pathlib,re,hashlib
ROOT=pathlib.Path(__file__).resolve().parents[3];BASE=ROOT/'results/experiments/E4/integrity-reaudit'
SPECS=[
 ('P1L',20,'P1K','experiments/formal/build/mkE4Decoder.v','e4_doorbell',
  "sampled && prev_rst && RST_N && (((EN_out && RDY_out) && !(delivered<accepted)) || ((EN_out && RDY_out) && out_value!=scoreboard[delivered[3:0]]) || (out_valid && !(delivered<accepted)))"),
 ('P2L',20,'P2G','experiments/formal/build/mkE4QpState.v','e4_qp_state',
  "sampled && prev_rst && RST_N && ((out_valid && req_count[out_value[1:0]]==0) || (out_valid && (out_value[24:21]!=q_qpn[out_value[1:0]*4+q_head[out_value[1:0]]] || out_value[20:18]!=q_pmtu[out_value[1:0]*4+q_head[out_value[1:0]]] || out_value[17:0]!=q_count[out_value[1:0]*4+q_head[out_value[1:0]]] || out_value[42:19]!=next_psn[out_value[1:0]] || out_value[68:43]!=0)) || ((EN_out && RDY_out) && (!out_valid || out_value[42:19]!=next_psn[out_value[1:0]])))"),
 ('P2M',24,'P2H','experiments/formal/build/mkE4QpStateSeam.v','e4_qp_concurrent',
  "sampled && prev_rst && RST_N && ((out_valid && !(committed<issued)) || (out_valid && out_value!=issued_resp[committed[3:0]]))"),
 ('P3L',40,'P3I','experiments/formal/build/mkE4Ordered.v','e4_ordered',
  "sampled && prev_rst && RST_N && ((req_valid && !watermark_ok) || (credit_valid && !watermark_ok))"),
]
for pid,depth,srcpid,design,top,violation in SPECS:
 src=BASE/'direct-bmc'/srcpid/str(depth);d=BASE/'direct-sat'/pid/str(depth);d.mkdir(parents=True,exist_ok=False)
 text=(src/'harness.v').read_text()
 text=text.replace('endmodule',f' output wire violation;\n assign violation={violation};\nendmodule')
 (d/'harness.v').write_text(text)
 inputs=[ROOT/design,d/'harness.v']
 for lib in ['FIFO2.v','SizedFIFO.v','RWire.v']:
  p=pathlib.Path('/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog')/lib
  if p.is_file():inputs.append(p)
 (d/'input-sha256.txt').write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p if p.is_absolute() else p.relative_to(ROOT)}\n' for p in inputs))
 cmds=['read_verilog -sv -formal '+str(p) for p in inputs]+['prep -top '+top,'flatten','async2sync','opt','memory_map']
 seq=f'sat -seq {depth} -set-assumes -set-init-zero -set-at 1 RST_N 0 -set-at {depth} RST_N 1'
 for en in {'P1L':['EN_in','EN_out'],'P2L':['EN_in','EN_out'],'P2M':['EN_in','EN_out','EN_cfg','EN_cfg_deq'],'P3L':['EN_flag','EN_retire','EN_req_deq']}[pid]: seq+=f' -set-at 1 {en} 0 -set-at {depth} {en} 0'
 (d/'safety-yosys-command.txt').write_text('\n'.join(cmds+[seq+' -set violation 1 -show-inputs -show-public'])+'\n')
 reach=seq.replace(' -set violation 1',' -prove reach_witness 0')+' -show-inputs -show-public'
 (d/'reachability-yosys-command.txt').write_text('\n'.join(cmds+[reach])+'\n')
 print(pid)
