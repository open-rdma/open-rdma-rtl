#!/usr/bin/env python3
"""Run production TX functional tests without modifying production build directories."""
from __future__ import annotations
import argparse, os, shutil, subprocess
from pathlib import Path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--python", default="/home/ziheng/.venvs/rdma-cocotb2/bin/python")
    p.add_argument("--bsc", default="/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc")
    a = p.parse_args()
    root = a.root.resolve(); out = a.output.resolve()
    if out.exists(): raise RuntimeError(f"Refusing existing output {out}")
    work = out / "sim"; work.mkdir(parents=True)
    # Copy only experiment inputs, never production build state.
    for name in ("cocotb", "src"):
        shutil.copytree(root / "integrations/tx" / name, work / name)
    vdir = work / "build/production/verilog"; vdir.mkdir(parents=True)
    paths = [root / "m0_doorbell_analysis/src", root / "m1_dma_engine/src", root / "m2_packet_assembly/src",
             root / "m3_mrc_tx_scheduler/src", root / "integrations/tx/src", root / "shared/bsv/common", root / "shared/bsv/tx"]
    cmd = [a.bsc, "-u", "-check-assert", "-warn-action-shadowing", "-warn-method-urgency", "-show-schedule",
           "-verilog", "-p", ":".join(map(str, paths)) + ":+", "-bdir", str(vdir), "-vdir", str(vdir),
           "-info-dir", str(vdir), "-g", "mkTxTop", str(root / "integrations/tx/src/TxTop.bsv")]
    env = os.environ.copy(); env["PATH"] = "/home/ziheng/.local/opt/rdma-sim/bin:" + env["PATH"]; env.update(SIM="verilator", BSC=a.bsc, TX_BRAM2_MONITOR="1")
    env["PYTHONPATH"] = f"{root}/shared/python:{root}/shared/generated/retx/python"
    with (out / "functional.log").open("w") as log:
        r1 = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
        r2 = None
        if r1.returncode == 0:
            run = [a.python, "-m", "openrdma_flow_tb.sim.runner", "--project-root", str(work),
                   "--config", str(work / "cocotb/sim_config.py"), "--target", "production", "--suite", "short"]
            r2 = subprocess.run(run, env=env, stdout=log, stderr=subprocess.STDOUT)
    (out / "commands.json").write_text(__import__("json").dumps({"compile": cmd, "run": run if r2 else None}, indent=2) + "\n")
    status = r1.returncode or (r2.returncode if r2 else -1)
    raise SystemExit(status)

if __name__ == "__main__": main()
