#!/usr/bin/env python3
"""Reproducible M2 regression, Quartus compilation, and 450 MHz signoff."""
from __future__ import annotations
import argparse
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import timing_iteration as timing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", default="Agilex 7")
    parser.add_argument("--device", default="AGIB027R29A1E2VC")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--fit-margin-ns", type=float, default=0)
    parser.add_argument("--run-root", type=Path, default=timing.MODULE / "build/timing-iterations")
    args = parser.parse_args()
    if args.seed < 1 or not 0 <= args.fit_margin_ns < 2.222:
        parser.error("Invalid seed or fitter margin")
    module, root = timing.MODULE, timing.ROOT
    args.run_root.mkdir(parents=True, exist_ok=True)
    lock = (module / "build/.timing-iteration.lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    run = args.run_root.resolve() / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    run.mkdir()
    print(f"ITERATION_DIR={run}", flush=True)
    initial = timing.sources()
    for relative in initial:
        dest = run / "source" / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / relative, dest)
    (run / "source_hashes.json").write_text(json.dumps(initial, indent=2) + "\n")
    diff = subprocess.run(["git", "diff", "--binary", "--", "m2_packet_assembly", "shared"],
                          cwd=root, text=True, capture_output=True, check=True)
    (run / "changes.patch").write_text(diff.stdout)
    bsc = os.environ.get("BSC", "bsc")
    env = dict(os.environ, PYTHON=sys.executable, BSC=bsc, M2_TIMING_RUN=str(run),
               PYTHONPATH=str(root / "shared/python") + ":" + str(root / "shared/generated/retx/python"))
    verdict = {"scope": "production M2 registered-boundary OOC, NOT board I/O signoff",
               "target_mhz": 450, "period_ns": 2.222, "requested_setup_margin_ns": 0.3,
               "fit_margin_ns": args.fit_margin_ns, "seed": args.seed,
               "family": args.family, "device": args.device, "iteration": str(run),
               "internal_paths_excluded": False, "board_io_passed": None, "tests": {}}

    def execute(name, command, allowed=(0,)):
        print(f"STEP={name}", flush=True)
        with (run / f"{name}.log").open("w") as stream:
            result = subprocess.run(command, cwd=module, env=env, stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode not in allowed:
            raise RuntimeError(f"{name} failed ({result.returncode}); see {run / (name + '.log')}")

    try:
        execute("preflight", ["make", "preflight", f"PYTHON={sys.executable}", f"BSC={bsc}"])
        for simulator in ("icarus", "verilator"):
            name = f"test-core-{simulator}"
            execute(name, ["make", "test", f"SIM={simulator}", f"PYTHON={sys.executable}", f"BSC={bsc}"])
            xml = module / f"build/cocotb/{simulator}/results-default-short.xml"
            verdict["tests"][name] = timing.verify_xml(xml, 9)
            shutil.copy2(xml, run / f"{name}.xml")
            name = f"test-core-long-{simulator}"
            execute(name, ["make", "test-long", f"SIM={simulator}", f"PYTHON={sys.executable}", f"BSC={bsc}"])
            xml = module / f"build/cocotb/{simulator}/results-default-long.xml"
            verdict["tests"][name] = timing.verify_xml(xml, 2)
            shutil.copy2(xml, run / f"{name}.xml")
        bdir = run / "bsc"
        bdir.mkdir()
        paths = [module / "src", root / "shared/bsv/common", root / "shared/bsv/tx"]
        execute("production-verilog", [bsc, "-u", "-verilog", "-elab", "-remove-dollar",
            "-p", ":".join(map(str, paths)) + ":+", "-bdir", str(bdir), "-vdir", str(bdir),
            "-info-dir", str(bdir), "-g", "mkPacketAssemblyTop", "src/PacketAssemblyTop.bsv"])
        execute("export-rtl", [sys.executable, "tools/export_quartus.py", "--bsc", bsc,
            "--reference-tools", str(timing.module_dirs()[1] / "tools"),
            "--bdir", str(bdir), "--output", str(run / "rtl")])
        for simulator in ("icarus", "verilator"):
            env["SIM"] = simulator
            name = f"test-exported-{simulator}"
            execute(name, [sys.executable, "-m", "openrdma_flow_tb.sim.runner", "--project-root", str(module),
                "--config", str(module / "tools/bundle_sim_config.py"), "--target", "m2_rtl", "--suite", "short"])
            xml = run / f"functional/{simulator}/results-m2_rtl-short.xml"
            verdict["tests"][name] = timing.verify_xml(xml, 3)
            shutil.copy2(xml, run / f"{name}.xml")
        project = run / "project"
        execute("quartus-compile", ["quartus_sh", "-t", "tools/quartus_project.tcl", str(run / "rtl"),
            str(project), args.family, args.device, "compile", "450", str(args.seed), str(args.fit_margin_ns)])
        execute("timing-report", ["quartus_sta", "-t", "tools/report_timing.tcl",
            str(project / "m2_core_450mhz"), "450"], allowed=(0, 2))
        verdict.update(timing.inspect_reports(project, 450, 0.3))
        if timing.sources() != initial:
            raise RuntimeError("Sources changed during iteration; result is stale")
        verdict["state"] = "passed" if verdict["passed"] else "timing_failed"
    except Exception as error:
        verdict.update(passed=False, state="flow_failed", error=str(error))
    (run / "result.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(json.dumps({k: verdict.get(k) for k in ("state", "iteration", "worst_setup_slack_ns", "problems", "error")}), flush=True)
    return 0 if verdict["passed"] else 2 if verdict["state"] == "timing_failed" else 1


if __name__ == "__main__":
    sys.exit(main())
