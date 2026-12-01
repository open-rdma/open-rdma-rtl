#!/usr/bin/env python3
"""One immutable M8 400 MHz core iteration: regression, export, fit, all-corner STA.

Exit 0: verified core pass; 2: valid timing failure; 1: invalid/failed flow.
RTL fixes are made between iterations after inspecting actual critical paths.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET

MODULE = Path(__file__).resolve().parents[1]
ROOT = MODULE.parent


def sources() -> dict[str, str]:
    paths = [MODULE / "Makefile"]
    for directory in (MODULE / "src", MODULE / "tb", MODULE / "cocotb",
                      MODULE / "tools", MODULE / "quartus", ROOT / "shared"):
        paths.extend(p for p in directory.rglob("*") if p.is_file()
                     and p.suffix in {".bsv", ".py", ".tcl", ".sdc", ".mk"}
                     and "__pycache__" not in p.parts)
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(set(paths))}


def verify_xml(path: Path, expected: int) -> dict:
    root = ET.parse(path).getroot()
    cases = root.findall(".//testcase")
    if (len(cases) != expected or root.findall(".//failure")
            or root.findall(".//error") or root.findall(".//skipped")):
        raise RuntimeError(f"Functional regression failed: {path}")
    return {"tests": len(cases), "passed": len(cases)}


def inspect_reports(project: Path, device: str) -> dict:
    # This closed set of constraints excludes only external tester boundaries.
    for name in ("m8_400mhz.sdc", "m8_core_400mhz.sdc"):
        if (project / name).read_bytes() != (MODULE / "quartus" / name).read_bytes():
            raise RuntimeError(f"Project constraint mismatch: {name}")
    sdc = "\n".join((project / name).read_text() for name in
                    ("m8_400mhz.sdc", "m8_core_400mhz.sdc"))
    exceptions = re.findall(r"(?m)^\s*set_false_path[^\n]*", sdc)
    if sorted(s.strip() for s in exceptions) != sorted((
            "set_false_path -from $tester_inputs", "set_false_path -to [all_outputs]")):
        raise RuntimeError("Unexpected core timing exceptions")
    for command in ("set_multicycle_path", "set_max_delay", "set_min_delay",
                    "set_clock_groups", "set_disable_timing"):
        if re.search(rf"(?m)^\s*{command}\b", sdc):
            raise RuntimeError(f"Disallowed timing override: {command}")
    fit = (project / "output_files/m8.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit or device not in fit:
        raise RuntimeError("Fitter did not complete on the requested device")
    qsf = (project / "m8.qsf").read_text()
    if not re.search(r'(?m)^set_global_assignment -name TOP_LEVEL_ENTITY mkRxOrderedQueueSynth\s*$', qsf):
        raise RuntimeError("Unexpected Quartus top")
    reports = project / "reports"
    clocks = (reports / "clocks.rpt").read_text()
    if not re.search(r";\s*m8_clk\s*;\s*Base\s*;\s*2\.500\s*;", clocks):
        raise RuntimeError("Missing 2.500 ns clock in timing report")
    with (reports / "summary.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    corners = sorted({int(row["corner"]) for row in rows})
    if not corners:
        raise RuntimeError("No timing corners")
    problems = []
    for corner in corners:
        for group in ("all_internal", "core_internal"):
            for kind in ("setup", "hold", "recovery", "removal"):
                found = [r for r in rows if int(r["corner"]) == corner
                         and r["group"] == group and r["check"] == kind]
                if len(found) != 1 or (kind in {"setup", "hold"} and found[0]["slack_ns"] == "N/A"):
                    raise RuntimeError(f"Missing timing result: {corner}/{group}/{kind}")
                if found[0]["slack_ns"] != "N/A" and float(found[0]["slack_ns"]) < 0:
                    problems.append(f"Negative {corner}/{group}/{kind}: {found[0]['slack_ns']} ns")
    pulse, checks_by_corner, fmax = {}, {}, {}
    for corner in corners:
        text = (reports / f"corner_{corner}_min_pulse_width.rpt").read_text()
        match = re.search(r"Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)", text)
        if not match or int(match[1]) == 0:
            raise RuntimeError("Missing min-pulse-width result")
        pulse[corner] = float(match[3])
        if int(match[2]) or pulse[corner] < 0:
            problems.append(f"Pulse width failure in corner {corner}")
        text = (reports / f"corner_{corner}_check_timing.rpt").read_text()
        checks = {name: int(count) for name, count in
                  re.findall(r"^;\s*(\w+)\s*;\s*(\d+)\s*;", text, re.M)}
        if not {"no_clock", "no_input_delay", "no_output_delay", "unsupported_latches"} <= checks.keys():
            raise RuntimeError("Incomplete constraint checks")
        checks_by_corner[corner] = checks
        problems.extend(f"Constraint issue {corner}/{name}: {count}"
                        for name, count in checks.items() if count)
        text = (reports / f"corner_{corner}_unconstrained.rpt").read_text()
        ucp = re.findall(r"^;\s*(.*?)\s*;\s*(\d+)\s*;\s*(\d+)\s*;", text, re.M)
        if not ucp:
            raise RuntimeError("Missing unconstrained path summary")
        problems.extend(f"Unconstrained {corner}/{name}: setup={setup}, hold={hold}"
                        for name, setup, hold in ucp if int(setup) or int(hold))
        text = (reports / f"corner_{corner}_fmax.rpt").read_text()
        match = re.search(r";\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*m8_clk\s*;", text)
        if not match:
            raise RuntimeError(f"Missing clock Fmax in corner {corner}")
        fmax[corner] = {"fmax_mhz": float(match[1]), "restricted_fmax_mhz": float(match[2])}
        if min(fmax[corner].values()) < 400:
            problems.append(f"Fmax below 400 MHz in corner {corner}: {fmax[corner]}")
    return {"passed": not problems, "problems": problems, "paths": rows,
            "corners": len(corners), "fmax": fmax,
            "min_pulse_width_slack_ns": pulse, "constraint_checks": checks_by_corner,
            "fitter_summary": fit}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--run-root", type=Path, default=Path("build/timing-iterations"))
    args = parser.parse_args()
    if not args.family.strip() or not args.device.strip():
        parser.error("Explicit family and full device are required")
    run_root = args.run_root if args.run_root.is_absolute() else MODULE / args.run_root
    run_root.mkdir(parents=True, exist_ok=True)
    lock = (MODULE / "build/.timing-iteration.lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    run = run_root / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    run.mkdir()
    print(f"ITERATION_DIR={run}", flush=True)
    initial = sources()
    for relative in initial:
        destination = run / "source" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    (run / "source_hashes.json").write_text(json.dumps(initial, indent=2) + "\n")
    diff = subprocess.run(["git", "diff", "--binary", "--", MODULE.name, "shared"],
                          cwd=ROOT, text=True, capture_output=True, check=True)
    (run / "changes.patch").write_text(diff.stdout)
    env = dict(os.environ, PYTHON=sys.executable)
    verdict = {"scope": "M8 core plus command wrapper; NOT board I/O sign-off",
               "target_mhz": 400, "period_ns": 2.5, "family": args.family,
               "device": args.device, "seed": args.seed, "iteration": str(run),
               "external_tester_and_reset_release_excluded": True,
               "internal_paths_excluded": False, "board_io_passed": None, "tests": {}}

    def execute(name: str, command: list[str], allowed: tuple[int, ...] = (0,)) -> None:
        print(f"STEP={name}", flush=True)
        with (run / f"{name}.log").open("w") as log:
            completed = subprocess.run(command, cwd=MODULE, env=env, stdout=log,
                                       stderr=subprocess.STDOUT, check=False)
        if completed.returncode not in allowed:
            raise RuntimeError(f"{name} failed ({completed.returncode}); see {run / (name + '.log')}")

    try:
        execute("test-psn-compare", ["make", "test-psn-compare", f"PYTHON={sys.executable}"])
        if "PASS: 1049600 PSN comparison pairs checked" not in (run / "test-psn-compare.log").read_text():
            raise RuntimeError("PSN comparator equivalence regression did not finish")
        verdict["psn_comparison_pairs_checked"] = 1049600
        for simulator in ("verilator", "icarus"):
            for target, expected, xml in (
                ("test", 13, f"build/cocotb/{simulator}/results-default-short.xml"),
                ("test-synth", 2, f"build/cocotb-synth/{simulator}/results-synth-short.xml"),
                ("test-exported", 2, f"build/cocotb-exported/{simulator}/results-exported-short.xml"),
            ):
                name = f"{target}-{simulator}"
                execute(name, ["make", target, f"SIM={simulator}", f"PYTHON={sys.executable}"])
                verdict["tests"][name] = verify_xml(MODULE / xml, expected)
                shutil.copy2(MODULE / xml, run / f"{name}.xml")
        execute("export-check", ["make", "check-quartus-rtl", f"PYTHON={sys.executable}"])
        shutil.copytree(MODULE / "build/quartus-rtl", run / "rtl")
        project = run / "project"
        execute("quartus-compile", [os.getenv("QUARTUS_SH", "quartus_sh"), "-t",
                                  str(MODULE / "tools/quartus_project.tcl"), str(run / "rtl"),
                                  str(project), args.family, args.device, "virtual", "compile",
                                  "", "", str(args.seed)])
        execute("timing-report", [os.getenv("QUARTUS_STA", "quartus_sta"), "-t",
                                 str(MODULE / "tools/report_sta.tcl"), str(project), "virtual"], (0, 2))
        verdict.update(inspect_reports(project, args.device))
        if sources() != initial:
            raise RuntimeError("Source files changed during iteration; results are stale")
        verdict["state"] = "passed" if verdict["passed"] else "timing_failed"
    except Exception as error:
        verdict.update(passed=False, state="flow_failed", error=str(error))
    (run / "result.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(json.dumps({key: verdict.get(key) for key in
                      ("state", "iteration", "problems", "error")}), flush=True)
    return 0 if verdict["passed"] else (2 if verdict["state"] == "timing_failed" else 1)


if __name__ == "__main__":
    sys.exit(main())
