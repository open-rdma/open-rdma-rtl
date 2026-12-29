#!/usr/bin/env python3
"""Experiment-local BSC + Verilator/cocotb runner for E3 V2/V3.

Uses production shared Python helpers but writes only below the authorized E3
results directory. Existing production Makefiles/runners are not modified.
"""
from __future__ import annotations
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
VARIANTS = HERE.parent
ROOT = VARIANTS.parents[1]
RESULT_ROOT = ROOT / "results/experiments/E3-variants"
BSC = Path("/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc")
VERILATOR = Path("/home/ziheng/.local/opt/rdma-sim/bin/verilator")
PYTHON = Path("/home/ziheng/.venvs/rdma-cocotb2/bin/python3")
CXX = "/usr/bin/g++"


def run(cmd: list[str], log: Path, env: dict[str, str]) -> None:
    with log.open("w") as stream:
        subprocess.run(cmd, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", choices=["v2", "v3"], required=True)
    parser.add_argument("--suite", choices=["equivalence", "malformed", "reset"], default="equivalence")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    variant = args.variant.upper()
    build = RESULT_ROOT / f"build-{args.variant}"
    sim = RESULT_ROOT / f"sim-{args.variant}-{args.suite}-seed{args.seed}"
    sim.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({"BSC": str(BSC), "VERILATOR": str(VERILATOR), "PYTHONPATH": str(ROOT / "shared/python") + ":" + str(VARIANTS / "harness") + ":" + str(ROOT / "integrations/tx/cocotb"), "PATH": str(VERILATOR.parent) + ":" + env["PATH"]})
    src = HERE / args.variant / "src"
    paths = [src, ROOT / "m1_dma_engine/src", ROOT / "m2_packet_assembly/src", ROOT / "m3_mrc_tx_scheduler/src", ROOT / "integrations/tx/src", ROOT / "shared/bsv/common", ROOT / "shared/bsv/tx"]
    cmd = [str(BSC), "-u", "-check-assert", "-warn-action-shadowing", "-warn-method-urgency", "-show-schedule", "-verilog", "-elab", "-p", ":".join(map(str, paths)) + ":+", "-bdir", str(build), "-vdir", str(build), "-info-dir", str(build), "-g", f"mkE3{variant}Top", str(src / f"E3{variant}Top.bsv")]
    (sim / "bsc-command.json").write_text(json.dumps(cmd, indent=2) + "\n")
    run(cmd, sim / "bsc.log", env)
    primitives = BSC.resolve().parent.parent / "lib/Verilog"
    runner = get_runner("verilator")
    runner.build(sources=[*(primitives / n for n in ["FIFO1.v", "FIFO2.v", "SizedFIFO.v", "RevertReg.v", "RegFile.v", "BRAM1.v", "BRAM2.v"]), *sorted(build.glob("*.v"))], hdl_toplevel=f"mkE3{variant}Top", build_args=["--Wno-fatal", "--no-timing", "-O0", "--compiler", "gcc"], build_dir=sim, always=True, timescale=("1ns", "1ps"))
    if args.suite == "malformed":
        module = "e3_malformed"
        case = os.environ.get("E3_MALFORMED_CASE", "bad_address")
    else:
        module = "e3_test"
        case = args.suite
    extra = dict(env)
    extra.update({"E3_SUITE": args.suite, "E3_SEED": str(args.seed), "E3_MALFORMED_CASE": case})
    runner.test(test_module=module, hdl_toplevel=f"mkE3{variant}Top", build_dir=sim, test_dir=sim, extra_env=extra, results_xml=f"results-{args.variant}-{args.suite}.xml")
    print(sim)


if __name__ == "__main__":
    main()
