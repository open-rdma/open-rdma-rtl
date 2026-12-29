#!/usr/bin/env python3
"""Run M3 physical channel-depth differential and capacity tests."""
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
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("--depth",type=int,choices=(1,2,4),required=True)
    p.add_argument("--seed",type=int,default=1); p.add_argument("--run-id",required=True)
    p.add_argument("--output-root",type=Path,default=ROOT/"results/experiments/E3-functional-20261226"); a=p.parse_args()
    out=a.output_root.resolve()/a.run_id
    if out.exists(): raise RuntimeError(f"Refusing existing {out}")
    build=out/"rtl"; sim=out/"sim"; build.mkdir(parents=True); sim.mkdir()
    env=dict(os.environ); env.pop("PYTHONHOME",None); env.pop("PYTHONPATH",None)
    env["PATH"]=os.pathsep.join([str(ROOT/"shared/tools/verilator_helpers"),str(VER.parent),env["PATH"]]); env["VERILATOR_ROOT"]=str(VER.parent.parent/"share/verilator")
    env.update({"E3_M3_DEPTH":str(a.depth),"E3_SEED":str(a.seed),"E3_EVIDENCE_DIR":str(sim)})
    env["PYTHONPATH"]=os.pathsep.join([str(sim),str(ROOT/"shared/python"),str(ROOT/"m3_mrc_tx_scheduler/cocotb"),str(ROOT/"m3_mrc_tx_scheduler/cocotb/tests")])
    src=HERE/"m3depth"/f"d{a.depth}"/"src"
    paths=[src,ROOT/"m3_mrc_tx_scheduler/src",ROOT/"shared/bsv/common",ROOT/"shared/bsv/tx"]
    cmd=[str(BSC),"-u","-check-assert","-verilog","-elab","-p",":".join(map(str,paths))+":+",
         "-bdir",str(build),"-vdir",str(build),"-info-dir",str(build),"-g","mkTestM3",str(ROOT/"m3_mrc_tx_scheduler/tb/TestM3.bsv")]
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
    shutil.copy2(HERE/"m3depth_functional_test.py",sim/"depth_scheduler.py")
    vcmd=[str(VER),"--cc","--no-timing","-j","2","--Wno-fatal","--top-module","mkTestM3","--Mdir",str(sim),"-CFLAGS","-O0",*map(str,sources)]
    run(vcmd,out/"verilator-elaborate.log",env)
    saved={k:os.environ.get(k) for k in ("PATH","PYTHONHOME","PYTHONPATH")}
    os.environ.update({"PATH":env["PATH"],"PYTHONHOME":"","PYTHONPATH":env["PYTHONPATH"]})
    try: runner.build(sources=sources,hdl_toplevel="mkTestM3",build_dir=sim,always=True,build_args=["--Wno-fatal","--no-timing","-O0","--compiler","gcc"])
    finally:
        for k,v in saved.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
    for path in reversed(env["PYTHONPATH"].split(os.pathsep)): sys.path.insert(0,path)
    runner.test(test_module="depth_scheduler",hdl_toplevel="mkTestM3",build_dir=sim,test_dir=sim,extra_env=env,
                results_xml="results.xml",log_file=out/"simulation.log")
    shutil.copy2(HERE/"m3depth_negative_control.py",sim/"m3depth_negative_control.py")
    runner.test(test_module="m3depth_negative_control",hdl_toplevel="mkTestM3",build_dir=sim,test_dir=sim,extra_env=env,
                results_xml="results-negative.json",log_file=out/"negative-control.log")
    import xml.etree.ElementTree as ET
    suites=list(ET.parse(sim/"results.xml").getroot().iter("testsuite"))
    negative=list(ET.parse(sim/"results-negative.json").getroot().iter("testsuite"))
    negative_log=(out/"negative-control.log").read_text()
    negative_ok=bool(negative) and any(int(s.attrib.get("failures","0"))==1 for s in negative) and "M3 first descriptor is malformed" in negative_log
    passed=(bool(suites) and all(int(s.attrib["failures"])==0 and int(s.attrib["errors"])==0 and int(s.attrib["skipped"])==0 for s in suites) and negative_ok)
    inputs=["m3_mrc_tx_scheduler/src/MrcTxScheduler.bsv","m3_mrc_tx_scheduler/tb/TestM3.bsv",
            "m3_mrc_tx_scheduler/cocotb/tests/m3/test_scheduler.py","experiments/implementation/E3/tools/derive_m3depth.py",
            "experiments/implementation/E3/tools/run_m3depth_scan.py",
            "experiments/implementation/E3/tools/m3depth_negative_control.py",
            "experiments/implementation/E3/tools/m3depth_functional_test.py",
            "experiments/implementation/E3/tools/check_qp_m3_scan.py",
            "experiments/implementation/E3/tools/functional_evidence.py"]
    inputs.extend(str(f.relative_to(ROOT)) for f in sorted(src.glob("*.bsv")))
    inputs.extend(str(f.relative_to(ROOT)) for f in sorted((ROOT/"m3_mrc_tx_scheduler/src").glob("*.bsv")) if str(f.relative_to(ROOT)) not in inputs)
    for directory in ['shared/bsv/common', 'shared/bsv/tx', 'shared/python/openrdma_flow_tb/tx/model', 'shared/python/openrdma_flow_tb/tx/bfm']:
        inputs.extend(str(f.relative_to(ROOT)) for f in sorted((ROOT/directory).glob("*"))
                      if f.suffix in (".bsv", ".py") and str(f.relative_to(ROOT)) not in inputs)
    manifest={"run_id":a.run_id,"channel_depth":a.depth,"seed":a.seed,"status":"PASS" if passed else "FAIL",
              "scope":"M3 physical per-channel packet depth differential/capacity; not retransmission window/journal/timing",
              "tests":sum(int(s.attrib["tests"]) for s in suites),"negative_malformed_control":negative_ok,
              "provenance":{rel:hashlib.sha256((ROOT/rel).read_bytes()).hexdigest() for rel in inputs},
              "variant":json.loads((HERE/"m3depth/provenance.json").read_text())["variants"][str(a.depth)]}
    from functional_evidence import seal
    seal(out, manifest)
    subprocess.run([os.sys.executable,str(HERE/"check_qp_m3_scan.py"),"--run-dir",str(out),"--kind","m3depth",
                    "--output",str(out/"independent-validation.json")],check=True)
    print(json.dumps(manifest,indent=2,sort_keys=True))


if __name__=="__main__": main()
