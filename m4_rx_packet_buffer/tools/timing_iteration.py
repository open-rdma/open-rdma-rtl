#!/usr/bin/env python3
"""One reproducible M4 core timing iteration; RTL decisions remain with the agent.

Exit 0: core benchmark passes; 2: valid result but timing fails; 1: flow failure.
Virtual stimulus/observation pins are excluded, never internal register paths.
"""
from __future__ import annotations

import argparse
import collections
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


def inspect_reports(project: Path) -> dict:
    sdc = (project / "m4_core_400mhz.sdc").read_text()
    exceptions = [line.strip() for line in sdc.splitlines()
                  if line.strip().startswith("set_false_path")]
    if sorted(exceptions) != sorted(("set_false_path -from $virtual_inputs",
                                      "set_false_path -to [all_outputs]")):
        raise RuntimeError("Unexpected timing exceptions in core benchmark")
    for command in ("set_multicycle_path", "set_max_delay", "set_min_delay",
                    "set_clock_groups", "set_disable_timing"):
        if re.search(rf"(?m)^\s*{command}\b", sdc):
            raise RuntimeError(f"Disallowed internal timing override: {command}")
    reports = project / "timing_reports"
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
    pulse = {}
    for corner in corners:
        text = (reports / f"corner_{corner}_min_pulse_width.rpt").read_text()
        match = re.search(r"Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)", text)
        if not match:
            raise RuntimeError("Missing min-pulse-width result")
        pulse[corner] = float(match[3])
        if int(match[2]) or pulse[corner] < 0:
            problems.append(f"Pulse width failure in corner {corner}")
    text = (reports / "check_timing.rpt").read_text()
    checks = {name: int(count) for name, count in re.findall(r"^;\s*(\w+)\s*;\s*(\d+)\s*;", text, re.M)}
    if not {"no_clock", "no_input_delay", "no_output_delay", "unsupported_latches"} <= checks.keys():
        raise RuntimeError("Incomplete constraint checks")
    problems.extend(f"Constraint issue {name}: {count}" for name, count in checks.items() if count)
    text = (reports / "unconstrained_paths.rpt").read_text()
    ucp = re.findall(r"^;\s*(.*?)\s*;\s*(\d+)\s*;\s*(\d+)\s*;", text, re.M)
    if not ucp:
        raise RuntimeError("Missing unconstrained path summary")
    problems.extend(f"Unconstrained {name}: setup={setup}, hold={hold}"
                    for name, setup, hold in ucp if int(setup) or int(hold))
    fit_summary = (project / "output_files/m4_core_400mhz.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit_summary:
        raise RuntimeError("Fitter did not complete")
    fit = (project / "output_files/m4_core_400mhz.fit.rpt").read_text().splitlines()
    start = next(i for i, line in enumerate(fit) if line.startswith(";") and "Fitter RAM Summary" in line)
    header = next(i for i in range(start + 1, start + 8) if "M20K blocks" in fit[i])
    columns = [v.strip() for v in fit[header].split(";")[1:-1]]
    banks = []
    roles = collections.defaultdict(float)
    for number in range(header + 2, len(fit)):
        if not fit[number].startswith(";"):
            break
        values = [v.strip() for v in fit[number].split(";")[1:-1]]
        if len(values) != len(columns):
            continue
        row = dict(zip(columns, values))
        name = row["Name"]
        role = re.sub(r".*core_lanes_[0-3]_", "", name.split("|")[-1])
        roles[role] += float(row["M20K blocks"])
        match = re.search(r"core_lanes_([0-3])_(even|odd)Payload_memory", name)
        if match:
            if (row["Type"] != "M20K" or int(row["Port A Depth"]) != 1040
                    or int(row["Port A Width"]) != 256):
                problems.append(f"Incorrect payload RAM mapping: {name}")
            banks.append({"lane": int(match[1]), "bank": match[2],
                          "m20k": float(row["M20K blocks"]), "report_line": number + 1})
    if {(r["lane"], r["bank"]) for r in banks} != {(i, b) for i in range(4) for b in ("even", "odd")} or len(banks) != 8:
        problems.append("Expected eight complete payload RAM banks")
    return {"passed": not problems, "problems": problems, "paths": rows,
            "min_pulse_width_slack_ns": pulse, "constraint_checks": checks,
            "payload_banks": banks, "fitter_summary": fit_summary}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--run-root", type=Path, default=Path("build/timing-iterations"))
    args = parser.parse_args()
    run_root = args.run_root if args.run_root.is_absolute() else MODULE / args.run_root
    run_root.mkdir(parents=True, exist_ok=True)
    lock = (MODULE / "build/.timing-iteration.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError("An M4 timing iteration is already running")
    run = run_root / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    run.mkdir()
    print(f"ITERATION_DIR={run}", flush=True)
    initial = sources()
    snapshot = run / "source"
    for relative in initial:
        destination = snapshot / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    (run / "source_hashes.json").write_text(json.dumps(initial, indent=2) + "\n")
    diff = subprocess.run(["git", "diff", "--binary", "--", "m4_rx_packet_buffer", "shared"], cwd=ROOT, text=True, capture_output=True, check=True)
    (run / "changes.patch").write_text(diff.stdout)
    env = dict(os.environ, PYTHON=sys.executable)
    verdict = {"scope": "registered-boundary core benchmark, NOT board I/O sign-off",
               "target_mhz": 400, "period_ns": 2.5, "family": args.family,
               "device": args.device, "virtual_port_paths_excluded": True,
               "internal_paths_excluded": False, "board_io_passed": None,
               "iteration": str(run), "tests": {}}

    def execute(name: str, command: list[str], allowed: tuple[int, ...] = (0,)) -> int:
        print(f"STEP={name}", flush=True)
        with (run / f"{name}.log").open("w") as log:
            completed = subprocess.run(command, cwd=MODULE, env=env, stdout=log,
                                       stderr=subprocess.STDOUT, check=False)
        if completed.returncode not in allowed:
            raise RuntimeError(f"{name} failed ({completed.returncode}); see {run / (name + '.log')}")
        return completed.returncode

    try:
        execute("test-slot-allocator", ["make", "test-slot-allocator", f"PYTHON={sys.executable}"])
        if "PASS: 65536 occupied masks checked" not in (run / "test-slot-allocator.log").read_text():
            raise RuntimeError("Slot allocator exhaustive check did not finish")
        if "PASS: 524288 byte-budget comparisons checked" not in (run / "test-slot-allocator.log").read_text():
            raise RuntimeError("Byte-budget exhaustive check did not finish")
        verdict["allocator_masks_checked"] = 65536
        verdict["byte_budget_comparisons_checked"] = 524288
        for simulator in ("verilator", "icarus"):
            for target, expected in (("core", 10), ("quartus", 2), ("benchmark", 10)):
                name = f"test-{target}-{simulator}"
                execute(name, ["make", "test", f"TARGET={target}", f"SIM={simulator}", f"PYTHON={sys.executable}"])
                xml = MODULE / f"build/{target}/cocotb/{simulator}/results-{target}-short.xml"
                verdict["tests"][name] = verify_xml(xml, expected)
                shutil.copy2(xml, run / f"{name}.xml")
        execute("export-check", ["make", "check-benchmark-rtl", f"PYTHON={sys.executable}"])
        for simulator in ("verilator", "icarus"):
            execute(f"test-exported-{simulator}", ["make", "test-benchmark-rtl", f"SIM={simulator}", f"PYTHON={sys.executable}"])
            xml = MODULE / f"build/benchmark-rtl-test/{simulator}/results-benchmark_rtl-short.xml"
            verdict["tests"][f"exported-{simulator}"] = verify_xml(xml, 10)
            shutil.copy2(xml, run / f"test-exported-{simulator}.xml")
        shutil.copytree(MODULE / "build/benchmark-rtl", run / "rtl")
        project = run / "project"
        execute("quartus-compile", ["quartus_sh", "-t", str(MODULE / "tools/benchmark_project.tcl"),
                                    str(run / "rtl"), str(project), args.family, args.device, "compile"])
        execute("timing-report", ["quartus_sta", "-t", str(MODULE / "tools/benchmark_timing.tcl"),
                                  str(project / "m4_core_400mhz")], allowed=(0, 2))
        verdict.update(inspect_reports(project))
        if sources() != initial:
            raise RuntimeError("Source files changed during this iteration; results are stale")
        verdict["state"] = "passed" if verdict["passed"] else "timing_failed"
    except Exception as error:
        verdict.update(passed=False, state="flow_failed", error=str(error))
    (run / "result.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(json.dumps({"state": verdict["state"], "result": str(run / "result.json"),
                      "problems": verdict.get("problems", []), "error": verdict.get("error")}), flush=True)
    return 0 if verdict["passed"] else (2 if verdict["state"] == "timing_failed" else 1)


if __name__ == "__main__":
    sys.exit(main())
