#!/usr/bin/env python3
"""Export V0 with the same registered OOC policy as E3 V1, without editing RTL.

V0 has a different semantic boundary (WQE address plus fetch request/response),
so its port list cannot equal V1's. Every non-clock port is registered, the
wrapper name/clock/device/SDC/fitter policy are identical, and internal paths
remain timed. No synthesis estimate is used as a fitted result.
"""
from __future__ import annotations
import argparse, hashlib, json, re, runpy, shutil, subprocess
from pathlib import Path


def export(bsc: Path, root: Path, bdir: Path, output: Path) -> dict:
    if output.exists():
        raise RuntimeError(f"Refusing existing output: {output}")
    bdir.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    paths = [root / "experiments/implementation/E3/src",
             root / "m0_doorbell_analysis/src", root / "m1_dma_engine/src",
             root / "m2_packet_assembly/src", root / "m3_mrc_tx_scheduler/src",
             root / "integrations/tx/src", root / "shared/bsv/common", root / "shared/bsv/tx"]
    cmd = [str(bsc), "-u", "-check-assert", "-warn-action-shadowing",
           "-warn-method-urgency", "-show-schedule", "-verilog", "-elab",
           "-p", ":".join(map(str, paths)) + ":+", "-bdir", str(bdir),
           "-vdir", str(bdir), "-info-dir", str(bdir), "-g", "mkE3V0Top",
           str(root / "experiments/implementation/E3/src/E3V0Top.bsv")]
    with (output.parent / "bsc.log").open("w") as log:
        result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=root)
    (output.parent / "bsc-command.json").write_text(json.dumps(cmd, indent=2) + "\n")
    if result.returncode:
        raise RuntimeError(f"BSC failed ({result.returncode}); see bsc.log")
    tools = root / "m1_dma_engine/tools"
    helpers = runpy.run_path(str(tools / "export_quartus_rtl.py"))
    sources = helpers["collect_sources"](bsc, tools / "listVlogFiles.tcl", bdir, bdir, "mkE3V0Top")
    by_name = {}
    for source in sources:
        if source.name in by_name and source != by_name[source.name]:
            raise RuntimeError(f"Duplicate RTL basename {source.name}")
        by_name[source.name] = source
    if "mkE3V0Top.v" not in by_name or any(n.startswith("mkTest") for n in by_name):
        raise RuntimeError("Invalid V0 dependency set")
    text = by_name["mkE3V0Top.v"].read_text()
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s+)?(\w+)\s*;", text, re.M)
    if not ports or not {"CLK", "RST_N"} <= {p[3] for p in ports}:
        raise RuntimeError("Unrecognized V0 interface")
    decl, regs, assigns, conns = [], [], [], []
    for direction, msb, lsb, name in ports:
        width = f"[{msb}:{lsb}] " if msb else ""
        decl.append(f"    {direction} {width}{name};")
        if name == "CLK":
            conns.append("        .CLK(CLK)")
        elif direction == "input":
            regs.append(f"    (* preserve *) reg {width}boundary_{name};")
            assigns.append(f"        boundary_{name} <= {name};")
            conns.append(f"        .{name}(boundary_{name})")
        else:
            regs += [f"    wire {width}dut_{name};", f"    (* preserve *) reg {width}boundary_{name};",
                     f"    assign {name} = boundary_{name};"]
            assigns.append(f"        boundary_{name} <= dut_{name};")
            conns.append(f"        .{name}(dut_{name})")
    wrapper = ("// Controlled E3 V0 OOC fixture: all non-clock I/O registered, no internal exceptions.\n"
               "module e3_tx_benchmark(" + ", ".join(p[3] for p in ports) + ");\n"
               + "\n".join(decl + regs) + "\n    always @(posedge CLK) begin\n" + "\n".join(assigns)
               + f"\n    end\n    mkE3V0Top dut(\n" + ",\n".join(conns) + "\n    );\nendmodule\n")
    rtl = output / "rtl"; rtl.mkdir(parents=True)
    for name, source in sorted(by_name.items()):
        shutil.copy2(source, rtl / name)
    (rtl / "e3_tx_benchmark.v").write_text(wrapper)
    names = sorted([*by_name, "e3_tx_benchmark.v"])
    (output / "tx.f").write_text("".join(f"rtl/{n}\n" for n in names))
    (output / "tx.qip").write_text("".join(
        f'set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl "{n}"]\n' for n in names))
    source_names = sorted(p for d in paths for p in d.glob("*.bsv"))
    manifest = {
        "top": "e3_tx_benchmark", "production_top": "mkE3V0Top", "variant": "V0",
        "scope": "Experiment-local full-WQE frontend plus unchanged M0MessageAdapter/M1/M2/M3; registered OOC, not full-NIC/board signoff",
        "controlled_with": "V1 device/SDC/clock/effort/virtual-pin/registered-boundary policy; port list necessarily differs for WQE fetch",
        "port_list_matches_v1": False,
        "boundary_difference": "V0 adds wqeAddressIn/wqeReadReqOut/wqeReadRespIn instead of compact doorbell ports",
        "internal_paths_excluded": False, "rtl": names,
        "bsc_source_sha256": {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in source_names},
        "sha256": {n: hashlib.sha256((rtl / n).read_bytes()).hexdigest() for n in names},
        "input_bits": sum(int(m)-int(l)+1 if m else 1 for d,m,l,_ in ports if d == "input"),
        "output_bits": sum(int(m)-int(l)+1 if m else 1 for d,m,l,_ in ports if d == "output"),
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--bsc", type=Path, required=True)
    p.add_argument("--bdir", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(export(a.bsc.resolve(), a.root.resolve(), a.bdir.resolve(), a.output.resolve()), indent=2))


if __name__ == "__main__":
    main()
