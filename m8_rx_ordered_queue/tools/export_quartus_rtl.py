#!/usr/bin/env python3
"""收集 M8 的 BSC Verilog 层次，生成可移动的 Quartus RTL 包。"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess


TOP = "mkRxOrderedQueueSynth"
MARKER = ".m8-generated-bundle"


def export(bsc_name: str, bdir: Path, output: Path) -> None:
    bsc = shutil.which(bsc_name)
    if not bsc:
        raise RuntimeError(f"找不到 BSC: {bsc_name}")
    bsc = Path(bsc).resolve()
    bluetcl = bsc.with_name("bluetcl")
    library = Path(os.environ.get("BLUESPECDIR", bsc.parent.parent / "lib"))
    collector = Path(__file__).with_name("listVlogFiles.tcl")
    result = subprocess.run(
        [str(bluetcl), str(collector), "-q", "-all", "-bdir", str(bdir),
         "-vdir", str(bdir), TOP, TOP],
        env={**os.environ, "BLUESPECDIR": str(library)},
        check=True, capture_output=True, text=True,
    )
    sources: dict[str, Path] = {}
    for line in result.stdout.splitlines():
        source = Path(line.strip()).resolve()
        if source.suffix != ".v" or not source.is_file():
            raise RuntimeError(f"依赖收集返回了无效文件: {line}")
        if source.name.startswith("mkTest"):
            raise RuntimeError(f"禁止将仿真 TB 导入 Quartus: {source}")
        if source.name in sources and sources[source.name] != source:
            raise RuntimeError(f"重复 Verilog 文件名: {source.name}")
        sources[source.name] = source
    if f"{TOP}.v" not in sources:
        raise RuntimeError("依赖中缺少综合顶层")
    declarations = re.findall(
        r"^\s*(?:input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s*)?(\w+)\s*;",
        sources[f"{TOP}.v"].read_text(), re.MULTILINE)
    ports = {name: abs(int(hi) - int(lo)) + 1 if hi else 1
             for hi, lo, name in declarations}
    expected = dict(CLK=1, RST_N=1, cmd_data=32, cmd_valid=1, cmd_ready=1,
                    rsp_data=32, rsp_valid=1, rsp_ready=1, faulted=1)
    if ports != expected:
        raise RuntimeError(f"综合顶层端口与 71-pin 契约不符: {ports}")
    print(f"综合顶层端口位数: {sum(ports.values())}")

    # 只允许替换本工具创建的模块 build 目录，不能递归删除用户目录。
    build = Path(__file__).resolve().parents[1] / "build"
    output = output.absolute()
    if output.is_symlink() or build.resolve() not in output.resolve().parents:
        raise RuntimeError("导出位置必须是 M8 build 下的非符号链接子目录")
    if output.exists():
        if not (output / MARKER).is_file():
            raise RuntimeError(f"拒绝覆盖非本工具生成的目录: {output}")
        shutil.rmtree(output)
    rtl = output / "rtl"
    rtl.mkdir(parents=True)
    (output / MARKER).write_text("M8 自动生成 RTL；请勿手工修改。\n")
    names = sorted(sources)
    for name, source in sources.items():
        shutil.copy2(source, rtl / name)
    (output / "rx_ordered_queue.f").write_text(
        "".join(f"rtl/{name}\n" for name in names), encoding="ascii")
    (output / "rx_ordered_queue.qip").write_text(
        "# M8 自动生成；路径相对此 QIP，不包含 device/pin/SDC。\n"
        + "".join('set_global_assignment -name VERILOG_FILE '
                  f'[file join $::quartus(qip_path) rtl {name}]\n' for name in names),
        encoding="utf-8")
    print(f"已导出 {len(names)} 个 RTL 文件: {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--bdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        export(args.bsc, args.bdir.resolve(), args.output)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None) or str(error)
        parser.exit(1, f"导出失败: {detail}\n")


if __name__ == "__main__":
    main()
