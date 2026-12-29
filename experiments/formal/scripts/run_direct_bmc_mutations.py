#!/usr/bin/env python3
"""Direct-BMC output mutations on clean successors; immutable directories."""
import pathlib,hashlib,subprocess
ROOT=pathlib.Path(__file__).resolve().parents[3];BASE=ROOT/'results/experiments/E4/integrity-reaudit'
JOBS=[
 ('P1K',20,'decoded-output-bitflip','experiments/formal/build/mkE4Decoder.v','assign decodedOut_first = dut_decodedQ$D_OUT ;',"assign decodedOut_first = dut_decodedQ$D_OUT ^ 88'd1 ;"),
 ('P2G',20,'response-output-bitflip','experiments/formal/build/mkE4QpState.v','assign reserve_response_first = dut_reserveRespQ$D_OUT ;',"assign reserve_response_first = dut_reserveRespQ$D_OUT ^ 69'd1 ;"),
 ('P2H',24,'response-output-bitflip','experiments/formal/build/mkE4QpStateSeam.v','assign reserve_response_first = dut_reserveRespQ$D_OUT ;',"assign reserve_response_first = dut_reserveRespQ$D_OUT ^ 69'd1 ;"),
 ('P3I',40,'force-flag-valid','experiments/formal/build/mkE4Ordered.v','assign flagRequestOut_notEmpty =',"assign flagRequestOut_notEmpty = 1'b1 ||"),
]
for pid,depth,name,design,old,new in JOBS:
 d=BASE/'direct-bmc-mutations'/pid/str(depth);d.mkdir(parents=True,exist_ok=False)
 src=BASE/'direct-bmc'/pid/str(depth);text=(src/'harness.v').read_text();dtext=(ROOT/design).read_text();assert dtext.count(old)==1
 (d/'harness.v').write_text(text);(d/'mutated-design.v').write_text(dtext.replace(old,new))
 inputs=[d/'mutated-design.v',d/'harness.v']
 for lib in ['FIFO2.v','SizedFIFO.v','RWire.v']:
  p=pathlib.Path('/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog')/lib
  if p.is_file():inputs.append(p)
 (d/'input-sha256.txt').write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p if p.is_absolute() else p.relative_to(ROOT)}\n' for p in inputs))
 (d/'mutation.diff').write_text(f'--- {design}\n+++ mutated\n@@\n-{old}\n+{new}\n')
 cmd=(src/'safety-yosys-command.txt').read_text().replace(str(ROOT/design),str(d/'mutated-design.v')).replace(str(src/'harness.v'),str(d/'harness.v'))
 (d/'yosys-command.txt').write_text(cmd)
 with (d/'proof.log').open('w') as out:p=subprocess.run(['yosys','-Q','-T','-p',cmd],cwd=ROOT,stdout=out,stderr=subprocess.STDOUT)
 (d/'process-status.txt').write_text(f'exit_code={p.returncode}\n')
 text=(d/'proof.log').read_text();print(pid,p.returncode,[x for x in text.splitlines() if 'SAT proof finished' in x or 'ERROR:' in x],flush=True)
