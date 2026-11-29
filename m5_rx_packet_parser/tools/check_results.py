#!/usr/bin/env python3
"""将 cocotb XML 中的失败转换成 Make 失败，避免只看 simulator exit code。"""
import sys
import xml.etree.ElementTree as ET

root = ET.parse(sys.argv[1]).getroot()
cases = list(root.iter("testcase"))
failed = [case for case in cases if case.find("failure") is not None or case.find("error") is not None]
if not cases or failed:
    raise SystemExit(f"cocotb 验证失败: {len(failed)}/{len(cases)}，详情 {sys.argv[1]}")
print(f"cocotb XML 确认通过: {len(cases)} 项，{sys.argv[1]}")
