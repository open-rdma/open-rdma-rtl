#!/usr/bin/env python3
"""检查 cocotb XML，避免某些 runner 版本在 case 失败时仍返回零退出码。"""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

path = Path(sys.argv[1])
root = ET.parse(path).getroot()
cases = list(root.iter("testcase"))
failed = [case.get("name") for case in cases
          if case.find("failure") is not None or case.find("error") is not None]
if not cases or failed:
    raise SystemExit(f"测试失败或结果为空：{path}，失败项={failed}")
print(f"已校验 {len(cases)} 项 cocotb XML，无失败：{path}")
