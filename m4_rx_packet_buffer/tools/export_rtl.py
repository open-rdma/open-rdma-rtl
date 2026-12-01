#!/usr/bin/env python3
"""复用既有 Bluetcl 收集器，导出 M4 的完整、可移动 RTL bundle。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import runpy
import shutil
import tempfile


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--reference-tools", type=Path, required=True)
    parser.add_argument("--bdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--top", choices=("mkRxPacketBufferQuartus", "mkRxPacketBufferBenchmark"),
                        default="mkRxPacketBufferQuartus")
    parser.add_argument("--fifo-logic", action="store_true",
                        help="Map shallow SizedFIFO arrays to logic in this private bundle only")
    args = parser.parse_args()
    tools = args.reference_tools.resolve()
    helpers = runpy.run_path(str(tools / "export_quartus_rtl.py"))
    top = args.top
    benchmark = top == "mkRxPacketBufferBenchmark"
    quartus_top = "m4_core_benchmark" if benchmark else top
    sources = helpers["collect_sources"](
        helpers["executable_path"](args.bsc), tools / "listVlogFiles.tcl",
        args.bdir.resolve(), args.bdir.resolve(), top,
    )
    by_name: dict[str, Path] = {}
    for source in sources:
        if source.name in by_name and by_name[source.name] != source:
            raise RuntimeError(f"RTL 文件重名: {source.name}")
        if source.name.startswith("mkTest") or source.name == "RegFile.v":
            raise RuntimeError(f"M4 综合 bundle 不应包含: {source.name}")
        by_name[source.name] = source
    for required in (f"{top}.v", "BRAM2.v"):
        if required not in by_name:
            raise RuntimeError(f"缺少 RTL 依赖: {required}")

    # BSC 顶层声明每个端口单独成行，用于避免误导入宽接口顶层。
    text = by_name[f"{top}.v"].read_text()
    ports = re.findall(r"^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s*)?(\w+)\s*;", text, re.M)
    pin_count = sum(abs(int(msb) - int(lsb)) + 1 if msb else 1 for _, msb, lsb, _ in ports)
    if not ports or (not benchmark and pin_count >= 100):
        raise RuntimeError(f"顶层端口检查失败: {pin_count}")
    if benchmark:
        for lane in range(4):
            if not any(name.startswith(f"lane{lane}In_") for _, _, _, name in ports):
                raise RuntimeError(f"Missing benchmark lane {lane}")
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not (output / "manifest.json").is_file():
        raise RuntimeError(f"拒绝覆盖没有 M4 manifest 的目录: {output}")
    with tempfile.TemporaryDirectory(prefix=".m4-rtl-", dir=output.parent) as temporary:
        staging = Path(temporary) / "bundle"
        rtl = staging / "rtl"
        rtl.mkdir(parents=True)
        for name, source in sorted(by_name.items()):
            shutil.copy2(source, rtl / name)
        if args.fifo_logic:
            fifo = rtl / "SizedFIFO.v"
            contents, count = re.subn(
                r"(?m)^(\s*)(reg\s+\[p1width\s*-\s*1\s*:\s*0\]\s+arr\[)",
                r'\1(* ramstyle = "logic" *) \2', fifo.read_text(),
            )
            if count != 1:
                raise RuntimeError("Unrecognized SizedFIFO array declaration")
            fifo.write_text(contents)
        names = sorted(by_name)
        if benchmark:
            declarations = []
            for direction, msb, lsb, name in ports:
                width = f"[{msb}:{lsb}] " if msb else ""
                declarations.append(f"    {direction} {width}{name};")
            connections = ",\n".join(
                f"        .{name}({'reset_n_q' if name == 'RST_N' else name})"
                for _, _, _, name in ports
            )
            wrapper = (
                f"module {quartus_top}(" + ", ".join(p[3] for p in ports) + ");\n"
                + "\n".join(declarations)
                + '\n    (* preserve *) reg reset_n_q;\n'
                + "    always @(posedge CLK) reset_n_q <= RST_N;\n"
                + f"    {top} dut(\n{connections}\n    );\nendmodule\n"
            )
            (rtl / f"{quartus_top}.v").write_text(wrapper, encoding="ascii")
            names.append(f"{quartus_top}.v")
        (staging / "m4.f").write_text("".join(f"rtl/{name}\n" for name in names), encoding="ascii")
        qip = "# M4 完整 RTL；相对于此 QIP 定位，不依赖 BSC 安装路径。\n"
        qip += "".join(
            f'set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {name}]\n'
            for name in names
        )
        (staging / "m4.qip").write_text(qip, encoding="utf-8")
        (staging / "manifest.json").write_text(json.dumps({
            "top": quartus_top, "bsv_top": top,
            "benchmark": benchmark, "fifo_logic": args.fifo_logic,
            "external_port_bits": pin_count, "rtl": names,
            "ram": "8 x 1040 x 256 bit, synchronous, latency=2",
        }, indent=2) + "\n", encoding="ascii")
        if output.exists():
            shutil.rmtree(output)
        shutil.move(str(staging), output)
    print(f"已导出 {len(by_name)} 个 RTL 文件，顶层 {top}，外部端口共 {pin_count} bit: {output}")


if __name__ == "__main__":
    main()
