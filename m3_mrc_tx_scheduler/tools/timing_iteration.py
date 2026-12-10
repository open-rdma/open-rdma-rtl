#!/usr/bin/env python3
"""One reproducible M3 450 MHz iteration. Exit: 0 pass, 2 timing fail, 1 flow fail."""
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
PROJECT = "m3_core_450mhz"


def sources() -> dict[str, str]:
    paths = [MODULE / "Makefile", ROOT / "m1_dma_engine/tools/listVlogFiles.tcl"]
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
    sdc = (project / f"{PROJECT}.sdc").read_text()
    exceptions = [line.strip() for line in sdc.splitlines()
                  if line.strip().startswith("set_false_path")]
    if sorted(exceptions) != sorted(("set_false_path -from $virtual_inputs",
                                      "set_false_path -to [all_outputs]")):
        raise RuntimeError("Unexpected timing exceptions")
    for command in ("set_multicycle_path", "set_max_delay", "set_min_delay",
                    "set_clock_groups", "set_disable_timing"):
        if re.search(rf"(?m)^\s*{command}\b", sdc):
            raise RuntimeError(f"Disallowed internal override: {command}")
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
                    raise RuntimeError(f"Missing result: {corner}/{group}/{kind}")
                if found[0]["slack_ns"] != "N/A" and float(found[0]["slack_ns"]) < 0:
                    problems.append(f"Negative {corner}/{group}/{kind}: {found[0]['slack_ns']} ns")
    pulse, fmax = {}, {}
    for corner in corners:
        text = (reports / f"corner_{corner}_min_pulse_width.rpt").read_text()
        match = re.search(r"Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)", text)
        if not match:
            raise RuntimeError("Missing pulse-width result")
        pulse[corner] = float(match[3])
        if int(match[2]) or pulse[corner] < 0:
            problems.append(f"Pulse width failure in corner {corner}")
        text = (reports / f"corner_{corner}_fmax.rpt").read_text()
        match = re.search(r";\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*m3_clk\s*;", text)
        if not match:
            raise RuntimeError(f"Missing m3_clk Fmax: corner {corner}")
        fmax[corner] = {"fmax_mhz": float(match[1]), "restricted_fmax_mhz": float(match[2])}
        if min(float(match[1]), float(match[2])) < 450:
            problems.append(f"Fmax below 450 MHz: corner {corner}")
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
    fit_summary = (project / f"output_files/{PROJECT}.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit_summary:
        raise RuntimeError("Fitter did not complete")
    fit = (project / f"output_files/{PROJECT}.fit.rpt").read_text().splitlines()
    start = next(i for i, line in enumerate(fit) if line.startswith(";") and "Fitter RAM Summary" in line)
    header = next(i for i in range(start + 1, start + 8) if "M20K blocks" in fit[i])
    columns = [v.strip() for v in fit[header].split(";")[1:-1]]
    banks = []
    for number in range(header + 2, len(fit)):
        if not fit[number].startswith(";"):
            break
        values = [v.strip() for v in fit[number].split(";")[1:-1]]
        if len(values) != len(columns):
            continue
        row = dict(zip(columns, values))
        if re.search(r"scheduler_encoder[0-3]_payloadMem", row["Name"]):
            if row["Type"] != "M20K" or int(row["Port A Depth"]) != 64 or int(row["Port A Width"]) != 1024:
                problems.append(f"Incorrect payload mapping: {row['Name']}")
            banks.append({**row, "report_line": number + 1})
    if len(banks) != 4:
        problems.append(f"Expected four payload RAM banks, found {len(banks)}")
    setup = min(float(r["slack_ns"]) for r in rows if r["check"] == "setup")
    return {"passed": not problems, "problems": problems, "paths": rows,
            "worst_setup_slack_ns": setup, "preferred_margin_met": setup >= 0.3,
            "fmax_by_corner": fmax, "min_pulse_width_slack_ns": pulse,
            "constraint_checks": checks, "payload_banks": banks, "fitter_summary": fit_summary}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", default="Agilex 7")
    parser.add_argument("--device", default="AGIB027R29A1E2VC")
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--sim", choices=("icarus", "verilator"), default="icarus")
    parser.add_argument("--run-root", type=Path, default=MODULE / "build/timing-iterations")
    args = parser.parse_args()
    if any(os.environ.get(k) for k in ("COCOTB_TEST_FILTER", "COCOTB_TESTCASE", "TESTCASE")):
        raise RuntimeError("Filtered functional regressions cannot certify this iteration")
    args.run_root.mkdir(parents=True, exist_ok=True)
    (MODULE / "build").mkdir(exist_ok=True)
    lock = (MODULE / "build/.timing-iteration.lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    run = args.run_root / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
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
    verdict = {"scope": "Standalone M3 registered-boundary core; NOT board I/O signoff",
               "target_mhz": 450, "period_ns": 2.222222, "family": args.family,
               "device": args.device, "seed": 1, "internal_paths_excluded": False,
               "board_io_passed": None, "iteration": str(run), "tests": {}}
    env = {**os.environ, "PYTHON": sys.executable}

    def execute(name: str, command: list[str], allowed=(0,)) -> None:
        print(f"STEP={name}", flush=True)
        with (run / f"{name}.log").open("w") as log:
            completed = subprocess.run(command, cwd=MODULE, env=env, stdout=log, stderr=subprocess.STDOUT)
        if completed.returncode not in allowed:
            raise RuntimeError(f"{name} failed ({completed.returncode}); see {run / (name + '.log')}")

    try:
        for target in ("default", "benchmark"):
            for suite, expected in (("short", 23), ("long", 1)):
                name = f"test-{target}-{suite}"
                execute(name, ["make", "test" if target == "default" else "test-benchmark",
                               f"SUITE={suite}", f"SIM={args.sim}", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
                base = "build/cocotb" if target == "default" else "build/benchmark-cocotb"
                xml = MODULE / base / args.sim / f"results-{target}-{suite}.xml"
                verdict["tests"][name] = verify_xml(xml, expected)
                shutil.copy2(xml, run / f"{name}.xml")
        execute("export", [sys.executable, str(MODULE / "tools/export_quartus.py"),
                           "--bsc", args.bsc, "--bdir", str(MODULE / "build/benchmark"),
                           "--output", str(run / "rtl")])
        env["M3_EXPORTED_RTL"] = str(run / "rtl/rtl")
        for suite, expected in (("short", 23), ("long", 1)):
            name = f"test-exported-{suite}"
            execute(name, ["make", "run", f"SUITE={suite}", f"SIM={args.sim}",
                           f"PYTHON={sys.executable}", f"BSC={args.bsc}", "SIM_TARGET=exported"])
            xml = MODULE / "build/exported-cocotb" / args.sim / f"results-exported-{suite}.xml"
            verdict["tests"][name] = verify_xml(xml, expected)
            shutil.copy2(xml, run / f"{name}.xml")
        project = run / "project"
        execute("quartus-compile", ["quartus_sh", "-t", str(MODULE / "tools/quartus_project.tcl"),
                                    str(run / "rtl"), str(project), args.family, args.device, "compile"])
        execute("timing-report", ["quartus_sta", "-t", str(MODULE / "tools/report_timing.tcl"),
                                 str(project / PROJECT)], allowed=(0, 2))
        verdict.update(inspect_reports(project))
        if sources() != initial:
            raise RuntimeError("Source changed during iteration; result is stale")
        verdict["state"] = "passed" if verdict["passed"] else "timing_failed"
    except Exception as error:
        verdict.update(passed=False, state="flow_failed", error=str(error))
    (run / "result.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(json.dumps({"state": verdict["state"], "result": str(run / "result.json"),
                      "problems": verdict.get("problems", []), "error": verdict.get("error")}), flush=True)
    return 0 if verdict["passed"] else (2 if verdict["state"] == "timing_failed" else 1)


if __name__ == "__main__":
    sys.exit(main())
