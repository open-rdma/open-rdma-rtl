#!/usr/bin/env python3
"""Run the experiment-local V0 WQE -> unchanged M0/M1/M2/M3 differential test."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[4]
BSC = Path("/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc")
VER = Path("/home/ziheng/.local/opt/rdma-sim/bin/verilator")
PRIMITIVES = ["FIFO1.v", "FIFO2.v", "SizedFIFO.v", "RevertReg.v", "RegFile.v", "BRAM1.v", "BRAM2.v"]


def run_command(cmd, log, env):
    with log.open("w") as stream:
        result = subprocess.run(cmd, cwd=ROOT, env=env, stdout=stream,
                                stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise SystemExit(result.returncode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-root", type=Path, default=ROOT / "results/experiments/E3-v0")
    args = parser.parse_args()
    assert all(c.isalnum() or c in "-_" for c in args.run_id)
    out = args.output_root.resolve() / args.run_id
    if out.exists():
        parser.error(f"refusing existing evidence directory: {out}")
    build, sim = out / "rtl", out / "sim"
    build.mkdir(parents=True)
    sim.mkdir()
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env["PATH"] = str(VER.parent) + os.pathsep + env["PATH"]
    env["VERILATOR_ROOT"] = str(VER.parent.parent / "share/verilator")
    env["E3_EVIDENCE_DIR"] = str(sim)
    env["PYTHONPATH"] = os.pathsep.join([
        str(sim), str(ROOT / "shared/python"),
        str(ROOT / "shared/generated/retx/python"),
        str(ROOT / "experiments/submission"),
        str(ROOT / "integrations/tx/cocotb"),
        str(ROOT / "experiments/implementation/E3/tests"),
    ])
    paths = [ROOT / "shared/bsv/common", ROOT / "shared/bsv/tx",
             ROOT / "experiments/implementation/variants/v2/src",
             ROOT / "experiments/implementation/E3/src",
             ROOT / "m1_dma_engine/src", ROOT / "m2_packet_assembly/src",
             ROOT / "m3_mrc_tx_scheduler/src", ROOT / "integrations/tx/src"]
    bsc_path = ":".join(map(str, paths)) + ":+"
    commands = []
    for module, source in (("mkE3V0", "E3V0.bsv"),
                           ("mkE3V0Top", "E3V0Top.bsv")):
        cmd = [str(BSC), "-verilog", "-check-assert", "-g", module, "-u", "-v",
               "-vdir", str(build), "-bdir", str(build), "-p", bsc_path,
               str(ROOT / "experiments/implementation/E3/src" / source)]
        commands.append(cmd)
        run_command(cmd, out / f"bsc-{module}.log", env)
    prims = BSC.resolve().parent.parent / "lib/Verilog"
    sources = [*(prims / name for name in PRIMITIVES), *sorted(build.glob("*.v"))]
    runner = get_runner("verilator")
    runner.executable = str(VER)
    runner._build_command_orig = runner._build_command

    def patched_build_command():
        cmds = runner._build_command_orig()
        cmds[0][0] = str(VER)
        for command in cmds:
            for index, token in enumerate(command):
                if Path(str(token)).name == "verilator_includer":
                    command[index:index] = [str(ROOT / "shared/tools/verilator_helpers/python3")]
                    break
        return cmds

    runner._build_command = patched_build_command
    verilator_cmd = [str(VER), "--cc", "--no-timing", "-j", "2", "--Wno-fatal",
                     "--top-module", "mkE3V0Top", "--Mdir", str(sim),
                     "-CFLAGS", "-O0", *map(str, sources)]
    run_command(verilator_cmd, out / "verilator-elaborate.log", env)
    saved_env = {key: os.environ.get(key) for key in ("PATH", "PYTHONHOME", "PYTHONPATH")}
    os.environ.update({"PATH": env["PATH"], "PYTHONHOME": "", "PYTHONPATH": env["PYTHONPATH"]})
    try:
        runner.build(sources=sources, hdl_toplevel="mkE3V0Top", build_dir=sim,
                     always=True, build_args=["--Wno-fatal", "--no-timing", "-O0", "--compiler", "gcc"])
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    test_source = ROOT / "experiments/implementation/E3/tests/test_v0_downstream.py"
    shutil.copy2(test_source, sim / test_source.name)
    shutil.copy2(ROOT / "experiments/implementation/E3/tests/test_v0.py", sim / "test_v0.py")
    for path in (sim, ROOT / "shared/python", ROOT / "experiments/submission",
                 ROOT / "integrations/tx/cocotb"):
        sys.path.insert(0, str(path))
    runner.test(test_module=test_source.stem, hdl_toplevel="mkE3V0Top", build_dir=sim,
                test_dir=sim, extra_env=env, results_xml="results.xml",
                log_file=out / "simulation.log")
    source_paths = [
        "experiments/implementation/E3/src/E3V0.bsv",
        "experiments/implementation/E3/src/E3V0Top.bsv",
        "experiments/implementation/E3/tests/test_v0_downstream.py",
        "experiments/implementation/E3/tests/test_v0.py",
        "experiments/implementation/E3/tools/run_v0_downstream_sim.py",
        "experiments/implementation/E3/tools/check_v0_downstream_evidence.py",
        "experiments/submission/model_wqe.py",
        "integrations/tx/src/M0MessageAdapter.bsv",
        "integrations/tx/src/DmaPhaseAIntegration.bsv",
        "integrations/tx/cocotb/m0_chain_bfm.py",
        "integrations/tx/cocotb/m0_chain_model.py",
        "shared/python/openrdma_flow_tb/tx/model/dma_phasea.py",
        "shared/python/openrdma_flow_tb/tx/model/m2.py",
        "shared/python/openrdma_flow_tb/tx/model/m3.py",
    ]
    source_files = []
    for relative in source_paths:
        source = ROOT / relative
        snapshot = out / "source" / relative
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, snapshot)
        source_files.append({"path": relative, "snapshot": str(snapshot.relative_to(out)),
                             "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    semantic_path = sim / "v0-downstream-semantic.json"
    results_path = sim / "results.xml"
    cocotb_pass = False
    if results_path.is_file():
        suites = list(ET.parse(results_path).getroot().iter("testsuite"))
        cocotb_pass = bool(suites) and all(
            int(s.attrib.get("tests", "0")) == 1
            and int(s.attrib.get("failures", "0")) == 0
            and int(s.attrib.get("errors", "0")) == 0
            and int(s.attrib.get("skipped", "0")) == 0 for s in suites)
    passed = semantic_path.is_file() and cocotb_pass
    manifest = {
        "schema_version": 1, "run_id": args.run_id,
        "status": "PASS" if passed else "FAIL",
        "classification": "V0_DOWNSTREAM_M0_M3_DIFFERENTIAL_PASS_ONLY",
        "scope": "Experiment-local WQE frontend to unchanged production M0MessageAdapter/M1/M2/M3",
        "source_files": source_files, "commands": {"bsc": commands, "verilator": verilator_cmd},
        "limitations": ["No cycle equivalence", "No compact QP-reservation equivalence",
                        "Control/payload SHA-256 verification excluded",
                        "No QPF/Fitter/timing or board signoff"],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(out)


if __name__ == "__main__":
    main()
