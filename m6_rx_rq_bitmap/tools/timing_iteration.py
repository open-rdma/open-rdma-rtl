#!/usr/bin/env python3
"""Reproducible M6 fit/STA iteration: 0 pass, 2 timing failure, 1 flow failure."""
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
    if (len(cases) != expected or root.findall(".//failure")
            or root.findall(".//error") or root.findall(".//skipped")):
        raise RuntimeError(f"Functional regression failed: {path}")
    return {"tests": len(cases), "passed": len(cases)}


def inspect_reports(project: Path, device: str, family: str, scope: str = "standalone") -> dict:
    core_only = scope == "core"
    sdc = (project / ("m6_core_400mhz.sdc" if core_only else "m6_400mhz.sdc")).read_text()
    exceptions = [line.strip() for line in sdc.splitlines()
                  if line.strip().startswith("set_false_path")]
    expected_exceptions = (["set_false_path -from $virtual_inputs", "set_false_path -to [all_outputs]"]
                           if core_only else ["set_false_path -from [get_ports RST_N]"])
    if exceptions != expected_exceptions:
        raise RuntimeError("Unexpected timing exceptions")
    for command in ("set_multicycle_path", "set_max_delay", "set_min_delay",
                    "set_clock_groups", "set_disable_timing"):
        if re.search(rf"(?m)^\s*{command}\b", sdc):
            raise RuntimeError(f"Disallowed timing override: {command}")
    output = project / "output_files"
    fit = (output / "m6_400mhz.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit:
        raise RuntimeError("Fitter did not complete")
    for label, expected in (("Device", device), ("Family", family)):
        if not re.search(rf"(?m)^{label}\s*:\s*{re.escape(expected)}\s*$", fit):
            raise RuntimeError(f"Unexpected fitted {label}")
    fit_lines = (output / "m6_400mhz.fit.rpt").read_text().splitlines()
    start = next(i for i, line in enumerate(fit_lines)
                 if line.startswith(";") and "Fitter RAM Summary" in line)
    header = next(i for i in range(start + 1, min(start + 10, len(fit_lines)))
                  if "M20K blocks" in fit_lines[i])
    columns = [v.strip() for v in fit_lines[header].split(";")[1:-1]]
    pending_ram = []
    for line in fit_lines[header + 2:]:
        if not line.startswith(";"):
            break
        values = [v.strip() for v in line.split(";")[1:-1]]
        if len(values) != len(columns):
            continue
        row = dict(zip(columns, values))
        if "core_pendingPackets|RAM|" in row["Name"]:
            pending_ram.append(row)
    if (len(pending_ram) != 1 or pending_ram[0]["Type"] != "M20K"
            or int(pending_ram[0]["Port A Depth"]) != 64
            or int(pending_ram[0]["Port A Width"]) != 217
            or float(pending_ram[0]["M20K blocks"]) <= 0):
        raise RuntimeError("Pending packets must map to a complete 64x217 M20K memory")
    with (output / "m6_summary.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    corners = sorted({int(row["corner"]) for row in rows})
    if not corners:
        raise RuntimeError("No timing corners")
    with (output / "m6_complete.tsv").open() as stream:
        completion = list(csv.DictReader(stream, delimiter="\t"))
    if (len(completion) != 1 or corners != list(range(1, int(completion[0]["corners"]) + 1))
            or float(completion[0]["period_ns"]) != 2.5):
        raise RuntimeError("Incomplete all-corner reporting or wrong clock period")
    problems = []
    for corner in corners:
        for group in ("all", "internal", "core_internal"):
            for kind in ("setup", "hold", "recovery", "removal"):
                found = [r for r in rows if int(r["corner"]) == corner
                         and r["group"] == group and r["check"] == kind]
                if len(found) != 1 or (kind in {"setup", "hold"} and found[0]["slack_ns"] == "N/A"):
                    raise RuntimeError(f"Missing timing result: {corner}/{group}/{kind}")
                slack = found[0]["slack_ns"]
                if slack != "N/A":
                    value = float(slack)
                    if not math.isfinite(value):
                        raise RuntimeError("Non-finite slack")
                    if value < 0:
                        problems.append(f"Negative {corner}/{group}/{kind}: {slack} ns")
    pulse = {}
    fmax = {}
    for corner in corners:
        text = (output / f"m6_corner{corner}_min_pulse_width.rpt").read_text()
        match = re.search(r"Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)", text)
        if not match or int(match[1]) < 1:
            raise RuntimeError("Missing min-pulse-width result")
        pulse[corner] = float(match[3])
        if int(match[2]) or pulse[corner] < 0:
            problems.append(f"Pulse width failure in corner {corner}")
        text = (output / f"m6_corner{corner}_fmax.rpt").read_text()
        match = re.search(r"^;\s*([\d.]+)\s+MHz\s*;\s*([\d.]+)\s+MHz\s*;\s*m6_clk\s*;", text, re.M)
        if not match:
            raise RuntimeError(f"Missing Fmax result in corner {corner}")
        fmax[corner] = {"fmax_mhz": float(match[1]), "restricted_fmax_mhz": float(match[2])}
        if min(fmax[corner].values()) < 400:
            problems.append(f"Fmax below 400 MHz in corner {corner}")
    text = (output / "m6_check_timing.rpt").read_text()
    checks = {name: int(count) for name, count in re.findall(r"^;\s*(\w+)\s*;\s*(\d+)\s*;", text, re.M)}
    if not {"no_clock", "no_input_delay", "no_output_delay", "unsupported_latches"} <= checks.keys():
        raise RuntimeError("Incomplete constraint checks")
    problems.extend(f"Constraint issue {name}: {count}" for name, count in checks.items() if count)
    text = (output / "m6_unconstrained.rpt").read_text()
    ucp = re.findall(r"^;\s*(.*?)\s*;\s*(\d+)\s*;\s*(\d+)\s*;", text, re.M)
    if not ucp:
        raise RuntimeError("Missing unconstrained path summary")
    problems.extend(f"Unconstrained {name}: setup={setup}, hold={hold}"
                    for name, setup, hold in ucp if int(setup) or int(hold))
    return {"passed": not problems, "problems": problems, "paths": rows,
            "fmax": fmax, "min_pulse_width_slack_ns": pulse,
            "constraint_checks": checks, "fitter_summary": fit, "pending_ram": pending_ram}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--scope", choices=("core", "standalone"), default="core")
    parser.add_argument("--altera-mf", type=Path, default=None,
                        help="Altera altera_mf.v simulation model for exported BRAM RTL")
    parser.add_argument("--run-root", type=Path, default=Path("build/timing-iterations"))
    args = parser.parse_args()
    if args.seed < 1:
        parser.error("--seed must be positive")
    run_root = args.run_root if args.run_root.is_absolute() else MODULE / args.run_root
    run_root.mkdir(parents=True, exist_ok=True)
    (MODULE / "build").mkdir(exist_ok=True)
    lock = (MODULE / "build/.timing-iteration.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError("An M6 timing iteration is already running")
    run = run_root / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    run.mkdir()
    print(f"ITERATION_DIR={run}", flush=True)
    initial = sources()
    for relative in initial:
        destination = run / "source" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    (run / "source_hashes.json").write_text(json.dumps(initial, indent=2) + "\n")
    diff = subprocess.run(["git", "diff", "--binary", "--", "m6_rx_rq_bitmap", "shared"],
                          cwd=ROOT, text=True, capture_output=True, check=True)
    (run / "changes.patch").write_text(diff.stdout)
    env = dict(os.environ, PYTHON=sys.executable)
    verdict = {"scope": args.scope, "board_io_passed": None,
               "scope_description": ("all internal paths including narrow adapter; virtual port paths excluded"
                                     if args.scope == "core" else "virtual ports with 0.5 ns I/O budgets"),
               "target_mhz": 400, "period_ns": 2.5, "family": args.family,
               "device": args.device, "seed": args.seed, "internal_paths_excluded": False,
               "external_async_reset_excluded": True,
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
        for simulator in ("verilator", "icarus"):
            for target, expected in (("test-long", 16), ("test-quartus", 3)):
                name = f"{target}-{simulator}"
                execute(name, ["make", target, f"SIM={simulator}", f"PYTHON={sys.executable}"])
                xml = MODULE / (f"build/cocotb/{simulator}/results-default-long.xml" if target == "test-long"
                                else f"build/cocotb-quartus/{simulator}/results-quartus-short.xml")
                verdict["tests"][name] = verify_xml(xml, expected)
                shutil.copy2(xml, run / f"{name}.xml")
        project = run / "project"
        execute("export", ["make", "quartus-verilog", f"PYTHON={sys.executable}", f"QUARTUS_BUNDLE={project}"])
        quartus = shutil.which("quartus_sh")
        if quartus is None:
            raise RuntimeError("quartus_sh not found")
        models = ([args.altera_mf] if args.altera_mf else [
            Path(quartus).resolve().parents[1] / "eda/sim_lib/altera_mf.v",
            Path(quartus).resolve().parents[2] / "ip/altera/subsystems/hssi_ss/example_project/common_f/altera_mf.v"])
        model = next((p for p in models if p.is_file()), None)
        if model is None:
            raise RuntimeError("Set --altera-mf to an installed Altera simulation model")
        sim_rtl = run / "exported-sim"
        shutil.copytree(project / "rtl", sim_rtl)
        shutil.copy2(model, sim_rtl / "altera_mf.v")
        verdict["altera_mf_sha256"] = hashlib.sha256(model.read_bytes()).hexdigest()
        verdict["altera_mf_model"] = str(model)
        env["M6_RTL_SIM_DIR"] = str(sim_rtl)
        execute("test-exported-icarus", ["make", "run", "SIM=icarus", "SIM_TARGET=quartus_rtl",
                                        f"PYTHON={sys.executable}"])
        xml = MODULE / "build/cocotb-exported/icarus/results-quartus_rtl-short.xml"
        verdict["tests"]["test-exported-icarus"] = verify_xml(xml, 3)
        shutil.copy2(xml, run / "test-exported-icarus.xml")
        shutil.copytree(project / "rtl", run / "rtl")
        execute("tool-version", ["quartus_sh", "--version"])
        execute("quartus-compile", ["quartus_sh", "-t", str(project / "run_quartus.tcl"),
                                    args.device, args.family,
                                    "core" if args.scope == "core" else "virtual", str(args.seed), "compile-only"])
        execute("timing-report", ["quartus_sta", "-t", str(project / "report_timing.tcl"),
                                  str(project / "m6_400mhz")], allowed=(0, 2))
        verdict.update(inspect_reports(project, args.device, args.family, args.scope))
        if sources() != initial:
            raise RuntimeError("M6/shared sources changed during this iteration; results are stale")
        verdict["state"] = "passed" if verdict["passed"] else "timing_failed"
    except Exception as error:
        verdict.update(passed=False, state="flow_failed", error=str(error))
    (run / "result.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(json.dumps({"state": verdict["state"], "result": str(run / "result.json"),
                      "problems": verdict.get("problems", []), "error": verdict.get("error")}), flush=True)
    return 0 if verdict["passed"] else (2 if verdict["state"] == "timing_failed" else 1)


if __name__ == "__main__":
    sys.exit(main())
