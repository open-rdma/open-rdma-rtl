#!/usr/bin/env python3
"""One reproducible M7 iteration: regressions, full fit, all-corner 400 MHz STA.

Exit 0: passed; 2: valid timing failure; 1: flow/incomplete-evidence failure.
RTL fixes are made between iterations, not by weakening timing constraints.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import fcntl
import hashlib
import json
import math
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
    if (len(cases) != expected or any(root.findall(f".//{tag}")
                                    for tag in ("failure", "error", "skipped"))):
        raise RuntimeError(f"Functional regression failed: {path}")
    return {"tests": len(cases), "passed": len(cases)}


def number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise RuntimeError(f"Non-finite timing number: {text}")
    return value


def inspect_reports(project: Path, family: str, device: str,
                    scope: str = "diagnostic") -> dict:
    core = scope == "core"
    name = "m7_core_400mhz" if core else "m7_quartus"
    sdc_name = "m7_core_400mhz.sdc" if core else "m7_400mhz.sdc"
    sdc = (project / sdc_name).read_text()
    common = "create_clock -name CLK -period 2.500 [get_ports {CLK}]\nderive_clock_uncertainty"
    diagnostic_commands = common + """
set m7_data_inputs [remove_from_collection [all_inputs] [get_ports {CLK}]]
set_input_delay -clock [get_clocks {CLK}] -max 0.250 $m7_data_inputs
set_input_delay -clock [get_clocks {CLK}] -min 0.000 $m7_data_inputs
set_output_delay -clock [get_clocks {CLK}] -max 0.250 [all_outputs]
set_output_delay -clock [get_clocks {CLK}] -min 0.000 [all_outputs]
"""
    core_commands = """create_clock -name CLK -period 2.500 [get_ports CLK]
derive_clock_uncertainty
set virtual_inputs [remove_from_collection [all_inputs] [get_ports CLK]]
set_input_delay -clock CLK -max 0.000 $virtual_inputs
set_input_delay -clock CLK -min 0.000 $virtual_inputs
set_output_delay -clock CLK -max 0.000 [all_outputs]
set_output_delay -clock CLK -min 0.000 [all_outputs]
set_false_path -from $virtual_inputs
set_false_path -to [all_outputs]
"""

    def commands(text: str) -> list[str]:
        return [line.strip() for line in text.splitlines()
                if line.strip() and not line.lstrip().startswith("#")]

    if commands(sdc) != commands(core_commands if core else diagnostic_commands):
        raise RuntimeError("SDC differs from the approved 400 MHz constraint commands")
    qsf = (project / f"{name}.qsf").read_text()
    virtual = "-name VIRTUAL_PIN" in qsf
    if (f'-name FAMILY "{family}"' not in qsf
            or f"-name DEVICE {device}" not in qsf or virtual != core):
        raise RuntimeError("Unexpected device or virtual-pin assignments")
    if len(re.findall(r"(?m)^set_global_assignment -name SDC_FILE ", qsf)) != 1:
        raise RuntimeError("Expected exactly one approved SDC file")
    reports = project / "timing_reports"
    clocks = (reports / "clocks.rpt").read_text()
    if not re.search(r";\s*CLK\s*;\s*Base\s*;\s*2\.500\s*;", clocks):
        raise RuntimeError("Post-fit clock report does not confirm 2.500 ns CLK")
    with (reports / "summary.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    corners = sorted({int(row["corner"]) for row in rows})
    if not corners:
        raise RuntimeError("No timing corners")
    problems = []
    for corner in corners:
        for group in ("all_paths", "core_internal"):
            for kind in ("setup", "hold", "recovery", "removal"):
                found = [r for r in rows if int(r["corner"]) == corner
                         and r["group"] == group and r["check"] == kind]
                if len(found) != 1 or (kind in {"setup", "hold"}
                                      and found[0]["slack_ns"] == "N/A"):
                    raise RuntimeError(f"Missing timing result: {corner}/{group}/{kind}")
                if found[0]["slack_ns"] != "N/A" and number(found[0]["slack_ns"]) < 0:
                    problems.append(f"Negative {corner}/{group}/{kind}: {found[0]['slack_ns']} ns")
    pulse, fmax = {}, {}
    for corner in corners:
        text = (reports / f"corner_{corner}_min_pulse_width.rpt").read_text()
        match = re.search(r"Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)", text)
        if not match or int(match[1]) == 0:
            raise RuntimeError(f"Missing min-pulse-width result: corner {corner}")
        pulse[corner] = number(match[3])
        if int(match[2]) or pulse[corner] < 0:
            problems.append(f"Pulse width failure in corner {corner}")
        text = (reports / f"corner_{corner}_fmax.rpt").read_text()
        candidates = []
        for line in text.splitlines():
            cells = [cell.strip() for cell in line.split(";")[1:-1]]
            if "CLK" in cells:
                values = [number(m[1]) for cell in cells
                          if (m := re.fullmatch(r"([\d.]+)\s+MHz", cell))]
                if not values:
                    raise RuntimeError(f"Unrecognized Fmax row: {line}")
                candidates.append(min(values))
        if len(candidates) != 1:
            raise RuntimeError(f"Expected one CLK Fmax row: corner {corner}")
        fmax[corner] = candidates[0]
        if fmax[corner] < 400:
            problems.append(f"CLK Fmax below 400 MHz: corner {corner}: {fmax[corner]}")
    text = (reports / "check_timing.rpt").read_text()
    checks = {name: int(count) for name, count in
              re.findall(r"^;\s*(\w+)\s*;\s*(\d+)\s*;", text, re.M)}
    required = {"no_clock", "multiple_clock", "no_input_delay", "no_output_delay",
                "partial_input_delay", "partial_output_delay", "loops", "unsupported_latches"}
    if not required <= checks.keys():
        raise RuntimeError(f"Incomplete constraint checks: {required - checks.keys()}")
    problems.extend(f"Constraint issue {name}: {count}" for name, count in checks.items() if count)
    text = (reports / "unconstrained_paths.rpt").read_text()
    ucp = re.findall(r"^;\s*(.*?)\s*;\s*(\d+)\s*;\s*(\d+)\s*;", text, re.M)
    required_ucp = {"Illegal Clocks", "Unconstrained Clocks", "Unconstrained Input Ports",
                    "Paths from Unconstrained Input Ports (Pairs-Only)",
                    "Unconstrained Output Ports", "Paths to Unconstrained Output Ports (Pairs-Only)"}
    if len(ucp) != 6 or {row[0] for row in ucp} != required_ucp:
        raise RuntimeError("Incomplete unconstrained path summary")
    problems.extend(f"Unconstrained {name}: setup={setup}, hold={hold}"
                    for name, setup, hold in ucp if int(setup) or int(hold))
    fit = (project / f"output_files/{name}.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit:
        raise RuntimeError("Fitter did not complete")
    return {"passed": not problems, "problems": problems, "paths": rows,
            "fmax_mhz": fmax, "min_fmax_mhz": min(fmax.values()),
            "min_pulse_width_slack_ns": pulse, "constraint_checks": checks,
            "unconstrained_paths": [{"type": n, "setup": int(s), "hold": int(h)}
                                    for n, s, h in ucp], "fitter_summary": fit}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--reuse-fit", type=Path,
                        help="Reuse an iteration only after exact exported RTL/SDC equality checks")
    parser.add_argument("--scope", choices=("core", "diagnostic"), default="core")
    parser.add_argument("--bsc", default=os.environ.get("BSC", "bsc"))
    parser.add_argument("--run-root", type=Path, default=Path("build/timing-iterations"))
    args = parser.parse_args()
    run_root = args.run_root if args.run_root.is_absolute() else MODULE / args.run_root
    run_root.mkdir(parents=True, exist_ok=True)
    (MODULE / "build").mkdir(exist_ok=True)
    lock = (MODULE / "build/.timing-iteration.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError("An M7 timing iteration is already running")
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
    env = dict(os.environ, PYTHON=sys.executable, BSC=args.bsc)
    core = args.scope == "core"
    verdict = {"scope": "registered-reset native core benchmark; NOT board sign-off" if core else
               "post-fit diagnostic top including synchronous evaluation I/O; NOT board sign-off",
               "target_mhz": 400, "period_ns": 2.5, "family": args.family,
               "device": args.device, "internal_paths_excluded": False,
               "virtual_port_paths_excluded": core, "board_io_passed": None,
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
        for tool, flag in (("quartus_sh", "--version"), ("verilator", "--version"),
                           (args.bsc, "-v")):
            execute(f"version-{Path(tool).name}", [tool, flag])
        for simulator in ("verilator", "icarus"):
            for target, expected in (("default", 10), ("quartus", 2)):
                name = f"test-{target}-{simulator}"
                build = "build" if target == "default" else "build/diagnostic"
                xml = MODULE / f"{build}/cocotb/{simulator}/results-{target}-short.xml"
                if xml.exists():
                    xml.unlink()
                execute(name, ["make", "test", "SUITE=short", f"TARGET={target}", f"SIM={simulator}",
                               f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
                verdict["tests"][name] = verify_xml(xml, expected)
                shutil.copy2(xml, run / f"{name}.xml")
        execute("export-check", ["make", "benchmark-rtl" if core else "check-quartus-rtl",
                                  f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
        for simulator in ("verilator", "icarus"):
            name = f"test-exported-{simulator}"
            xml = MODULE / (f"build/benchmark-rtl-test/{simulator}/results-benchmark_rtl-short.xml" if core else
                            f"build/exported-quartus/cocotb/{simulator}/results-exported_quartus-short.xml")
            if xml.exists():
                xml.unlink()
            execute(name, ["make", "test-benchmark-rtl" if core else "test-exported-rtl", f"SIM={simulator}",
                           f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            verdict["tests"][name] = verify_xml(xml, 10 if core else 2)
            shutil.copy2(xml, run / f"{name}.xml")
        if core:
            for simulator in ("verilator", "icarus"):
                name = f"test-retire-pipeline-{simulator}"
                xml = MODULE / f"build/retire-pipeline-test/{simulator}/results-retire_pipeline-short.xml"
                if xml.exists():
                    xml.unlink()
                execute(name, ["make", "test-retire-pipeline", f"SIM={simulator}",
                               f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
                verdict["tests"][name] = verify_xml(xml, 2)
                shutil.copy2(xml, run / f"{name}.xml")
        shutil.copytree(MODULE / ("build/benchmark-rtl" if core else "build/quartus"), run / "rtl")
        project = run / "project"
        if core:
            project_name = "m7_core_400mhz"
            compile_command = ["quartus_sh", "-t", str(MODULE / "tools/benchmark_project.tcl"),
                               str(run / "rtl"), str(project), args.family, args.device, "compile"]
        else:
            project_name = "m7_quartus"
            shutil.copy2(MODULE / "quartus/m7_400mhz.sdc", run / "m7_400mhz.sdc")
            compile_command = ["quartus_sh", "-t", str(MODULE / "tools/quartus_project.tcl"),
                               str(run / "rtl"), str(project), args.family, args.device,
                               "compile", str(run / "m7_400mhz.sdc")]
        if args.reuse_fit:
            previous = args.reuse_fit.resolve()
            current_rtl = {str(p.relative_to(run / "rtl")): hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in (run / "rtl").rglob("*") if p.is_file()}
            previous_rtl = {str(p.relative_to(previous / "rtl")): hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in (previous / "rtl").rglob("*") if p.is_file()}
            sdc_name = "m7_core_400mhz.sdc" if core else "m7_400mhz.sdc"
            if not current_rtl or current_rtl != previous_rtl:
                raise RuntimeError("Cannot reuse fit: exported RTL differs")
            if (previous / "project" / sdc_name).read_bytes() != (MODULE / "quartus" / sdc_name).read_bytes():
                raise RuntimeError("Cannot reuse fit: SDC differs")
            shutil.copytree(previous / "project", project,
                            ignore=shutil.ignore_patterns("timing_reports"))
            qsf_path = project / f"{project_name}.qsf"
            text = qsf_path.read_text()
            if f'-name FAMILY "{args.family}"' not in text or f"-name DEVICE {args.device}" not in text:
                raise RuntimeError("Cannot reuse fit: target device differs")
            if "Fitter Status : Successful" not in (project / f"output_files/{project_name}.fit.summary").read_text():
                raise RuntimeError("Cannot reuse fit: Fitter did not finish")
            verdict["reused_fit"] = {"iteration": str(previous), "rtl_sha256": current_rtl,
                                     "sdc_sha256": hashlib.sha256((project / sdc_name).read_bytes()).hexdigest()}
        else:
            execute("quartus-compile", compile_command)
        execute("timing-report", ["quartus_sta", "-t", str(MODULE / "tools/report_timing.tcl"),
                                  str(project / project_name)], allowed=(0, 2))
        verdict.update(inspect_reports(project, args.family, args.device, args.scope))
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
