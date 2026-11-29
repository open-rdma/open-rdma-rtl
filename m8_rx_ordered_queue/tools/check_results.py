#!/usr/bin/env python3
"""明确检查 cocotb JUnit 结果，防止 runner 的零退出码掩盖用例失败。"""
import sys
import xml.etree.ElementTree as ET


def main():
    root = ET.parse(sys.argv[1]).getroot()
    cases = list(root.iter("testcase"))
    failures = [case for case in cases if case.find("failure") is not None
                or case.find("error") is not None]
    skipped = [case for case in cases if case.find("skipped") is not None]
    print(f"M8: {len(cases)} 个用例，{len(failures)} 个失败，{len(skipped)} 个跳过")
    for case in failures:
        print(f"失败: {case.get('classname')}.{case.get('name')}", file=sys.stderr)
    if not cases or failures or skipped:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
