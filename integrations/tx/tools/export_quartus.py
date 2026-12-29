#!/usr/bin/env python3
"""Export the complete production M0-M3 TX and its real FIFO boundary."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil


def reset_wrapper(text: str, core: str, top: str) -> str:
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s*)?(\w+)\s*;", text, re.M)
    if not ports or not {"CLK", "RST_N"} <= {p[3] for p in ports}:
        raise RuntimeError("Unrecognized production top interface")
    declarations, connections = [], []
    for direction, msb, lsb, name in ports:
        width = f"[{msb}:{lsb}] " if msb else ""
        declarations.append(f"    {direction} {width}{name};")
        connections.append(f"        .{name}({'boundary_RST_N' if name == 'RST_N' else name})")
    # All data/control ports use protocol-preserving FIFOs inside mkTxTop.
    # Sample reset only, so recovery/removal from this register remains timed.
    return ("// Real BSV FIFO boundaries; no sampled EN/RDY protocol.\n"
               f"module {top}(" + ", ".join(p[3] for p in ports) + ");\n"
               + "\n".join(declarations)
               + "\n    (* preserve *) reg boundary_RST_N;\n"
               "    always @(posedge CLK) boundary_RST_N <= RST_N;\n"
               f"    {core} dut(\n" + ",\n".join(connections) + "\n    );\nendmodule\n")


def export(bsc: str, tools: Path, bdir: Path, output: Path) -> dict:
    if output.exists():
        raise RuntimeError(f"Refusing to replace existing bundle: {output}")
    helpers = runpy.run_path(str(tools / "export_quartus_rtl.py"))
    executable = helpers["executable_path"](bsc)
    sources = helpers["collect_sources"](executable, tools / "listVlogFiles.tcl", bdir.resolve(), bdir.resolve(), "mkTxTop")
    by_name = {}
    for source in sources:
        if source.name in by_name and source != by_name[source.name]:
            raise RuntimeError(f"Duplicate RTL basename: {source.name}")
        if source.name.startswith("mkTest"):
            raise RuntimeError(f"Unexpected synthesis dependency: {source}")
        by_name[source.name] = source
    required = {"mkTxTop.v", "mkTxMvp.v", "mkDmaEngine.v", "mkPacketAssemblyEngine.v", "mkDmaPhaseAIntegration.v"}
    if not required <= by_name.keys():
        raise RuntimeError(f"Production TX dependencies missing: {required - by_name.keys()}")
    wrapper = reset_wrapper(by_name["mkTxTop.v"].read_text(), "mkTxTop", "tx_core_benchmark")
    rtl = output / "rtl"
    rtl.mkdir(parents=True)
    for name, source in sorted(by_name.items()):
        if name == "BRAM1.v":
            vendor = executable.parent.parent / "lib/Verilog.Quartus" / name
            if not vendor.is_file():
                raise RuntimeError(f"Missing Quartus primitive: {vendor}")
            (rtl / name).write_text(vendor.read_text().replace('("BYPASS")', '("NORMAL")'))
        else:
            # In particular, retain BSC's generic BRAM2 verbatim. The legacy
            # Quartus vendor model uses unsupported Agilex dual-clock/OLD_DATA
            # parameters; the real TX is single-clock, write-A/read-B.
            shutil.copy2(source, rtl / name)
    (rtl / "tx_core_benchmark.v").write_text(wrapper, encoding="ascii")
    names = sorted([*by_name, "tx_core_benchmark.v"])
    (output / "tx.f").write_text("".join(f"rtl/{name}\n" for name in names))
    (output / "tx.qip").write_text("".join(f"set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {name}]\n" for name in names))
    manifest = {"top": "tx_core_benchmark", "production_top": "mkTxTop", "rtl": names,
                "export_profile": "tx-generic-bram2-v1",
                "bram2_contract": {"implementation": "verbatim BSC generic BRAM2",
                                   "read_latency_cycles": 1, "pipelined": False,
                                   "reset": "no memory reset; production control validity resets",
                                   "same_port_write": "WRITE_FIRST; port A output is unused in TX",
                                   "mixed_port_collision": "not used; distinct live packet slots"},
                "scope": "Complete M0-M3 TX, registered FIFO boundary; NOT board I/O signoff",
                "internal_paths_excluded": False, "registered_protocol_boundary": "BSV depth-2 FIFOF on every PipeIn/PipeOut",
                "bsc_source_sha256": {name: hashlib.sha256(source.read_bytes()).hexdigest() for name, source in by_name.items()},
                "sha256": {name: hashlib.sha256((rtl / name).read_bytes()).hexdigest() for name in names}}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--reference-tools", type=Path, required=True)
    parser.add_argument("--bdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(export(args.bsc, args.reference_tools.resolve(), args.bdir, args.output.resolve()), indent=2))


if __name__ == "__main__":
    main()
