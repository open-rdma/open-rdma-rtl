#!/usr/bin/env python3
"""Run bounded E3 DMA-outstanding differential tests after variant equivalence.

Uses the production DmaTB/model/scoreboard and testbenches unchanged. Only the
prime target and BFM slot mask are made variant-aware in an experiment-local
copy. Fixed production throughput thresholds are not equivalence criteria here.
"""
from __future__ import annotations
import argparse, hashlib, json, os, random, shutil, subprocess, sys
from pathlib import Path
from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
BSC = Path("/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc")
VER = Path("/home/ziheng/.local/opt/rdma-sim/bin/verilator")
PRIMITIVES = ["FIFO1.v", "FIFO2.v", "SizedFIFO.v", "RevertReg.v", "RegFile.v", "BRAM1.v", "BRAM2.v"]


def run(cmd, log, env):
    with log.open("w") as stream:
        subprocess.run(cmd, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outstanding", type=int, choices=(1,2,4,8), required=True)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--run-id", required=True)
    p.add_argument("--output-root", type=Path, default=ROOT / "results/experiments/E3-scans")
    a = p.parse_args()
    assert all(c.isalnum() or c in "-_" for c in a.run_id)
    out = a.output_root.resolve() / a.run_id
    if out.exists(): raise RuntimeError(f"Refusing existing evidence {out}")
    build, sim = out / "rtl", out / "sim"
    build.mkdir(parents=True); sim.mkdir()
    env = dict(os.environ)
    env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
    env["PATH"] = os.pathsep.join([str(ROOT/"shared/tools/verilator_helpers"), str(VER.parent), env["PATH"]])
    env["VERILATOR_ROOT"] = str(VER.parent.parent / "share/verilator")
    env["E3_DMA_OUTSTANDING"] = str(a.outstanding)
    env["E3_SCAN_SEED"] = str(a.seed)
    env["E3_EVIDENCE_DIR"] = str(sim)
    env["PYTHONPATH"] = os.pathsep.join([str(sim), str(ROOT/"shared/python"),
        str(ROOT/"m1_dma_engine/cocotb"), str(ROOT/"m1_dma_engine/cocotb/bfm")])
    src = HERE / "dma" / f"n{a.outstanding}" / "src"
    paths = [src, ROOT/"m1_dma_engine/src", ROOT/"shared/bsv/common", ROOT/"shared/bsv/tx"]
    cmd = [str(BSC), "-u", "-check-assert", "-verilog", "-elab",
           "-p", ":".join(map(str,paths))+":+", "-bdir", str(build), "-vdir", str(build),
           "-info-dir", str(build), "-g", "mkTestDmaEngine", str(ROOT/"m1_dma_engine/tb/TestDmaEngine.bsv")]
    run(cmd, out/"bsc.log", env)
    (out/"bsc-command.json").write_text(json.dumps(cmd,indent=2)+"\n")
    prims = BSC.resolve().parent.parent/"lib/Verilog"
    sources = [*(prims/n for n in PRIMITIVES), *sorted(build.glob("*.v"))]
    runner = get_runner("verilator")
    runner.executable = str(VER)
    runner._build_command_orig = runner._build_command
    def patched():
        cmds = runner._build_command_orig(); cmds[0][0] = str(VER)
        for command in cmds:
            for i,token in enumerate(command):
                if Path(str(token)).name == "verilator_includer":
                    command[i:i] = [str(ROOT/"shared/tools/verilator_helpers/python3")]; break
        return cmds
    runner._build_command = patched
    # Copy only the BFM and tests; never modify production harness files.
    (sim/"bfm").mkdir()
    shutil.copy2(ROOT/"m1_dma_engine/cocotb/bfm/dma.py", sim/"bfm/dma.py")
    (sim/"bfm/__init__.py").write_text("")
    for name in ("test_reorder.py","test_backpressure.py","test_protocol_assertions.py"):
        shutil.copy2(ROOT/"m1_dma_engine/cocotb/tests/dma"/name, sim/name)
    text = (sim/"bfm/dma.py").read_text()
    text = text.replace("from __future__ import annotations\n", "from __future__ import annotations\nimport os\n")
    # Keep the production tag layout (three low slot bits). Only the prime
    # count changes with N; semantic scoreboard and live-slot tracking stay.
    assert text.count("slot = tag & 0x7") == 2
    # Use variant-aware default priming, never imply more than N outstanding.
    text = text.replace("min(8, total_requests)", "min(int(os.environ['E3_DMA_OUTSTANDING']), total_requests)")
    (sim/"bfm/dma.py").write_text(text)
    text = (sim/"test_reorder.py").read_text()
    marker = "@cocotb.test(timeout_time=10_000_000, timeout_unit=\"ns\")\nasync def sustained_payload_rate_hides_bounded_request_latency"
    assert marker in text
    text = "import os\n" + text[:text.index(marker)]
    text = text.replace("random.Random(0xD0A0)", "random.Random(0xD0A0 + int(os.environ['E3_SCAN_SEED']))")
    (sim/"test_reorder.py").write_text(text)
    text = "import os\n" + (sim/"test_backpressure.py").read_text()
    for fixed in range(1, 7):
        text = text.replace(f"random.Random({fixed})", f"random.Random({fixed} + 1000 * int(os.environ['E3_SCAN_SEED']))")
    (sim/"test_backpressure.py").write_text(text)
    verilator_cmd = [str(VER),"--cc","--no-timing","-j","2","--Wno-fatal","--top-module","mkTestDmaEngine",
                     "--Mdir",str(sim),"-CFLAGS","-O0",*map(str,sources)]
    run(verilator_cmd,out/"verilator-elaborate.log",env)
    saved = {k:os.environ.get(k) for k in ("PATH","PYTHONHOME","PYTHONPATH")}
    os.environ.update({"PATH":env["PATH"],"PYTHONHOME":"","PYTHONPATH":env["PYTHONPATH"]})
    try:
        runner.build(sources=sources,hdl_toplevel="mkTestDmaEngine",build_dir=sim,always=True,
                     build_args=["--Wno-fatal","--no-timing","-O0","--compiler","gcc"])
    finally:
        for k,v in saved.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
    for path in reversed(env["PYTHONPATH"].split(os.pathsep)):
        sys.path.insert(0, path)
    for name in ("test_reorder","test_backpressure"):
        runner.test(test_module=name,hdl_toplevel="mkTestDmaEngine",build_dir=sim,test_dir=sim,
                    extra_env=env,results_xml=f"results-{name}.xml",log_file=out/f"{name}.log")
    shutil.copy2(HERE/"dma_capacity_test.py", sim/"dma_capacity_test.py")
    runner.test(test_module="dma_capacity_test",hdl_toplevel="mkTestDmaEngine",build_dir=sim,test_dir=sim,
                extra_env=env,results_xml="results-capacity.xml",log_file=out/"capacity.log")
    for case in ("unknown_tag", "zero_keep", "late_completion"):
        extra = dict(env); extra["DMA_NEGATIVE_CASE"] = case
        runner.test(test_module="test_protocol_assertions",hdl_toplevel="mkTestDmaEngine",build_dir=sim,test_dir=sim,
                    extra_env=extra,results_xml=f"results-negative-{case}.xml",log_file=out/f"negative-{case}.log")
    import xml.etree.ElementTree as ET
    positive_suites = [s for f in sim.glob("results-*.xml") if "negative-" not in f.name
                       for s in ET.parse(f).getroot().iter("testsuite")]
    negative_controls = {}
    for case in ("unknown_tag", "zero_keep", "late_completion"):
        suites = list(ET.parse(sim/f"results-negative-{case}.xml").getroot().iter("testsuite"))
        log = (out/f"negative-{case}.log").read_text()
        marker = "DMA_ASSERT_ZERO_KEEP" if case == "zero_keep" else "DMA_ASSERT_UNKNOWN_TAG"
        negative_controls[case] = bool(suites) and any(int(s.attrib.get("failures","0")) == 1 for s in suites) and marker in log.splitlines()
    passed = (bool(positive_suites) and all(int(s.attrib["failures"])==0 and int(s.attrib["errors"])==0 and int(s.attrib["skipped"])==0 for s in positive_suites)
              and all(negative_controls.values()))
    inputs = ["m1_dma_engine/src/DmaTypes.bsv","m1_dma_engine/src/DmaEngine.bsv",
              "m1_dma_engine/tb/TestDmaEngine.bsv","m1_dma_engine/cocotb/bfm/dma.py",
              "m1_dma_engine/cocotb/model/dma.py","m1_dma_engine/cocotb/tests/dma/test_reorder.py",
              "m1_dma_engine/cocotb/tests/dma/test_backpressure.py","experiments/implementation/E3/tools/derive_dma.py",
              "experiments/implementation/E3/tools/run_dma_scan.py",
              "experiments/implementation/E3/tools/dma_capacity_test.py",
              "experiments/implementation/E3/tools/check_dma_scan.py",
              "experiments/implementation/E3/tools/functional_evidence.py",
              "m1_dma_engine/cocotb/tests/dma/test_protocol_assertions.py"]
    inputs.extend(str(f.relative_to(ROOT)) for f in sorted(src.glob("*.bsv")))
    provenance = {rel:hashlib.sha256((ROOT/rel).read_bytes()).hexdigest() for rel in inputs}
    prov = json.loads((src.parents[1]/"provenance.json").read_text())
    (out/"source-variant-provenance.json").write_text(json.dumps(prov,indent=2,sort_keys=True)+"\n")
    manifest = {"run_id":a.run_id,"outstanding":a.outstanding,"seed":a.seed,"status":"PASS" if passed else "FAIL",
                "scope":"Real M1 RTL bounded differential; same workload/model across N; not timing or cycle equivalence",
                "tests":[int(s.attrib["tests"]) for s in positive_suites],"failures":sum(int(s.attrib["failures"]) for s in positive_suites),
                "errors":sum(int(s.attrib["errors"]) for s in positive_suites),"skipped":sum(int(s.attrib["skipped"]) for s in positive_suites),
                "negative_controls":negative_controls,
                "excluded":"Production fixed throughput assertions are N-inapplicable and excluded, not weakened for production",
                "provenance":provenance,"variant_source":json.loads((src.parents[1]/"provenance.json").read_text())["variants"][str(a.outstanding)]}
    from functional_evidence import seal
    seal(out, manifest)
    # Treat checker failure as runner failure even when cocotb produced PASS XML.
    subprocess.run([sys.executable,str(HERE/"check_dma_scan.py"),"--run-dir",str(out),
                    "--output",str(out/"independent-validation.json")],check=True)
    print(json.dumps({"run":str(out),"status":manifest["status"],"tests":manifest["tests"]},indent=2))


if __name__ == "__main__":
    main()
