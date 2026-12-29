#!/usr/bin/env python3
"""Export production RX with auditable primitive mappings and an OOC boundary."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil


def map_m4_control_fifos(top_text: str, fifo_text: str, include_wire: bool = False) -> tuple[str, str, list[str]]:
    """Specialize selected M4 FIFO instances; retain exact logic/parameters."""
    queues = ("inQ", "releaseQ", "wireQ") if include_wire else ("inQ", "releaseQ")
    expected = {f"buffer_lanes_{lane}_{queue}" for lane in range(4) for queue in queues}
    selected = []
    pattern = (r"\bSizedFIFO(?P<params>\s*#\([^;]*?\))(?P<space>\s+)"
               rf"(?P<name>buffer_lanes_[0-3]_(?:{'|'.join(queues)}))(?P<open>\s*\()")

    def specialize(match: re.Match) -> str:
        selected.append(match["name"])
        return "SizedFIFOLogic" + match["params"] + match["space"] + match["name"] + match["open"]

    mapped = re.sub(pattern, specialize, top_text, flags=re.S)
    if set(selected) != expected or len(selected) != len(expected):
        raise RuntimeError(f"Expected exactly {len(expected)} M4 FIFOs, found {selected}")
    variant, modules = re.subn(r"\bmodule\s+SizedFIFO\s*\(", "module SizedFIFOLogic(", fifo_text)
    variant, arrays = re.subn(
        r"(?m)^(\s*)(reg\s+\[p1width\s*-\s*1\s*:\s*0\]\s+arr\[)",
        r'\1(* ramstyle = "logic" *) \2', variant)
    if modules != 1 or arrays != 1:
        raise RuntimeError("Unrecognized SizedFIFO module/array declaration")
    if mapped.replace("SizedFIFOLogic", "SizedFIFO") != top_text:
        raise RuntimeError("FIFO specialization changed more than module selection")
    return mapped, variant, sorted(selected)


def export(bsc: str, tools: Path, bdir: Path, output: Path, fifo_logic: bool = False,
           logic_fifo_profile: str = "none") -> dict:
    if output.exists():
        raise RuntimeError(f"Refusing to replace existing bundle: {output}")
    if logic_fifo_profile not in {"none", "m4-control", "m4-ingress", "rx-control"} or (fifo_logic and logic_fifo_profile != "none"):
        raise RuntimeError("Choose either global FIFO logic or a selective mapping profile")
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
    extra_names, logic_fifo_instances = [], []
    if logic_fifo_profile != "none":
        mapped, variant, logic_fifo_instances = map_m4_control_fifos(text, (rtl / "SizedFIFO.v").read_text(),
                                                                     include_wire=logic_fifo_profile in {"m4-ingress", "rx-control"})
        (rtl / "mkRxTop.v").write_text(mapped)
        (rtl / "SizedFIFOLogic.v").write_text(variant)
        extra_names.append("SizedFIFOLogic.v")
    if logic_fifo_profile == "rx-control":
        lane_source = by_name["mkRxDmaLane.v"].read_text()
        lane_mapped, count = re.subn(
            r"\bSizedFIFO(?P<params>\s*#\([^;]*?\))(?P<space>\s+)completionQ(?P<open>\s*\()",
            r"SizedFIFOLogic\g<params>\g<space>completionQ\g<open>", lane_source, flags=re.S)
        if count == 1 and lane_mapped.replace("SizedFIFOLogic", "SizedFIFO") == lane_source:
            (rtl / "mkRxDmaLane.v").write_text(lane_mapped)
            logic_fifo_instances.extend(f"dma_lanes_{lane}|completionQ" for lane in range(4))
        elif count == 0 and len(re.findall(
                r"\bFIFO(?:1|2)\s*#\([^;]*?\)\s+completionQ\s*\(", lane_source, flags=re.S)) == 1:
            # Native register FIFOs have no RAM primitive to remap.
            pass
        else:
            raise RuntimeError("Expected one recognized M7 completion FIFO primitive")
    (rtl / "rx_core_benchmark.v").write_text(wrapper, encoding="ascii")
    names = sorted([*by_name, "rx_core_benchmark.v", *extra_names])
    (output / "rx.f").write_text("".join(f"rtl/{name}\n" for name in names))
    (output / "rx.qip").write_text("".join(
        f"set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {name}]\n"
        for name in names
    ))
    manifest = {
        "top": "rx_core_benchmark", "production_top": "mkRxTop",
        "scope": "Complete production M4-M8, registered OOC boundary, NOT board I/O sign-off",
        "internal_paths_excluded": False, "fifo_logic": fifo_logic, "rtl": names,
        "logic_fifo_profile": logic_fifo_profile, "logic_fifo_instances": logic_fifo_instances,
        "bsc_top_sha256": hashlib.sha256(by_name["mkRxTop.v"].read_bytes()).hexdigest(),
        "bsc_source_sha256": {name: hashlib.sha256(by_name[name].read_bytes()).hexdigest()
                              for name in ("mkRxTop.v", "mkRxDmaLane.v")},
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
    parser.add_argument("--logic-fifo-profile", choices=("none", "m4-control", "m4-ingress", "rx-control"), default="none")
    args = parser.parse_args()
    print(json.dumps(export(args.bsc, args.reference_tools.resolve(), args.bdir, args.output.resolve(),
                            args.fifo_logic, args.logic_fifo_profile), indent=2))


if __name__ == "__main__":
    main()
