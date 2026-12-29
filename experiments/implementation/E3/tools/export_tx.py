#!/usr/bin/env python3
"""Compile the real M0-M3 TX with a registered OOC boundary and immutable RTL bundle."""
from __future__ import annotations
import argparse, hashlib, json, runpy, shutil
from pathlib import Path


def export(bsc: Path, root: Path, bdir: Path, output: Path, mode: str) -> dict:
    if output.exists():
        raise RuntimeError(f"Refusing existing output: {output}")
    tools = root / "m1_dma_engine/tools"
    helpers = runpy.run_path(str(tools / "export_quartus_rtl.py"))
    paths = [root / "m0_doorbell_analysis/src", root / "m1_dma_engine/src",
             root / "m2_packet_assembly/src", root / "m3_mrc_tx_scheduler/src",
             root / "integrations/tx/src", root / "shared/bsv/common", root / "shared/bsv/tx"]
    cmd = [str(bsc), "-u", "-check-assert", "-warn-action-shadowing", "-warn-method-urgency",
           "-show-schedule", "-verilog", "-elab", "-p", ":".join(map(str, paths)) + ":+",
           "-bdir", str(bdir), "-vdir", str(bdir), "-info-dir", str(bdir),
           "-g", "mkTxTop", str(root / "integrations/tx/src/TxTop.bsv")]
    (output.parent).mkdir(parents=True, exist_ok=True)
    bdir.mkdir(parents=True, exist_ok=True)
    import subprocess
    with (output.parent / "bsc.log").open("w") as log:
        result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    (output.parent / "bsc-command.json").write_text(json.dumps(cmd, indent=2) + "\n")
    if result.returncode:
        raise RuntimeError(f"BSC failed ({result.returncode}); see bsc.log")
    sources = helpers["collect_sources"](bsc, tools / "listVlogFiles.tcl", bdir, bdir, "mkTxTop")
    by_name = {}
    for source in sources:
        if source.name in by_name and source != by_name[source.name]:
            raise RuntimeError(f"Duplicate RTL basename {source.name}")
        by_name[source.name] = source
    if "mkTxTop.v" not in by_name or any(n.startswith("mkTest") for n in by_name):
        raise RuntimeError("Invalid production dependency set")
    ports, names = write_registered_bundle(by_name, 'mkTxTop', output)
    rtl = output / 'rtl'
    source_names = [p for d in paths for p in d.glob("*.bsv")]
    manifest = {"top": "e3_tx_benchmark", "production_top": "mkTxTop", "mode": mode,
                "scope": "Complete production M0-M3 TX only; registered OOC/virtual-pin boundary, not full-NIC or board signoff",
                "internal_paths_excluded": False, "rtl": names,
                "bsc_source_sha256": {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(source_names)},
                "sha256": {n: hashlib.sha256((rtl / n).read_bytes()).hexdigest() for n in names},
                "input_bits": sum(int(m)-int(l)+1 if m else 1 for d,m,l,_ in ports if d == "input"),
                "output_bits": sum(int(m)-int(l)+1 if m else 1 for d,m,l,_ in ports if d == "output")}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def write_registered_bundle(by_name, top, output):
    import re
    text = by_name[top+".v"].read_text()
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s+)?(\w+)\s*;", text, re.M)
    if not ports or not {"CLK", "RST_N"} <= {p[3] for p in ports}:
        raise RuntimeError(f"Unrecognized {top} interface")
    decl, regs, assigns, conns = [], [], [], []
    for direction, msb, lsb, name in ports:
        width = f"[{msb}:{lsb}] " if msb else ""
        decl.append(f"    {direction} {width}{name};")
        if name == "CLK":
            conns.append(f"        .CLK(CLK)")
        elif direction == "input":
            regs.append(f"    (* preserve *) reg {width}boundary_{name};")
            assigns.append(f"        boundary_{name} <= {name};")
            conns.append(f"        .{name}(boundary_{name})")
        else:
            regs += [f"    wire {width}dut_{name};", f"    (* preserve *) reg {width}boundary_{name};",
                     f"    assign {name} = boundary_{name};"]
            assigns.append(f"        boundary_{name} <= dut_{name};")
            conns.append(f"        .{name}(dut_{name})")
    wrapper = ("// Controlled E3 V1 OOC fixture: all non-clock I/O registered, no internal exceptions.\n"
               "module e3_tx_benchmark(" + ", ".join(p[3] for p in ports) + ");\n"
               + "\n".join(decl + regs) + "\n    always @(posedge CLK) begin\n" + "\n".join(assigns)
               + "\n    end\n    " + top + " dut(\n" + ",\n".join(conns) + "\n    );\nendmodule\n")
    rtl = output / "rtl"; rtl.mkdir(parents=True)
    for name, source in sorted(by_name.items()):
        shutil.copy2(source, rtl / name)
    (rtl / "e3_tx_benchmark.v").write_text(wrapper)
    names = sorted([*by_name, "e3_tx_benchmark.v"])
    (output / "tx.f").write_text("".join(f"rtl/{n}\n" for n in names))
    (output / "tx.qip").write_text("".join(f'set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl "{n}"]\n' for n in names))
    return ports, names


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--bsc", type=Path, required=True)
    p.add_argument("--bdir", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(export(a.bsc.resolve(), a.root.resolve(), a.bdir.resolve(), a.output.resolve(), "current-production-V1"), indent=2))

if __name__ == "__main__": main()
