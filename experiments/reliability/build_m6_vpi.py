#!/usr/bin/env python3
"""Build the experiment-local VPI M6 trace binary; never used by normal runs."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXP = Path(__file__).resolve().parent
BSC = "/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc"
VERILATOR = Path("/home/ziheng/.local/opt/rdma-sim")
PYTHON = "/home/ziheng/.venvs/rdma-cocotb2/bin/python3"
NORMAL = EXP / "build/cocotb/verilator"
TRACE = EXP / "build/m6-vpi"


def run(argv, **kwargs):
    print("+", " ".join(map(str, argv)), flush=True)
    subprocess.run(list(map(str, argv)), check=True, **kwargs)


def main():
    if not (NORMAL / "Vtop___024root.h").is_file():
        raise RuntimeError("normal generated model is required")
    TRACE.mkdir(parents=True, exist_ok=True)
    for source in NORMAL.glob("*"):
        if source.is_file() and source.suffix in {".h", ".cpp", ".mk", ".dat", ".v"}:
            shutil.copy2(source, TRACE / source.name)
    # Keep the live binary and build manifest while replacing generated model
    # products. Removing a running executable can fail with ETXTBSY.
    for source in TRACE.glob("*"):
        if source.is_file() and source.name not in {"mkTestE2e", "build-manifest.json"} and source.suffix in {".h", ".cpp", ".mk", ".dat", ".v", ".o"}:
            source.unlink()
    for source in NORMAL.glob("*"):
        if source.is_file() and source.suffix in {".h", ".cpp", ".mk", ".dat", ".v"}:
            shutil.copy2(source, TRACE / source.name)
    cocotb_share = Path(PYTHON).parent.parent / "lib/python3.10/site-packages/cocotb/share"
    flags = [
        "-std=c++17", "-fcoroutines", "-fPIC", "-Os", "-Wno-fatal",
        "-I", TRACE, "-I", VERILATOR / "share/verilator/include",
        "-I", VERILATOR / "share/verilator/include/vltstd",
    ]
    run(["/usr/bin/g++", *flags, "-c", EXP / "vpi/m6_trace.cpp", "-o", TRACE / "m6_trace.o"])
    run(["/usr/bin/g++", *flags, "-c", EXP / "vpi/main.cpp", "-o", TRACE / "main.o"])
    # Reuse the already compiled normal model objects. They are generated from
    # identical RTL/source; only the cocotb main and trace observer differ.
    objects = sorted(str(path) for path in NORMAL.glob("*.o")
                     if path.name not in {"verilator.o", "main.o", "verilated_vpi.o"})
    if not objects:
        raise RuntimeError("no normal model objects found")
    vpi = Path(PYTHON).parent.parent / "lib/python3.10/site-packages/cocotb/libs"
    run(["/usr/bin/g++", "-o", TRACE / "mkTestE2e", TRACE / "main.o",
         TRACE / "m6_trace.o", *objects,
         f"-Wl,-rpath,{vpi}", f"-L{vpi}", "-lcocotbvpi_verilator",
         "-pthread", "-latomic"])
    hashes = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in [EXP / "vpi/m6_trace.cpp", EXP / "vpi/main.cpp", TRACE / "mkTestE2e"]}
    (TRACE / "build-manifest.json").write_text(json.dumps({
        "scope": "experiment_local_read_only_m6_vpi_trace",
        "rtl_source": "same generated model objects as normal experiment build",
        "files_sha256": hashes,
        "normal_objects": len(objects),
        "limitations": ["No RTL changes; C++ observer reads the actual Vtop rootp registers directly.",
                        "This is opt-in per-cycle observation, not an acceptance run."],
        "binding": "Vtop* supplied by experiment-local main after construction; direct rootp member reads; no VPI scope/name cache",
    }, indent=2) + "\n")
    print(TRACE / "mkTestE2e")


if __name__ == "__main__":
    main()
