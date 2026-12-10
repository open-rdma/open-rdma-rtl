#!/usr/bin/env python3
"""Export production M2 plus real FIFO boundaries and a sampled reset."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil


def export(bsc: str, tools: Path, bdir: Path, output: Path) -> dict:
    if output.exists():
        raise RuntimeError(f"Refusing to replace existing bundle: {output}")
    helpers = runpy.run_path(str(tools / "export_quartus_rtl.py"))
    executable = helpers["executable_path"](bsc)
    sources = helpers["collect_sources"](executable, tools / "listVlogFiles.tcl",
                                         bdir.resolve(), bdir.resolve(), "mkPacketAssemblyTop")
    by_name = {}
    for source in sources:
        if source.name in by_name and source != by_name[source.name]:
            raise RuntimeError(f"Duplicate RTL basename: {source.name}")
        if source.name.startswith("mkTest"):
            raise RuntimeError(f"Testbench in production synthesis: {source}")
        by_name[source.name] = source
    required = {"mkPacketAssemblyTop.v", "mkPacketAssemblyEngine.v", "mkPacketByteAligner.v"}
    if not required <= by_name.keys():
        raise RuntimeError(f"Missing production dependencies: {required - by_name.keys()}")
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s*)?(\w+)\s*;",
                       by_name["mkPacketAssemblyTop.v"].read_text(), re.M)
    if not {"CLK", "RST_N"} <= {p[3] for p in ports}:
        raise RuntimeError("Unrecognized BSC interface")
    declarations, connections = [], []
    for direction, msb, lsb, name in ports:
        width = f"[{msb}:{lsb}] " if msb else ""
        declarations.append(f"    {direction} {width}{name};")
        connections.append(f"        .{name}({'boundary_RST_N' if name == 'RST_N' else name})")
    wrapper = ("// All data/control boundaries are real BSV FIFOs.\n"
               "module m2_core_benchmark(" + ", ".join(p[3] for p in ports) + ");\n"
               + "\n".join(declarations)
               + "\n    (* preserve *) reg boundary_RST_N;\n"
               "    always @(posedge CLK) boundary_RST_N <= RST_N;\n"
               "    mkPacketAssemblyTop dut(\n" + ",\n".join(connections) + "\n    );\nendmodule\n")
    rtl = output / "rtl"
    rtl.mkdir(parents=True)
    for name, source in by_name.items():
        shutil.copy2(source, rtl / name)
    (rtl / "m2_core_benchmark.v").write_text(wrapper, encoding="ascii")
    names = sorted([*by_name, "m2_core_benchmark.v"])
    (output / "m2.f").write_text("".join(f"rtl/{name}\n" for name in names))
    (output / "m2.qip").write_text("".join(
        f"set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {name}]\n" for name in names))
    manifest = {"top": "m2_core_benchmark", "production_top": "mkPacketAssemblyTop",
                "rtl": names, "internal_paths_excluded": False,
                "scope": "Production M2 registered-boundary OOC, NOT board I/O signoff",
                "sha256": {name: hashlib.sha256((rtl / name).read_bytes()).hexdigest() for name in names}}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--reference-tools", type=Path, required=True)
    parser.add_argument("--bdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(export(args.bsc, args.reference_tools.resolve(), args.bdir, args.output.resolve()), indent=2))
