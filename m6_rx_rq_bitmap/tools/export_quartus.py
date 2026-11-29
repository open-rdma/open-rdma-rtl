#!/usr/bin/env python3
"""导出 M6 窄口顶层及完整 BSC Verilog 依赖，生成可移动 Quartus bundle。"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess


TOP = "mkRxRqQuartusTop"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--vdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    bsc = shutil.which(args.bsc)
    if bsc is None:
        parser.error(f"找不到 BSC：{args.bsc}")
    bsc_path = Path(bsc).resolve()
    library = bsc_path.parent.parent / "lib"
    env = os.environ.copy()
    env["BLUESPECDIR"] = str(library)
    module = Path(__file__).resolve().parents[1]
    vdir = args.vdir.resolve()
    result = subprocess.run(
        [str(bsc_path.with_name("bluetcl")), str(module / "tools/collect_rtl.tcl"),
         str(vdir), str(vdir), TOP],
        env=env, text=True, capture_output=True, check=True,
    )
    sources = [Path(line) for line in result.stdout.splitlines() if line.strip()]
    if not sources or not all(source.is_file() for source in sources):
        raise RuntimeError(f"无效的依赖清单：{result.stdout}")
    names = [source.name for source in sources]
    if len(names) != len(set(names)) or f"{TOP}.v" not in names:
        raise RuntimeError("依赖文件重名或缺少顶层")
    output = args.output.resolve()
    # 只更新明确列出的生成物，不递归删除用户指定目录。
    (output / "rtl").mkdir(parents=True, exist_ok=True)
    for source in sources:
        shutil.copy2(source, output / "rtl" / source.name)
    for name in ("m6_400mhz.sdc", "run_quartus.tcl", "report_timing.tcl"):
        shutil.copy2(module / "quartus" / name, output / name)
    ordered = sorted(names)
    (output / "m6.f").write_text("".join(f"rtl/{name}\n" for name in ordered))
    qip = ["# 自动生成；请用 mkRxRqQuartusTop 作为独立综合顶层。"]
    qip.extend('set_global_assignment -name VERILOG_FILE '
               f'[file join $::quartus(qip_path) rtl {name}]' for name in ordered)
    (output / "m6.qip").write_text("\n".join(qip) + "\n", encoding="utf-8")
    print(f"已导出 {len(sources)} 个 Verilog 文件：{output}")


if __name__ == "__main__":
    main()
