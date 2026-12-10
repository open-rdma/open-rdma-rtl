#!/usr/bin/env python3
"""Export production mkRetxTop and a registered-boundary timing harness."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

BSC = "/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc"
TOOLS = Path(__file__).resolve().parent


def ports(text: str) -> list[tuple[str, str, str]]:
    found = re.findall(r"^\s*(input|output)\s+(\[[0-9]+\s*:\s*[0-9]+\]\s*)?(\w+)\s*;", text, re.M)
    if not found or len({p[2] for p in found}) != len(found):
        raise RuntimeError("Cannot parse unique BSC top ports")
    if {name for direction, _, name in found if direction == "input" and name in {"CLK", "RST_N"}} != {"CLK", "RST_N"}:
        raise RuntimeError("Expected CLK and active-low RST_N")
    return found


def wrapper(items: list[tuple[str, str, str]]) -> str:
    lines = ["module retx_core_benchmark(" + ", ".join(p[2] for p in items) + ");"]
    for direction, width, name in items:
        lines.append(f"    {direction} {'reg ' if direction == 'output' else ''}{width}{name};")
    for direction, width, name in items:
        if name not in {"CLK", "RST_N"}:
            kind = 'reg' if direction == 'input' else 'wire'
            lines.append(f"    (* preserve *) {kind} {width}boundary_{name};")
    # Reset gets a launch register too: recovery/removal inside the core stay timed.
    lines += ["    (* preserve *) reg reset_n_q;", "    always @(posedge CLK) begin", "        reset_n_q <= RST_N;"]
    for direction, _, name in items:
        if name not in {"CLK", "RST_N"}:
            lines.append(f"        {('boundary_' + name) if direction == 'input' else name} <= {name if direction == 'input' else ('boundary_' + name)};")
    lines += ["    end", "    mkRetxTop core ("]
    connections = []
    for _, _, name in items:
        signal = "CLK" if name == "CLK" else "reset_n_q" if name == "RST_N" else "boundary_" + name
        connections.append(f"        .{name}({signal})")
    return "\n".join(lines) + "\n" + ",\n".join(connections) + "\n    );\nendmodule\n"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default=BSC)
    parser.add_argument("--bdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    bsc = Path(shutil.which(args.bsc) or args.bsc).resolve()
    library = bsc.parent.parent / "lib"
    env = dict(os.environ, BLUESPECDIR=str(library))
    result = subprocess.run([str(bsc.with_name("bluetcl")), str(TOOLS / "listVlogFiles.tcl"), "-q", "-all", "-bdir", str(args.bdir.resolve()), "-vdir", str(args.bdir.resolve()), "mkRetxTop", "mkRetxTop"], env=env, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"Dependency collector failed: {result.stderr}\n{result.stdout}")
    sources = {}
    for line in result.stdout.splitlines():
        path = Path(line.strip())
        if not path.is_file() or path.suffix != ".v" or path.name.startswith("mkTest"):
            raise RuntimeError(f"Invalid RTL dependency: {line}")
        if path.name in sources and sources[path.name] != path:
            raise RuntimeError(f"Duplicate dependency: {path.name}")
        sources[path.name] = path
    if "mkRetxTop.v" not in sources:
        raise RuntimeError("Missing production top")
    items = ports(sources["mkRetxTop.v"].read_text())
    output = args.output.resolve()
    if output.exists():
        raise RuntimeError(f"Refusing existing export directory: {output}")
    rtl = output / "rtl"
    rtl.mkdir(parents=True)
    for name, source in sorted(sources.items()):
        shutil.copy2(source, rtl / name)
    (rtl / "retx_core_benchmark.v").write_text(wrapper(items), encoding="ascii")
    names = sorted(p.name for p in rtl.iterdir())
    (output / "retx.f").write_text("".join(f"rtl/{name}\n" for name in names))
    (output / "retx.qip").write_text("# BSC defaults to active-low reset; do not define BSV_POSITIVE_RESET.\n" + "".join(f"set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {name}]\n" for name in names))
    manifest = {"bsv_top": "mkRetxTop", "top": "retx_core_benchmark", "reset_polarity": "active_low", "verilog_macros": [], "scope": "registered boundary core benchmark, not board I/O sign-off", "ports": items, "rtl_sha256": {name: digest(rtl / name) for name in names}, "source_sha256": {str(p.resolve()): digest(p) for p in sources.values()}}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Exported {len(names)} RTL files: {output}")


if __name__ == "__main__":
    main()
