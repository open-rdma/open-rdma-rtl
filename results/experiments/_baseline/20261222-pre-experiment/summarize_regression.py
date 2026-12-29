#!/usr/bin/env python3
"""Recompute short cocotb totals from a preserved test-all log and exitcode."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

PATTERN = re.compile(r"TESTS=(\d+) PASS=(\d+) FAIL=(\d+) SKIP=(\d+)")


def summarize(log_path: Path, exitcode_path: Path) -> dict:
    raw = log_path.read_bytes()
    rows = [tuple(map(int, match)) for match in PATTERN.findall(raw.decode(errors="replace"))]
    exitcode = int(exitcode_path.read_text().strip())
    totals = [sum(row[index] for row in rows) for index in range(4)]
    return {
        "log": str(log_path),
        "log_sha256": hashlib.sha256(raw).hexdigest(),
        "exitcode_path": str(exitcode_path),
        "process_exit_code": exitcode,
        "suite_summary_count": len(rows),
        "tests": totals[0],
        "pass": totals[1],
        "fail": totals[2],
        "skip": totals[3],
        "status": "PASS" if exitcode == 0 and rows and totals[2] == 0 else "FAIL",
        "boundary": "Short test-all only; skipped long-only tests are not long-suite evidence.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--exitcode", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = summarize(args.log, args.exitcode)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
