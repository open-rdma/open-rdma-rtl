#!/usr/bin/env python3
"""Create direct-BMC successors: no global initial assumptions, one monitor driver."""
import pathlib,re,shutil,hashlib,subprocess,datetime
ROOT=pathlib.Path(__file__).resolve().parents[3]
BASE=ROOT/'results/experiments/E4/integrity-reaudit'
SPECS=[
 ('P1K',20,'results/experiments/E4/formal/P1F/20/harness.v','experiments/formal/build/mkE4Decoder.v','e4_doorbell'),
 ('P2G',20,'results/experiments/E4/formal/P2F/20/harness.v','experiments/formal/build/mkE4QpState.v','e4_qp_state'),
 ('P2H',24,'results/experiments/E4/formal/P2CS/24/harness.v','experiments/formal/build/mkE4QpStateSeam.v','e4_qp_concurrent'),
 ('P3H',40,'results/experiments/E4/integrity-reaudit/successors/P3G/40/harness.v','experiments/formal/build/mkE4Ordered.v','e4_ordered'),
]
for pid,depth,src,design,top in SPECS:
 d=BASE/'direct-bmc'/pid/str(depth);d.mkdir(parents=True,exist_ok=False)
 text=(ROOT/src).read_text()
 text=re.sub(r'^\s*initial begin assume\(!RST_N\).*?end\s*$','',text,flags=re.M)
 text=text.replace('reg [15:0] accepted;','reg [15:0] accepted;').replace('reg [15:0] delivered;','reg [15:0] delivered;')
 if pid in {'P2G','P2H'}:
  # Move the three registered assertions to a combinational assertion block.
  old="""   if (sampled && prev_rst && RST_N) begin
    assert(!out_valid || (req_count[out_value[1:0]]!=0));
    if (out_valid) begin
     assert(out_value[24:21]==q_qpn[out_value[1:0]*4+q_head[out_value[1:0]]]);
     assert(out_value[20:18]==q_pmtu[out_value[1:0]*4+q_head[out_value[1:0]]]);
     assert(out_value[17:0]==q_count[out_value[1:0]*4+q_head[out_value[1:0]]]);
     assert(out_value[42:19]==next_psn[out_value[1:0]]);
     assert(out_value[68:43]==0);
    end
   end
"""
  if pid=='P2H':
   old="""   if(sampled && prev_rst) begin
    assert(!out_valid || committed<issued);
    if(out_valid) begin
     assert(out_value==issued_resp[committed[3:0]]);
    end
   end
"""
  assert old in text,(pid,'assert block not found')
  text=text.replace(old,'')
  extra=""" always @* begin
  if (sampled && prev_rst && RST_N) begin
   assert(!out_valid || committed<issued);
   if (out_valid) assert(out_value==issued_resp[committed[3:0]]);
  end
 end
""" if pid=='P2H' else """ always @* begin
  if (sampled && prev_rst && RST_N) begin
   assert(!out_valid || (req_count[out_value[1:0]]!=0));
   if (out_valid) begin
    assert(out_value[24:21]==q_qpn[out_value[1:0]*4+q_head[out_value[1:0]]]);
    assert(out_value[20:18]==q_pmtu[out_value[1:0]*4+q_head[out_value[1:0]]]);
    assert(out_value[17:0]==q_count[out_value[1:0]*4+q_head[out_value[1:0]]]);
    assert(out_value[42:19]==next_psn[out_value[1:0]]);
    assert(out_value[68:43]==0);
   end
  end
 end
"""
  # P2F keeps its dequeue assertion, but checks it combinationally against the
  # pre-edge monitor state; it is inside the sequential else in the source.
  deq="   if (EN_out && RDY_out) begin assert(out_valid); assert(out_value[42:19]==next_psn[out_value[1:0]]); end\n"
  if pid=='P2G':
   assert deq in text;text=text.replace(deq,'')
   extra=extra.replace(' end\nendmodule',' end\nendmodule')
   extra += """ always @* begin
  if (EN_out && RDY_out) begin
   assert(out_valid);
   assert(out_value[42:19]==next_psn[out_value[1:0]]);
  end
 end
"""
  text=text.replace('endmodule',extra+'endmodule')
 # Add a passive reach witness. No assumption forces this predicate.
 witness={'P1K':'sampled && prev_rst && accepted>0 && delivered>0','P2G':'sampled && prev_rst && out_valid','P2H':'sampled && prev_rst && out_valid && committed>0','P3H':'sampled && prev_rst && req_valid && watermark_ok'}[pid]
 text=text.replace(' output wire RDY_out);',' output wire RDY_out, output wire reach_witness);')
 if pid in {'P2G','P2H'}:
  text=text.replace(' output wire RDY_cfg_deq, output wire issue_fire, output wire [49:0] issue_value);',' output wire RDY_cfg_deq, output wire issue_fire, output wire [49:0] issue_value, output wire reach_witness);')
 if pid=='P3H': text=text.replace(' output wire [23:0] ack_psn);',' output wire [23:0] ack_psn, output wire reach_witness);')
 text=text.replace('endmodule',f' assign reach_witness={witness};\nendmodule')
 (d/'harness.v').write_text(text)
 inputs=[ROOT/design,d/'harness.v']
 for lib in ['FIFO2.v','SizedFIFO.v','RWire.v']:
  p=pathlib.Path('/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog')/lib
  if p.is_file(): inputs.append(p)
 (d/'input-sha256.txt').write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p if p.is_absolute() else p.relative_to(ROOT)}\n' for p in inputs))
 cmds=['read_verilog -sv -formal '+str(p) for p in inputs]+['prep -top '+top,'flatten','async2sync','opt','memory_map']
 seq=f'sat -seq {depth} -prove-asserts -set-assumes -set-init-zero -set-at 1 RST_N 0 -set-at {depth} RST_N 1'
 for en in {'P1K':['EN_in','EN_out'],'P2G':['EN_in','EN_out'],'P2H':['EN_in','EN_out','EN_cfg','EN_cfg_deq'],'P3H':['EN_flag','EN_retire','EN_req_deq']}[pid]: seq+=f' -set-at 1 {en} 0 -set-at {depth} {en} 0'
 (d/'safety-yosys-command.txt').write_text('\n'.join(cmds+[seq+' -show-inputs -show-regs'])+'\n')
 reach=seq.replace('-prove-asserts ','').replace(' -show-inputs -show-regs',' -prove reach_witness 0 -show-inputs')
 (d/'reachability-yosys-command.txt').write_text('\n'.join(cmds+[reach])+'\n')
 (d/'tool-versions.txt').write_text(subprocess.check_output(['yosys','-V'],text=True))
 (d/'launched_utc.txt').write_text(datetime.datetime.now(datetime.timezone.utc).isoformat()+'\n')
 print(pid,flush=True)
