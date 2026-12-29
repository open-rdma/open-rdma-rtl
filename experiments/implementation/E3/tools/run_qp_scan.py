#!/usr/bin/env python3
"""Run real M0-M3 differential workloads for experiment-local QP variants."""
from __future__ import annotations
import argparse, hashlib, json, os, shutil, subprocess, sys
from pathlib import Path
from cocotb_tools.runner import get_runner

ROOT=Path(__file__).resolve().parents[4]; HERE=Path(__file__).resolve().parent
BSC=Path("/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc"); VER=Path("/home/ziheng/.local/opt/rdma-sim/bin/verilator")
PRIMITIVES=["FIFO1.v","FIFO2.v","SizedFIFO.v","RevertReg.v","RegFile.v","BRAM1.v","BRAM2.v"]


def run(cmd,log,env):
    with log.open("w") as f: subprocess.run(cmd,cwd=ROOT,env=env,stdout=f,stderr=subprocess.STDOUT,check=True)


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("--qp",type=int,choices=(1,2,4),required=True)
    p.add_argument("--seed",type=int,default=1); p.add_argument("--run-id",required=True)
    p.add_argument("--output-root",type=Path,default=ROOT/"results/experiments/E3-functional-20261226"); a=p.parse_args()
    out=a.output_root.resolve()/a.run_id
    if out.exists(): raise RuntimeError(f"Refusing existing {out}")
    build=out/"rtl"; sim=out/"sim"; build.mkdir(parents=True); sim.mkdir()
    env=dict(os.environ); env.pop("PYTHONHOME",None); env.pop("PYTHONPATH",None)
    env["PATH"]=os.pathsep.join([str(ROOT/"shared/tools/verilator_helpers"),str(VER.parent),env["PATH"]]); env["VERILATOR_ROOT"]=str(VER.parent.parent/"share/verilator")
    env.update({"E3_QP_COUNT":str(a.qp),"E3_SEED":str(a.seed),"E3_EVIDENCE_DIR":str(sim)})
    env["PYTHONPATH"]=os.pathsep.join([str(sim),str(ROOT/"shared/python"),str(ROOT/"integrations/tx/cocotb"),
        str(ROOT/"m0_doorbell_analysis/cocotb"),str(ROOT/"experiments/implementation/variants/harness")])
    src=HERE/"qp"/f"q{a.qp}"/"src"
    paths=[src,ROOT/"m0_doorbell_analysis/src",ROOT/"m1_dma_engine/src",ROOT/"m2_packet_assembly/src",
           ROOT/"m3_mrc_tx_scheduler/src",ROOT/"integrations/tx/src",ROOT/"shared/bsv/common",ROOT/"shared/bsv/tx"]
    cmd=[str(BSC),"-u","-check-assert","-verilog","-elab","-p",":".join(map(str,paths))+":+",
         "-bdir",str(build),"-vdir",str(build),"-info-dir",str(build),"-g","mkTxTop",str(ROOT/"integrations/tx/src/TxTop.bsv")]
    run(cmd,out/"bsc.log",env); (out/"bsc-command.json").write_text(json.dumps(cmd,indent=2)+"\n")
    prims=BSC.resolve().parent.parent/"lib/Verilog"; sources=[*(prims/n for n in PRIMITIVES),*sorted(build.glob("*.v"))]
    runner=get_runner("verilator"); runner.executable=str(VER); runner._build_command_orig=runner._build_command
    def patched():
        cmds=runner._build_command_orig(); cmds[0][0]=str(VER)
        for command in cmds:
            for i,token in enumerate(command):
                if Path(str(token)).name=="verilator_includer": command[i:i]=[str(ROOT/"shared/tools/verilator_helpers/python3")]; break
        return cmds
    runner._build_command=patched
    text=(ROOT/"experiments/implementation/variants/harness/e3_test.py").read_text()
    text=text.replace('starts = {0: 0xFFFFF0, 1: 0xFFFFFF, 2: 0x800000, 3: 0x10}',
                      'starts = {qpn: (0xFFFFF0 + qpn * 0x17) & 0xFFFFFF for qpn in range(int(os.environ["E3_QP_COUNT"]))}')
    text=text.replace('qps={0: 0, 1: 1, 2: 2, 3: 3}', 'qps={qpn: qpn % 5 for qpn in range(int(os.environ["E3_QP_COUNT"]))}')
    text=text.replace('M0Submission(rng.randrange(4)', 'M0Submission(rng.randrange(int(os.environ["E3_QP_COUNT"]))')
    text=text.replace('"variant": variant, "seed": seed, "suite": suite,',
                      '"variant": variant, "seed": seed, "suite": suite, "qp_count": int(os.environ["E3_QP_COUNT"]),\n        "workload": [{"qpn": s.qpn, "slot_id": s.slot_id, "length": s.length, "debug_seq": s.debug_seq} for s in messages],')
    (sim/"qp_differential.py").write_text(text)
    vcmd=[str(VER),"--cc","--no-timing","-j","2","--Wno-fatal","--top-module","mkTxTop","--Mdir",str(sim),"-CFLAGS","-O0",*map(str,sources)]
    run(vcmd,out/"verilator-elaborate.log",env)
    saved={k:os.environ.get(k) for k in ("PATH","PYTHONHOME","PYTHONPATH")}
    os.environ.update({"PATH":env["PATH"],"PYTHONHOME":"","PYTHONPATH":env["PYTHONPATH"]})
    try: runner.build(sources=sources,hdl_toplevel="mkTxTop",build_dir=sim,always=True,build_args=["--Wno-fatal","--no-timing","-O0","--compiler","gcc"])
    finally:
        for k,v in saved.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
    for path in reversed(env["PYTHONPATH"].split(os.pathsep)): sys.path.insert(0,path)
    runner.test(test_module="qp_differential",hdl_toplevel="mkTxTop",build_dir=sim,test_dir=sim,extra_env=env,
                results_xml="results.xml",log_file=out/"simulation.log")
    shutil.copy2(HERE/"qp_negative_control.py",sim/"qp_negative_control.py")
    import xml.etree.ElementTree as ET
    suites=list(ET.parse(sim/"results.xml").getroot().iter("testsuite"))
    controls={}
    cases=["upper_address","lower_address"] + (["config"] if a.qp<4 else [])
    for case in cases:
        extra=dict(env); extra["E3_QP_NEGATIVE_CASE"]=case
        xml_name="results-negative.json" if case=="upper_address" else f"results-negative-{case}.json"
        log_name="negative-control.log" if case=="upper_address" else f"negative-{case}.log"
        runner.test(test_module="qp_negative_control",hdl_toplevel="mkTxTop",build_dir=sim,test_dir=sim,extra_env=extra,
                    results_xml=xml_name,log_file=out/log_name)
        negative=list(ET.parse(sim/xml_name).getroot().iter("testsuite"))
        marker="TX MVP QPN out of range" if case=="config" else "M0_DOORBELL_INVALID_ADDRESS"
        controls[case]=bool(negative) and any(int(s.attrib.get("failures","0"))==1 for s in negative) and marker in (out/log_name).read_text()
    negative_ok=all(controls.values())
    passed=(bool(suites) and all(int(s.attrib["failures"])==0 and int(s.attrib["errors"])==0 and int(s.attrib["skipped"])==0 for s in suites) and negative_ok)
    semantic=json.loads((sim/"semantic.json").read_text())
    inputs=["m0_doorbell_analysis/src/TxMvpTypes.bsv","m0_doorbell_analysis/src/TxPacketCountPipeline.bsv",
            "m0_doorbell_analysis/src/DoorbellIngress.bsv","m0_doorbell_analysis/src/TxMvp.bsv","m0_doorbell_analysis/src/TxTables.bsv",
            "integrations/tx/src/TxTop.bsv","experiments/implementation/variants/harness/e3_test.py",
            "experiments/implementation/E3/tools/derive_qp.py","experiments/implementation/E3/tools/run_qp_scan.py",
            "experiments/implementation/E3/tools/qp_negative_control.py",
            "experiments/implementation/E3/tools/check_qp_m3_scan.py",
            "experiments/implementation/E3/tools/functional_evidence.py"]
    inputs.extend(str(f.relative_to(ROOT)) for f in sorted(src.glob("*.bsv")))
    for directory in ['m1_dma_engine/src', 'm2_packet_assembly/src', 'm3_mrc_tx_scheduler/src', 'integrations/tx/src', 'shared/bsv/common', 'shared/bsv/tx', 'shared/python/openrdma_flow_tb/tx/model', 'shared/python/openrdma_flow_tb/tx/bfm', 'integrations/tx/cocotb']:
        inputs.extend(str(f.relative_to(ROOT)) for f in sorted((ROOT/directory).glob("*"))
                      if f.suffix in (".bsv", ".py") and str(f.relative_to(ROOT)) not in inputs)
    manifest={"run_id":a.run_id,"qp_count":a.qp,"seed":a.seed,"status":"PASS" if passed else "FAIL",
              "scope":"Real M0-M3 production model differential with legal QP subset; not cycle equivalence/timing",
              "tests":sum(int(s.attrib["tests"]) for s in suites),"negative_address_control":negative_ok,"negative_controls":controls,
              "request_count":semantic["request_count"],
              "request_sha256":semantic["request_sha256"],"next_request_id":semantic["next_request_id"],
              "provenance":{rel:hashlib.sha256((ROOT/rel).read_bytes()).hexdigest() for rel in inputs},
              "variant":json.loads((HERE/"qp/provenance.json").read_text())["variants"][str(a.qp)]}
    from functional_evidence import seal
    seal(out, manifest)
    subprocess.run([os.sys.executable,str(HERE/"check_qp_m3_scan.py"),"--run-dir",str(out),"--kind","qp",
                    "--output",str(out/"independent-validation.json")],check=True)
    print(json.dumps(manifest,indent=2,sort_keys=True))


if __name__=="__main__": main()
