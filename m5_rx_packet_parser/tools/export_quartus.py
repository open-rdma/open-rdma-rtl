#!/usr/bin/env python3
"""复用既有依赖收集器，导出 M5 的可移动 Quartus bundle。"""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import shutil

TOP = "mkRxPacketParserTimingTop"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--helper", type=Path, required=True)
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument("--vdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location("quartus_export_helper", args.helper)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载依赖收集工具: {args.helper}")
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    sources = helper.collect_sources(
        helper.executable_path(args.bsc), args.collector.resolve(),
        args.vdir.resolve(), args.vdir.resolve(), TOP,
    )
    by_name = {source.name: source for source in sources}
    if len(by_name) != len(sources) or f"{TOP}.v" not in by_name:
        raise RuntimeError("RTL 依赖重复或缺少 M5 顶层")
    if any(name.startswith("mkTest") for name in by_name):
        raise RuntimeError("不得导出仿真 testbench")
    output = args.output.resolve()
    # 仅替换指定生成目录，不清理其他仿真/综合产物。
    if output.exists():
        shutil.rmtree(output)
    rtl = output / "rtl"
    rtl.mkdir(parents=True)
    names = sorted(by_name)
    for name in names:
        shutil.copy2(by_name[name], rtl / name)
    (output / "m5_timing.f").write_text(
        "".join(f"rtl/{name}\n" for name in names), encoding="ascii"
    )
    (output / "m5_timing.qip").write_text(
        "# 自动生成，所有路径相对于 QIP；宿主工程负责器件和约束。\n"
        + "".join(
            'set_global_assignment -name VERILOG_FILE '
            f'[file join $::quartus(qip_path) rtl {name}]\n' for name in names
        ), encoding="utf-8",
    )
    quartus = Path(__file__).resolve().parents[1] / "quartus"
    for name in ("m5_timing.sdc", "m5_ip_timing.sdc", "project.tcl", "report.tcl"):
        shutil.copy2(quartus / name, output / name)
    print(f"已导出 {len(names)} 个 RTL 文件到 {output}，顶层 {TOP}")


if __name__ == "__main__":
    main()
