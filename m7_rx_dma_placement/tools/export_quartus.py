#!/usr/bin/env python3
"""用本地 Bluetcl 收集指定单一 top 的 Verilog 闭包，导出可移动 Quartus bundle。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def executable_path(command: str) -> Path:
    candidate = Path(command).expanduser()
    if candidate.is_absolute() or candidate.parent != Path("."):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
        raise RuntimeError(f"可执行文件不存在或不可执行：{candidate}")
    resolved = shutil.which(command)
    if resolved is None:
        raise RuntimeError(f"PATH 中找不到可执行文件：{command}")
    return Path(resolved).resolve()


def collect_sources(bsc: Path, bdir: Path, vdir: Path, top: str) -> dict[str, Path]:
    # 必须使用同一套 BSC 的 Bluetcl 和 primitive 库，不能依赖 M1 工具。
    bluetcl = bsc.with_name("bluetcl")
    library = bsc.parent.parent / "lib"
    if not bluetcl.is_file():
        raise RuntimeError(f"BSC 同目录缺少 bluetcl：{bluetcl}")
    if not (library / "Verilog").is_dir():
        library = Path(os.environ.get("BLUESPECDIR", "" )).expanduser().resolve()
    if not (library / "Verilog").is_dir():
        raise RuntimeError(f"无法定位 BSC primitive 库：{library}")
    for directory in (bdir, vdir):
        if not directory.is_dir():
            raise RuntimeError(f"BSC 产物目录不存在：{directory}")

    env = os.environ.copy()
    env["BLUESPECDIR"] = str(library)
    collector = Path(__file__).resolve().with_name("collect_rtl.tcl")
    result = subprocess.run(
        [str(bluetcl), str(collector), str(bdir), str(vdir), top],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    if result.returncode:
        raise RuntimeError(
            "Bluetcl 闭包收集失败：\n" + (result.stderr.strip() or result.stdout.strip())
        )

    sources: dict[str, Path] = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        source = Path(line).resolve()
        if source.suffix != ".v" or not source.is_file():
            raise RuntimeError(f"Bluetcl 返回了无效 Verilog 路径：{line}")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*\.v", source.name):
            raise RuntimeError(f"不支持的 RTL 文件名：{source.name}")
        previous = sources.get(source.name)
        if previous is not None and previous != source:
            raise RuntimeError(f"RTL 文件同名冲突：{previous} 与 {source}")
        sources[source.name] = source
    if f"{top}.v" not in sources:
        raise RuntimeError(f"闭包中缺少指定 top：{top}.v")
    if any(name.startswith("mkTest") for name in sources):
        raise RuntimeError("Quartus bundle 不允许包含 mkTest 测试模块")
    return sources


def publish_bundle(output: Path, sources: dict[str, Path], top: str) -> None:
    # 仅替换本工具生成的目录；拒绝把源码目录误当作 --output 删除。
    if output.is_symlink() or (output.exists() and not output.is_dir()):
        raise RuntimeError(f"输出必须是普通目录：{output}")
    for source in [Path(__file__).resolve(), *sources.values()]:
        if output == source or output in source.parents:
            raise RuntimeError(f"输出目录不能覆盖工具或 RTL 输入：{output}")
    if output.exists() and any(output.iterdir()):
        if not all((output / name).exists() for name in ("rtl", "m7.f", "m7.qip")):
            raise RuntimeError(f"拒绝覆盖非本工具生成的非空目录：{output}")
        if {path.name for path in output.iterdir()} != {"rtl", "m7.f", "m7.qip"}:
            raise RuntimeError(f"输出目录包含额外文件，请先另选输出路径：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{output.name}.", dir=output.parent) as tmp:
        staging = Path(tmp) / "bundle"
        rtl = staging / "rtl"
        rtl.mkdir(parents=True)
        names = sorted(sources)
        for name in names:
            shutil.copy2(sources[name], rtl / name)
        (staging / "m7.f").write_text(
            "".join(f"rtl/{name}\n" for name in names), encoding="ascii"
        )
        lines = [
            "# 由 M7 export_quartus.py 自动生成；所有 RTL 路径相对于本 QIP。",
            f"# 本 bundle 仅包含 {top} 的依赖闭包；器件、top 和 SDC 由宿主工程设置。",
        ]
        lines.extend(
            "set_global_assignment -name VERILOG_FILE "
            f"[file join $::quartus(qip_path) {{rtl}} {{{name}}}]"
            for name in names
        )
        (staging / "m7.qip").write_text("\n".join(lines) + "\n", encoding="utf-8")
        if output.exists():
            shutil.rmtree(output)
        staging.rename(output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bsc", default="bsc", help="BSC 可执行文件，默认从 PATH 查找")
    parser.add_argument("--bdir", required=True, type=Path, help=".ba/.bo 所在目录")
    parser.add_argument("--vdir", required=True, type=Path, help="BSC 生成 .v 的目录")
    parser.add_argument("--top", required=True, help="只导出这个已生成模块的闭包")
    parser.add_argument("--output", required=True, type=Path, help="输出 rtl/、m7.f、m7.qip")
    args = parser.parse_args()
    try:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", args.top):
            raise RuntimeError(f"非法 top 名称：{args.top}")
        # 不提前 resolve 输出的最后一段，保留对符号链接的拒绝检查。
        output = args.output.expanduser().absolute()
        sources = collect_sources(
            executable_path(args.bsc), args.bdir.expanduser().resolve(),
            args.vdir.expanduser().resolve(), args.top,
        )
        publish_bundle(output, sources, args.top)
    except (OSError, RuntimeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    print(f"已导出 {args.top}：{len(sources)} 个 Verilog 文件 -> {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
