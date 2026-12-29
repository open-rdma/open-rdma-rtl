#!/usr/bin/env python3
"""Export an already-generated E3 V2/V3 hierarchy with the identical V1 OOC wrapper."""
from __future__ import annotations
import argparse, hashlib, json, runpy, shutil
from pathlib import Path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--bsc", type=Path, required=True)
    p.add_argument("--build", type=Path, required=True)
    p.add_argument("--variant", choices=("v2", "v3"), required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    if a.output.exists(): raise RuntimeError(f"Refusing existing output {a.output}")
    root = a.root.resolve(); build = a.build.resolve(); top = f"mkE3{a.variant.upper()}Top"
    helpers = runpy.run_path(str(root / "m1_dma_engine/tools/export_quartus_rtl.py"))
    sources = helpers["collect_sources"](a.bsc.resolve(), root / "m1_dma_engine/tools/listVlogFiles.tcl", build, build, top)
    by_name = {}
    for source in sources:
        if source.name in by_name and source != by_name[source.name]: raise RuntimeError(f"Duplicate {source.name}")
        by_name[source.name] = source
    if f"{top}.v" not in by_name or any(n.startswith("mkTest") for n in by_name): raise RuntimeError("Invalid variant dependency set")
    import re
    text = by_name[f"{top}.v"].read_text()
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s+)?(\w+)\s*;", text, re.M)
    if not ports or not {"CLK", "RST_N"} <= {p[3] for p in ports}: raise RuntimeError("Unrecognized variant interface")
    # Require exact same top-level port names/widths/directions as frozen V1.
    v1 = Path(__file__).resolve().parents[1] / "work/pilot/bundle/rtl/mkTxTop.v"
    v1_ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s+)?(\w+)\s*;", v1.read_text(), re.M)
    if ports != v1_ports: raise RuntimeError("Variant top-level interface differs from controlled V1 wrapper")
    decl, regs, assigns, conns = [], [], [], []
    for direction, msb, lsb, name in ports:
        width = f"[{msb}:{lsb}] " if msb else ""
        decl.append(f"    {direction} {width}{name};")
        if name == "CLK": conns.append("        .CLK(CLK)")
        elif direction == "input":
            regs.append(f"    (* preserve *) reg {width}boundary_{name};")
            assigns.append(f"        boundary_{name} <= {name};")
            conns.append(f"        .{name}(boundary_{name})")
        else:
            regs += [f"    wire {width}dut_{name};", f"    (* preserve *) reg {width}boundary_{name};", f"    assign {name} = boundary_{name};"]
            assigns.append(f"        boundary_{name} <= dut_{name};")
            conns.append(f"        .{name}(dut_{name})")
    wrapper = (f"// Controlled E3 {a.variant.upper()} OOC fixture: identical registered boundary to V1.\n"
               "module e3_tx_benchmark(" + ", ".join(p[3] for p in ports) + ");\n"
               + "\n".join(decl + regs) + "\n    always @(posedge CLK) begin\n" + "\n".join(assigns)
               + f"\n    end\n    {top} dut(\n" + ",\n".join(conns) + "\n    );\nendmodule\n")
    rtl = a.output / "rtl"; rtl.mkdir(parents=True)
    for name, source in sorted(by_name.items()): shutil.copy2(source, rtl / name)
    (rtl / "e3_tx_benchmark.v").write_text(wrapper)
    names = sorted([*by_name, "e3_tx_benchmark.v"])
    (a.output / "tx.f").write_text("".join(f"rtl/{n}\n" for n in names))
    (a.output / "tx.qip").write_text("".join(f'set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl "{n}"]\n' for n in names))
    provenance = json.loads((root / "experiments/implementation/variants/provenance.json").read_text())
    manifest = {"top": "e3_tx_benchmark", "production_top": top, "variant": a.variant.upper(),
                "scope": "Experiment-local full M0-M3 variant, identical registered OOC boundary; not full-NIC/board signoff",
                "internal_paths_excluded": False, "rtl": names, "variant_provenance": provenance["variants"][a.variant],
                "sha256": {n: hashlib.sha256((rtl / n).read_bytes()).hexdigest() for n in names},
                "input_bits": sum(int(m)-int(l)+1 if m else 1 for d,m,l,_ in ports if d == "input"),
                "output_bits": sum(int(m)-int(l)+1 if m else 1 for d,m,l,_ in ports if d == "output")}
    (a.output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"variant": a.variant, "files": len(names), "interface_matches_v1": True}, indent=2))

if __name__ == "__main__": main()
