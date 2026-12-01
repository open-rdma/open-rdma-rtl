#!/usr/bin/env python3
"""Export the unmodified production RX and a registered OOC timing boundary."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil


def export(bsc: str, tools: Path, bdir: Path, output: Path, fifo_logic: bool = False) -> dict:
    if output.exists():
        raise RuntimeError(f"Refusing to replace existing bundle: {output}")
    helpers = runpy.run_path(str(tools / "export_quartus_rtl.py"))
    bsc_path = helpers["executable_path"](bsc)
    sources = helpers["collect_sources"](
        bsc_path, tools / "listVlogFiles.tcl",
        bdir.resolve(), bdir.resolve(), "mkRxTop",
    )
    by_name = {}
    for source in sources:
        if source.name in by_name and source != by_name[source.name]:
            raise RuntimeError(f"Duplicate RTL basename: {source.name}")
        if source.name.startswith("mkTest"):
            raise RuntimeError(f"Unexpected synthesis dependency: {source}")
        by_name[source.name] = source
    if not {"mkRxTop.v", "mkRxDmaLane.v", "BRAM2.v"} <= by_name.keys():
        raise RuntimeError("Production RX dependencies missing")
    text = by_name["mkRxTop.v"].read_text()
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s*)?(\w+)\s*;", text, re.M)
    if not ports or not {"CLK", "RST_N"} <= {p[3] for p in ports}:
        raise RuntimeError("Unrecognized production top interface")
    declarations, registers, assignments, connections = [], [], [], []
    for direction, msb, lsb, name in ports:
        width = f"[{msb}:{lsb}] " if msb else ""
        declarations.append(f"    {direction} {width}{name};")
        if name == "CLK":
            connections.append("        .CLK(CLK)")
            continue
        if direction == "input":
            registers.append(f"    (* preserve *) reg {width}boundary_{name};")
            assignments.append(f"        boundary_{name} <= {name};")
            connections.append(f"        .{name}(boundary_{name})")
        else:
            registers.append(f"    wire {width}dut_{name};")
            registers.append(f"    (* preserve *) reg {width}boundary_{name};")
            registers.append(f"    assign {name} = boundary_{name};")
            assignments.append(f"        boundary_{name} <= dut_{name};")
            connections.append(f"        .{name}(dut_{name})")
    wrapper = (
        "// OOC timing fixture only; boundary sampling is not an external bus protocol.\n"
        "module rx_core_benchmark(" + ", ".join(p[3] for p in ports) + ");\n"
        + "\n".join(declarations + registers)
        + "\n    always @(posedge CLK) begin\n" + "\n".join(assignments)
        + "\n    end\n    mkRxTop dut(\n" + ",\n".join(connections)
        + "\n    );\nendmodule\n"
    )
    rtl = output / "rtl"
    rtl.mkdir(parents=True)
    for name, source in sorted(by_name.items()):
        if name == "BRAM1.v":
            # Match M6's verified hardware primitive; generic BRAM1 expands to FFs.
            vendor = bsc_path.parent.parent / "lib/Verilog.Quartus/BRAM1.v"
            if not vendor.is_file():
                raise RuntimeError("Missing BSC Quartus BRAM1 implementation")
            (rtl / name).write_text(vendor.read_text().replace('("BYPASS")', '("NORMAL")'))
        else:
            shutil.copy2(source, rtl / name)
    if fifo_logic:
        fifo = rtl / "SizedFIFO.v"
        contents, count = re.subn(
            r"(?m)^(\s*)(reg\s+\[p1width\s*-\s*1\s*:\s*0\]\s+arr\[)",
            r'\1(* ramstyle = "logic" *) \2', fifo.read_text())
        if count != 1:
            raise RuntimeError("Unrecognized SizedFIFO array declaration")
        fifo.write_text(contents)
    (rtl / "rx_core_benchmark.v").write_text(wrapper, encoding="ascii")
    names = sorted([*by_name, "rx_core_benchmark.v"])
    (output / "rx.f").write_text("".join(f"rtl/{name}\n" for name in names))
    (output / "rx.qip").write_text("".join(
        f"set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {name}]\n"
        for name in names
    ))
    manifest = {
        "top": "rx_core_benchmark", "production_top": "mkRxTop",
        "scope": "Complete production M4-M8, registered OOC boundary, NOT board I/O sign-off",
        "internal_paths_excluded": False, "fifo_logic": fifo_logic, "rtl": names,
        "input_bits": sum(int(m) - int(l) + 1 if m else 1 for d, m, l, _ in ports if d == "input"),
        "output_bits": sum(int(m) - int(l) + 1 if m else 1 for d, m, l, _ in ports if d == "output"),
        "sha256": {name: hashlib.sha256((rtl / name).read_bytes()).hexdigest() for name in names},
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--reference-tools", type=Path, required=True)
    parser.add_argument("--bdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fifo-logic", action="store_true",
                        help="Match M4 timing flow: implement private SizedFIFO arrays in logic")
    args = parser.parse_args()
    print(json.dumps(export(args.bsc, args.reference_tools.resolve(), args.bdir, args.output.resolve(), args.fifo_logic), indent=2))


if __name__ == "__main__":
    main()
