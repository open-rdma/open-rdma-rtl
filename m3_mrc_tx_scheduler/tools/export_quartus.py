#!/usr/bin/env python3
"""Export the complete standalone M3, retaining generic BSC BRAM2 semantics."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

MODULE = Path(__file__).resolve().parents[1]
TOP = "mkMrcTxBenchmark"


def export(bsc: str, bdir: Path, output: Path) -> dict:
    if output.exists():
        raise RuntimeError(f"Refusing to overwrite RTL bundle: {output}")
    executable = shutil.which(bsc)
    if executable is None:
        raise RuntimeError(f"BSC not found: {bsc}")
    executable = Path(executable).resolve()
    collector = MODULE.parent / "m1_dma_engine/tools/listVlogFiles.tcl"
    result = subprocess.run(
        [str(executable.with_name("bluetcl")), str(collector), "-q", "-all",
         "-bdir", str(bdir.resolve()), "-vdir", str(bdir.resolve()), TOP, TOP],
        env={**os.environ, "BLUESPECDIR": str(executable.parent.parent / "lib")},
        capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(f"Bluetcl dependency collection failed: {result.stderr or result.stdout}")
    sources = {}
    for line in result.stdout.splitlines():
        source = Path(line.strip()).resolve()
        if source.suffix != ".v" or not source.is_file() or source.name.startswith("mkTest"):
            raise RuntimeError(f"Invalid synthesis dependency: {line}")
        if source.name in sources and sources[source.name] != source:
            raise RuntimeError(f"Duplicate RTL basename: {source.name}")
        sources[source.name] = source
    if not {f"{TOP}.v", "BRAM2.v"} <= sources.keys():
        raise RuntimeError("Missing M3 top or payload BRAM")
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s*)?(\w+)\s*;",
                       sources[f"{TOP}.v"].read_text(), re.M)
    names = {p[3] for p in ports}
    if not {"CLK", "RST_N"} <= names or len(ports) < 100:
        raise RuntimeError("Incomplete M3 external interface")
    declarations, connections = [], []
    for direction, msb, lsb, name in ports:
        width = f"[{msb}:{lsb}] " if msb else ""
        declarations.append(f"    {direction} {width}{name};")
        connections.append(f"        .{name}({'reset_n_q' if name == 'RST_N' else name})")
    wrapper = ("module m3_core_benchmark(" + ", ".join(p[3] for p in ports) + ");\n"
               + "\n".join(declarations) + "\n    (* preserve *) reg reset_n_q;\n"
               + "    always @(posedge CLK) reset_n_q <= RST_N;\n"
               + f"    {TOP} dut(\n" + ",\n".join(connections) + "\n    );\nendmodule\n")
    rtl = output / "rtl"
    rtl.mkdir(parents=True)
    for name, source in sources.items():
        if name == "SizedFIFO.v":
            text, count = re.subn(
                r"(?m)^(\s*)(reg\s+\[p1width\s*-\s*1\s*:\s*0\]\s+arr\[)",
                r'\1(* ramstyle = "logic" *) \2', source.read_text())
            if count != 1:
                raise RuntimeError("Unrecognized shallow FIFO array declaration")
            (rtl / name).write_text(text)
        else:
            shutil.copy2(source, rtl / name)
    (rtl / "m3_core_benchmark.v").write_text(wrapper, encoding="ascii")
    files = sorted([*sources, "m3_core_benchmark.v"])
    (output / "m3.f").write_text("".join(f"rtl/{name}\n" for name in files))
    (output / "m3.qip").write_text("".join(
        f"set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {name}]\n"
        for name in files))
    manifest = {"top": "m3_core_benchmark", "bsv_top": TOP, "rtl": files,
                "scope": "Standalone M3 registered-boundary core; NOT board I/O signoff",
                "internal_paths_excluded": False, "shallow_fifo_ramstyle": "logic",
                "payload_ram_contract": "4 x generic BRAM2, 64 x 1024, synchronous read latency 1",
                "sha256": {name: hashlib.sha256((rtl / name).read_bytes()).hexdigest()
                           for name in files}}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--bdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(export(args.bsc, args.bdir, args.output.resolve()), indent=2))


if __name__ == "__main__":
    main()
