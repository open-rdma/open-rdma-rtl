#!/usr/bin/env python3
"""Export the complete production M0 hierarchy and a sampled-reset wrapper."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--reference-tools", type=Path, required=True)
    parser.add_argument("--bdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    helpers = runpy.run_path(str(args.reference_tools / "export_quartus_rtl.py"))
    top = "mkDoorbellBenchmark"
    sources = helpers["collect_sources"](
        helpers["executable_path"](args.bsc), args.reference_tools / "listVlogFiles.tcl",
        args.bdir.resolve(), args.bdir.resolve(), top)
    by_name = {}
    for source in sources:
        if source.name.startswith("mkTest"):
            raise RuntimeError(f"Testbench dependency: {source}")
        if source.name in by_name and by_name[source.name] != source:
            raise RuntimeError(f"Duplicate dependency: {source.name}")
        by_name[source.name] = source
    text = by_name[f"{top}.v"].read_text()
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s*)?(\w+)\s*;", text, re.M)
    names = {p[3] for p in ports}
    for prefix in ("slotCfgReqPipeIn", "qpCfgReqPipeIn", "mrCfgReqPipeIn", "pgtCfgReqPipeIn", "submissionPipeIn", "dmaReadReqPipeOut"):
        if not any(n.startswith(prefix + "_") for n in names):
            raise RuntimeError(f"Missing production interface: {prefix}")
    output = args.output.resolve()
    if output.exists():
        if not (output / "manifest.json").is_file():
            raise RuntimeError(f"Refusing non-generated directory: {output}")
        shutil.rmtree(output)
    rtl = output / "rtl"
    rtl.mkdir(parents=True)
    for name, source in sorted(by_name.items()):
        shutil.copy2(source, rtl / name)
    # Shallow FIFO arrays are registers, not asynchronous LUT RAM timing arcs.
    fifo = rtl / "SizedFIFO.v"
    if fifo.exists():
        content, count = re.subn(r"(?m)^(\s*)(reg\s+\[p1width\s*-\s*1\s*:\s*0\]\s+arr\[)",
                                r'\1(* ramstyle = "logic" *) \2', fifo.read_text())
        if count != 1:
            raise RuntimeError("Unexpected SizedFIFO implementation")
        fifo.write_text(content)
    declarations = [f"    {d} " + (f"[{m}:{l}] " if m else "") + f"{n};" for d, m, l, n in ports]
    connections = ",\n".join(f"        .{n}({'reset_n_q' if n == 'RST_N' else n})" for _, _, _, n in ports)
    wrapper = ("module m0_core_benchmark(" + ", ".join(p[3] for p in ports) + ");\n"
               + "\n".join(declarations) + '\n    (* preserve_syn_only *) reg reset_n_q;\n'
               + "    always @(posedge CLK) reset_n_q <= RST_N;\n"
               + f"    {top} dut(\n{connections}\n    );\nendmodule\n")
    (rtl / "m0_core_benchmark.v").write_text(wrapper)
    rtl_names = sorted(p.name for p in rtl.glob("*.v"))
    (output / "m0.qip").write_text("".join(
        f"set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {n}]\n" for n in rtl_names))
    (output / "m0.f").write_text("".join(f"rtl/{n}\n" for n in rtl_names))
    (output / "manifest.json").write_text(json.dumps({
        "top": "m0_core_benchmark", "bsv_top": top, "doorbell_bar_offset": 4096,
        "scope": "M0 raw doorbell, all configuration tables, physical DMA chunks; registered boundary, not board IO",
        "rtl_sha256": {n: hashlib.sha256((rtl / n).read_bytes()).hexdigest() for n in rtl_names},
    }, indent=2) + "\n")
    print(f"Exported {len(rtl_names)} files: {output}")


if __name__ == "__main__":
    main()
