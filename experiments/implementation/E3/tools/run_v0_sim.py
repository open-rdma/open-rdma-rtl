#!/usr/bin/env python3
"""Build and run the experiment-local E3 V0 frontend differential test.

BSC generates assertion-enabled Verilog in a fresh run directory. The test
compares every emitted TxDmaReadRequest against the frozen first-party WQE
model. This is frontend evidence only; it does not run downstream M0-M3.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from cocotb_tools.runner import get_runner

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_OUT = ROOT / "results/experiments/E3-v0"
BSC = Path("/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc")
VER = Path("/home/ziheng/.local/opt/rdma-sim/bin/verilator")
PRIMITIVES = ["FIFO1.v", "FIFO2.v", "SizedFIFO.v", "RevertReg.v", "RegFile.v", "BRAM1.v", "BRAM2.v"]


def run_command(cmd: list[str], log: Path, env: dict[str, str]) -> None:
    with log.open("w") as stream:
        completed = subprocess.run(cmd, cwd=ROOT, env=env, stdout=stream,
                                   stderr=subprocess.STDOUT, check=False)
    if completed.returncode:
        raise SystemExit(completed.returncode)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    if not args.run_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in args.run_id):
        parser.error("run-id must contain only letters, digits, '-' and '_'")
    out = args.output_root.resolve() / args.run_id
    if out.exists():
        parser.error(f"refusing existing evidence directory: {out}")
    build = out / "rtl"
    sim = out / "sim"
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
        str(ROOT / "experiments/submission"),
        str(ROOT / "experiments/implementation/E3/tests"),
    ])
    paths = [ROOT / "shared/bsv/common", ROOT / "experiments/implementation/variants/v2/src"]
    bsc_path = ":".join(map(str, paths)) + ":+"
    commands = []
    for module, source in (("mkE3V0", "E3V0.bsv"), ("mkE3V0Harness", "E3V0Harness.bsv")):
        cmd = [str(BSC), "-verilog", "-check-assert", "-g", module, "-u", "-v",
               "-vdir", str(build), "-bdir", str(build), "-p", bsc_path,
               str(ROOT / "experiments/implementation/E3/src" / source)]
        commands.append(cmd)
        run_command(cmd, out / f"bsc-{module}.log", env)
    prims = BSC.resolve().parent.parent / "lib/Verilog"
    runner = get_runner("verilator")
    runner.executable = str(VER)
    runner._build_command_orig = runner._build_command

    def patched_build_command():
        cmds = runner._build_command_orig()
        cmds[0][0] = str(VER)
        # Keep the generated Makefile's Python helper on the same isolated
        # Python 3.13 runtime as cocotb rather than conda's `python3` shim.
        for command in cmds:
            for index, token in enumerate(command):
                if Path(str(token)).name == "verilator_includer":
                    command[index:index] = [str(ROOT / "shared/tools/verilator_helpers/python3")]
                    break
        return cmds

    runner._build_command = patched_build_command
    sources = [*(prims / name for name in PRIMITIVES), *sorted(build.glob("*.v"))]
    build_args = ["--Wno-fatal", "--no-timing", "-O0", "--compiler", "gcc"]
    verilator_cmd = [str(VER), "--cc", "--no-timing", "-j", "2", "--Wno-fatal",
                     "--top-module", "mkE3V0Harness", "--Mdir", str(sim),
                     "-CFLAGS", "-O0", *map(str, sources)]
    run_command(verilator_cmd, out / "verilator-elaborate.log", env)
    saved_env = {key: os.environ.get(key) for key in ("PATH", "PYTHONHOME", "PYTHONPATH")}
    os.environ.update({"PATH": env["PATH"], "PYTHONHOME": "", "PYTHONPATH": env["PYTHONPATH"]})
    try:
        runner.build(sources=sources, hdl_toplevel="mkE3V0Harness", build_dir=sim,
                     always=True, build_args=build_args)
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    test_source = ROOT / "experiments/implementation/E3/tests/test_v0.py"
    shutil.copy2(test_source, sim / "test_v0.py")
    # cocotb 2 rebuilds PYTHONPATH from sys.path for the simulator process.
    for path in (sim, ROOT / "shared/python", ROOT / "experiments/submission"):
        sys.path.insert(0, str(path))
    runner.test(test_module="test_v0", hdl_toplevel="mkE3V0Harness", build_dir=sim,
                test_dir=sim, extra_env=env, results_xml="results.xml",
                log_file=out / "simulation.log")
    source_paths = [
        "experiments/implementation/E3/src/E3V0.bsv",
        "experiments/implementation/E3/src/E3V0Harness.bsv",
        "experiments/implementation/E3/tests/test_v0.py",
        "experiments/implementation/E3/tools/run_v0_sim.py",
        "experiments/implementation/E3/tools/check_v0_evidence.py",
        "experiments/submission/model_wqe.py",
    ]
    source_files = []
    for relative in source_paths:
        source = ROOT / relative
        snapshot = out / "source" / relative
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, snapshot)
        source_files.append({"path": relative, "snapshot": str(snapshot.relative_to(out)),
                             "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    semantic_path = sim / "v0-semantic.json"
    import xml.etree.ElementTree as ET
    results_path = sim / "results.xml"
    cocotb_pass = False
    if results_path.is_file():
        suites = list(ET.parse(results_path).getroot().iter("testsuite"))
        cocotb_pass = bool(suites) and all(
            int(suite.attrib.get("tests", "0")) == 1
            and int(suite.attrib.get("failures", "0")) == 0
            and int(suite.attrib.get("errors", "0")) == 0
            and int(suite.attrib.get("skipped", "0")) == 0
            for suite in suites
        )
    passed = semantic_path.is_file() and cocotb_pass
    manifest = {
        "schema_version": 1, "run_id": args.run_id,
        "status": "PASS" if passed else "FAIL",
        "classification": "V0_FRONTEND_DIFFERENTIAL_PASS_ONLY",
        "source_files": source_files,
        "commands": {"bsc": commands, "verilator": verilator_cmd},
        "scope": "Experiment-local 128-byte WQE fetch/decode/split to TxDmaReadRequest seam",
        "limitations": ["No downstream M0-M3 integration equivalence",
                        "Control/payload SHA-256 verification explicitly excluded",
                        "No QPF/Fitter/timing or board signoff"],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(out)


if __name__ == "__main__":
    main()
