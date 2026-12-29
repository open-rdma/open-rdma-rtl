#!/usr/bin/env python3
"""Create fresh immutable integrity-successor directories; never overwrite evidence."""
import datetime,hashlib,json,pathlib,shutil,subprocess
ROOT=pathlib.Path(__file__).resolve().parents[3]
BASE=ROOT/'results/experiments/E4/integrity-reaudit'
JOBS=[
 ('P1H',20,'experiments/formal/build/mkE4Decoder.v','P1H-20-harness.v',['/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/FIFO2.v']),
 ('P3G',40,'experiments/formal/build/mkE4Ordered.v','P3G-40-harness.v',['/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/FIFO2.v','/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/SizedFIFO.v','/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/RWire.v']),
]
for pid,depth,design,hname,support in JOBS:
 d=BASE/'successors'/pid/str(depth)
 d.mkdir(parents=True,exist_ok=False)
 shutil.copyfile(BASE/'successor-inputs'/hname,d/'harness.v')
 inputs=[ROOT/design,d/'harness.v']+[pathlib.Path(x) for x in support]
 (d/'input-sha256.txt').write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p if p.is_absolute() else p.relative_to(ROOT)}\n' for p in inputs))
 cmds=['read_verilog -sv -formal '+str(p) for p in inputs]
 cmds+=['prep -top '+('e4_doorbell' if pid=='P1H' else 'e4_ordered'),'flatten','async2sync','opt','memory_map']
 seq='sat -verify -prove-asserts -set-assumes -seq '+str(depth)+' -set-init-zero'
 if pid=='P1H':
  seq+=' -set-at 1 RST_N 0 -set-at 20 RST_N 1 -set-at 1 EN_in 0 -set-at 20 EN_in 0 -set-at 1 EN_out 0 -set-at 20 EN_out 0'
 else:
  seq+=' -set-at 1 RST_N 0 -set-at 40 RST_N 1 -set-at 1 EN_flag 0 -set-at 40 EN_flag 0 -set-at 1 EN_retire 0 -set-at 40 EN_retire 0 -set-at 1 EN_req_deq 0 -set-at 40 EN_req_deq 0'
 cmds += [seq+' -show-inputs -show-regs']
 (d/'yosys-command.txt').write_text('\n'.join(cmds)+'\n')
 (d/'tool-versions.txt').write_text(subprocess.check_output(['yosys','-V'],text=True).strip()+'\n')
 (d/'launched_utc.txt').write_text(datetime.datetime.now(datetime.timezone.utc).isoformat()+'\n')
 print(d)
