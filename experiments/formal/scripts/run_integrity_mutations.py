#!/usr/bin/env python3
"""Run targeted output mutations against clean bounded proofs; no production edits."""
import datetime,hashlib,json,pathlib,subprocess
ROOT=pathlib.Path(__file__).resolve().parents[3]
BASE=ROOT/'results/experiments/E4/integrity-reaudit'
S=json.loads((ROOT/'results/experiments/E4/formal-summary.json').read_text())
JOBS=[
 ('P1F',20,'results/experiments/E4/formal/P1F/20/harness.v','experiments/formal/build/mkE4Decoder.v','assign decodedOut_first = dut_decodedQ$D_OUT ;','assign decodedOut_first = dut_decodedQ$D_OUT ^ 88\'d1 ;','decoded-output-bitflip'),
 ('P1H',20,'results/experiments/E4/integrity-reaudit/successors/P1H/20/harness.v','experiments/formal/build/mkE4Decoder.v','assign decodedOut_first = dut_decodedQ$D_OUT ;','assign decodedOut_first = dut_decodedQ$D_OUT ^ 88\'d1 ;','decoded-output-bitflip'),
 ('P2F',20,'results/experiments/E4/formal/P2F/20/harness.v','experiments/formal/build/mkE4QpState.v','assign reserve_response_first = dut_reserveRespQ$D_OUT ;','assign reserve_response_first = dut_reserveRespQ$D_OUT ^ 69\'d1 ;','response-output-bitflip'),
 ('P2CS',24,'results/experiments/E4/formal/P2CS/24/harness.v','experiments/formal/build/mkE4QpStateSeam.v','assign reserve_response_first = dut_reserveRespQ$D_OUT ;','assign reserve_response_first = dut_reserveRespQ$D_OUT ^ 69\'d1 ;','response-output-bitflip'),
 ('P3G',40,'results/experiments/E4/integrity-reaudit/successors/P3G/40/harness.v','experiments/formal/build/mkE4Ordered.v','assign flagRequestOut_notEmpty =','assign flagRequestOut_notEmpty = 1\'b1 ||','force-flag-valid'),
]
for pid,depth,harness,design,old,new,name in JOBS:
 d=BASE/'mutations'/pid/str(depth); d.mkdir(parents=True,exist_ok=False)
 hp=ROOT/harness; dp=ROOT/design
 htext=hp.read_text(); dtext=dp.read_text()
 assert dtext.count(old)==1,(pid,dtext.count(old))
 (d/'harness.v').write_text(htext); (d/'mutated-design.v').write_text(dtext.replace(old,new))
 inputs=[d/'mutated-design.v',d/'harness.v']
 support=['/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/FIFO2.v']
 if pid in {'P2F','P2CS'}: support=[]
 if pid=='P3G': support += ['/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/SizedFIFO.v','/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/RWire.v']
 inputs += [pathlib.Path(x) for x in support]
 (d/'input-sha256.txt').write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p if p.is_absolute() else p.relative_to(ROOT)}\n' for p in inputs))
 (d/'mutation.diff').write_text(f'--- {design}\n+++ {design} (mutated)\n@@\n-{old}\n+{new}\n')
 cmds=['read_verilog -sv -formal '+str(p) for p in inputs]
 cmds += ['prep -top '+{'P1F':'e4_doorbell','P1H':'e4_doorbell','P2F':'e4_qp_state','P2CS':'e4_qp_concurrent','P3G':'e4_ordered'}[pid],'flatten','async2sync','opt','memory_map']
 seq='sat -verify -prove-asserts -set-assumes -seq '+str(depth)+' -set-init-zero'
 pins=' -set-at 1 RST_N 0 -set-at '+str(depth)+' RST_N 1'
 for en in ({'P1F':['EN_in','EN_out'],'P1H':['EN_in','EN_out'],'P2F':['EN_in','EN_out'],'P2CS':['EN_in','EN_out','EN_cfg','EN_cfg_deq'],'P3G':['EN_flag','EN_retire','EN_req_deq']}[pid]):
  pins+=f' -set-at 1 {en} 0 -set-at {depth} {en} 0'
 cmds += [seq+pins+' -show-inputs -show-regs']
 (d/'yosys-command.txt').write_text('\n'.join(cmds)+'\n')
 (d/'tool-versions.txt').write_text(subprocess.check_output(['yosys','-V'],text=True))
 (d/'launched_utc.txt').write_text(datetime.datetime.now(datetime.timezone.utc).isoformat()+'\n')
 with (d/'yosys-stdout.log').open('w') as out,(d/'yosys-stderr.log').open('w') as err:
  p=subprocess.run(['yosys','-Q','-T','-p','\n'.join(cmds)],cwd=ROOT,stdout=out,stderr=err)
 (d/'proof.log').write_bytes((d/'yosys-stdout.log').read_bytes()+(d/'yosys-stderr.log').read_bytes())
 (d/'process-status.txt').write_text(f'exit_code={p.returncode}\n')
 print(pid,p.returncode,'FAIL' if 'SAT proof finished - model found: FAIL!' in (d/'proof.log').read_text() else 'NO_FAIL',flush=True)
