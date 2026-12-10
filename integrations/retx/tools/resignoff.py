#!/usr/bin/env python3
"""Re-run complete STA on a frozen fitted implementation at a new clock."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys

from timing_iteration import ROOT, inspect_reports, verify_xml

TOOLS = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--target-mhz", type=float, default=400)
    args = parser.parse_args()
    if not math.isfinite(args.target_mhz) or args.target_mhz <= 0:
        parser.error("target must be positive and finite")
    run = args.run.resolve()
    reference = json.loads((run / "result.json").read_text())
    if reference.get("state") not in {"passed", "timing_failed", "timing_passed_tests_skipped"}:
        raise RuntimeError("Reference implementation did not finish the timing flow")
    project = run / "project"
    output = run / f"signoff-{args.target_mhz:g}mhz"
    output.mkdir()
    verdict = {"scope": reference["scope"], "target_mhz": args.target_mhz,
               "implementation_target_mhz": reference["target_mhz"],
               "implementation_run": str(run), "device": reference["device"],
               "family": reference["family"], "seed": reference["seed"],
               "new_synthesis_or_fitting": False, "board_io_passed": None,
               "internal_paths_excluded": False, "tests": {}}

    def execute(name: str, command: list[str], allowed=(0,)) -> None:
        print(f"STEP={name}", flush=True)
        with (output / f"{name}.log").open("w") as log:
            result = subprocess.run(command, cwd=project, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode not in allowed:
            raise RuntimeError(f"{name} failed ({result.returncode}); see {output}")

    try:
        initial = json.loads((run / "source_hashes.json").read_text())
        mismatched = [name for name, digest in initial.items() if name.endswith(".bsv")
                      and hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest]
        if mismatched:
            raise RuntimeError(f"Current BSV differs from fitted source: {mismatched}")
        manifest = json.loads((run / "rtl/manifest.json").read_text())
        for name, digest in manifest["rtl_sha256"].items():
            if hashlib.sha256((run / "rtl/rtl" / name).read_bytes()).hexdigest() != digest:
                raise RuntimeError(f"Frozen RTL changed: {name}")
        xmls = sorted(run.glob("test-*.xml"))
        if not xmls or reference.get("tests_skipped"):
            raise RuntimeError("Complete functional regression evidence is required")
        for xml in xmls:
            verdict["tests"][xml.name] = verify_xml(xml)
        verdict["current_bsv_matches_fitted_source"] = True
        constraints = (project / "retx_core.sdc").read_text()
        constraints, count = re.subn(
            r"(?m)^create_clock -name retx_clk -period [\d.]+ \[get_ports CLK\]$",
            f"create_clock -name retx_clk -period {1000/args.target_mhz:.9f} [get_ports CLK]",
            constraints)
        if count != 1:
            raise RuntimeError("Expected exactly one real target clock constraint")
        (output / "retx_core.sdc").write_text(constraints)
        shutil.copy2(project / "retx_core.qsf", output / "implementation-original.qsf")
        original_reports = output / "implementation-original-reports"
        original_reports.mkdir()
        for path in [*sorted((project / "output_files").glob("retx_core.sta*")),
                     project / "output_files/retx_core.flow.rpt"]:
            if path.is_file():
                shutil.copy2(path, original_reports / path.name)
        (output / "output_files").mkdir()
        for name in ("retx_core.fit.summary", "retx_core.fit.rpt"):
            shutil.copy2(project / "output_files" / name, output / "output_files" / name)
        execute("select-clock", ["quartus_sh", "-t", str(TOOLS / "select_signoff_clock.tcl"),
                                 str(project / "retx_core"), str(output / "retx_core.sdc")])
        execute("native-sta", ["quartus_sta", "retx_core", "-c", "retx_core"])
        execute("timing-report", ["quartus_sta", "-t", str(TOOLS / "report_timing.tcl"),
                                  str(project / "retx_core"), str(args.target_mhz),
                                  str(output / "timing_reports")], allowed=(0, 2))
        verdict.update(inspect_reports(output, args.target_mhz))
        if not verdict["additional_reset_sequence_cycles"]:
            raise RuntimeError("Missing fitted reset sequence contract")
        verdict["passed"] = verdict["timing_passed"]
        verdict["state"] = "passed" if verdict["passed"] else "timing_failed"
    except Exception as error:
        verdict.update(passed=False, state="flow_failed", error=str(error))
    (output / "result.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(json.dumps({"state": verdict["state"], "result": str(output / "result.json"),
                      "error": verdict.get("error"), "problems": verdict.get("problems", [])}), flush=True)
    return 0 if verdict["passed"] else 1 if verdict["state"] == "flow_failed" else 2


if __name__ == "__main__":
    sys.exit(main())
