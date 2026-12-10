#!/usr/bin/env python3
"""One isolated M9-M11 placed-and-routed timing iteration; exit 2 on timing failure."""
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
ROOT = MODULE.parents[1]


def source_paths() -> tuple[list[Path], list[Path]]:
    mapped = subprocess.check_output(["make", "--no-print-directory", "-s", "timing-paths"], cwd=MODULE, text=True).splitlines()
    modules = [Path(p) for p in mapped[:3]]
    dirs = [MODULE, *modules, *(Path(p) for p in mapped[3:]), ROOT / "shared/make", ROOT / "shared/python", ROOT / "shared/generated/retx/python", ROOT / "shared/contracts/retx"]
    files = {ROOT / "AGENTS.md", ROOT / "Makefile", ROOT / "shared/tools/preflight.py", ROOT / "shared/tools/check_imports.py"}
    for directory in dirs:
        files.update(p for p in directory.rglob("*") if p.is_file() and p.suffix in {".bsv", ".py", ".tcl", ".sdc", ".mk", ".json"} and not {"build", "__pycache__"}.intersection(p.relative_to(directory).parts))
        if (directory / "Makefile").exists():
            files.add(directory / "Makefile")
    return sorted(files), modules


def hashes(paths: list[Path]) -> dict[str, str]:
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def verify_xml(path: Path) -> dict:
    root = ET.parse(path).getroot()
    cases = root.findall(".//testcase")
    if not cases or any(root.findall(f".//{name}") for name in ("failure", "error", "skipped")):
        raise RuntimeError(f"Functional regression failed: {path}")
    return {"passed": len(cases), "tests": len(cases)}


def reset_sequence_requirements(text: str) -> dict[str, int]:
    marker = "; Reset Sequence Requirement"
    start = text.find(marker)
    if start < 0:
        raise RuntimeError("Missing fitted reset sequence requirements")
    section = text[start:].split("\n\n", 1)[0]
    requirements = {name: int(cycles) for name, cycles in re.findall(
        r"^;\s*(\S+)\s*;\s*(\d+)\s*;", section, re.M)}
    if "retx_clk" not in requirements:
        raise RuntimeError("Missing retx_clk reset sequence requirement")
    return requirements


def inspect_reports(project: Path, mhz: float) -> dict:
    sdc = (project / "retx_core.sdc").read_text()
    exceptions = re.findall(r"(?m)^\s*(set_false_path[^\n]*)", sdc)
    if sorted(exceptions) != sorted(["set_false_path -from $virtual_inputs", "set_false_path -to [all_outputs]"]):
        raise RuntimeError("Unexpected timing exceptions")
    if re.search(r"(?m)^\s*set_(multicycle_path|max_delay|min_delay|clock_groups|disable_timing)\b", sdc):
        raise RuntimeError("Internal timing overrides are forbidden")
    period = re.search(r"create_clock -name retx_clk -period ([\d.]+)", sdc)
    if not period or abs(float(period[1]) - 1000/mhz) > 1e-6:
        raise RuntimeError("Wrong clock constraint")
    reports = project / "timing_reports"
    with (reports / "summary.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    corners = sorted({int(row["corner"]) for row in rows})
    if not corners:
        raise RuntimeError("No operating corners")
    problems = []
    for corner in corners:
        for group in ("all_internal", "core_internal"):
            for kind in ("setup", "hold", "recovery", "removal"):
                found = [r for r in rows if int(r["corner"]) == corner and r["group"] == group and r["check"] == kind]
                if len(found) != 1 or (kind in {"setup", "hold"} and found[0]["slack_ns"] == "N/A"):
                    raise RuntimeError(f"Missing timing result {corner}/{group}/{kind}")
                value = found[0]["slack_ns"]
                if value != "N/A":
                    if not math.isfinite(float(value)):
                        raise RuntimeError("Non-finite timing slack")
                    if float(value) < 0:
                        problems.append(f"Negative {corner}/{group}/{kind}: {value} ns")
    pulse = {}
    fmax = {}
    for corner in corners:
        text = (reports / f"corner_{corner}_min_pulse_width.rpt").read_text()
        match = re.search(r"Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)", text)
        if not match or int(match[1]) == 0:
            raise RuntimeError("Missing min-pulse-width result")
        pulse[corner] = float(match[3])
        if int(match[2]) or pulse[corner] < 0:
            problems.append(f"Pulse-width failure {corner}")
        text = (reports / f"corner_{corner}_fmax.rpt").read_text()
        matches = re.findall(r"^;\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*retx_clk\s*;", text, re.M)
        if len(matches) != 1:
            raise RuntimeError(f"Missing Fmax result {corner}")
        fmax[corner] = {"fmax_mhz": float(matches[0][0]), "restricted_fmax_mhz": float(matches[0][1])}
        if min(fmax[corner].values()) < mhz:
            problems.append(f"Fmax below target {corner}: {fmax[corner]}")
    text = (reports / "check_timing.rpt").read_text()
    checks = {name: int(count) for name, count in re.findall(r"^;\s*(\w+)\s*;\s*(\d+)\s*;", text, re.M)}
    if not {"no_clock", "no_input_delay", "no_output_delay", "unsupported_latches"} <= checks.keys():
        raise RuntimeError("Incomplete timing constraint checks")
    problems.extend(f"Constraint issue {name}: {count}" for name, count in checks.items() if count)
    text = (reports / "unconstrained_paths.rpt").read_text()
    ucp = re.findall(r"^;\s*(.*?)\s*;\s*(\d+)\s*;\s*(\d+)\s*;", text, re.M)
    if not ucp:
        raise RuntimeError("Missing unconstrained path report")
    problems.extend(f"Unconstrained {name}: {setup}/{hold}" for name, setup, hold in ucp if int(setup) or int(hold))
    fit_summary = (project / "output_files/retx_core.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit_summary:
        raise RuntimeError("Fitter did not complete")
    resource_rows = []
    reset_requirements = {}
    fit_report = project / "output_files/retx_core.fit.rpt"
    if fit_report.exists():
        fit_text = fit_report.read_text()
        reset_requirements = reset_sequence_requirements(fit_text)
        lines = fit_text.splitlines()
        start = next((i for i, line in enumerate(lines) if line.startswith(";") and "Fitter Resource Utilization by Entity" in line), None)
        if start is None:
            raise RuntimeError("Missing fitted resource hierarchy")
        header = next(i for i in range(start + 1, min(start + 8, len(lines))) if "Compilation Hierarchy Node" in lines[i])
        columns = [v.strip() for v in lines[header].split(";")[1:-1]]
        for line in lines[header + 2:]:
            if not line.startswith(";"):
                break
            values = [v.strip() for v in line.split(";")[1:-1]]
            if len(values) == len(columns):
                resource_rows.append(dict(zip(columns, values)))
        (reports / "resources_by_entity.json").write_text(json.dumps(resource_rows, indent=2) + "\n")
    return {"timing_passed": not problems, "problems": problems, "paths": rows, "fmax": fmax,
            "min_pulse_width_slack_ns": pulse, "constraint_checks": checks, "fitter_summary": fit_summary,
            "resources_by_entity": resource_rows,
            "additional_reset_sequence_cycles": reset_requirements,
            "post_fit_reset_simulated": False}


def fitter_period(target_mhz: float, margin_ns: float) -> float:
    if not math.isfinite(target_mhz) or target_mhz <= 0:
        raise ValueError("target must be positive and finite")
    period = math.floor(1000000 / target_mhz + 1e-9) / 1000
    if not math.isfinite(margin_ns) or margin_ns < 0 or margin_ns >= period:
        raise ValueError("fitter margin must be finite, nonnegative and less than the clock period")
    result = math.floor((period - margin_ns) * 1000 + 1e-9) / 1000
    if result <= 0:
        raise ValueError("fitter period must remain positive at 1 ps resolution")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", default="Agilex 7")
    parser.add_argument("--device", default="AGIB027R29A1E2VC")
    parser.add_argument("--target-mhz", type=float, default=450)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--fit-margin-ns", type=float, default=0)
    parser.add_argument("--bsc", default="bsc")
    parser.add_argument("--run-root", type=Path, default=MODULE / "build/timing-iterations")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--wait-lock", action="store_true", help="Queue behind a running standalone Retx iteration")
    parser.add_argument("--existing-bdir", type=Path, help="Reuse already compiled production BSC output; source hashes still recorded")
    args = parser.parse_args()
    try:
        fit_period = fitter_period(args.target_mhz, args.fit_margin_ns)
    except ValueError as error:
        parser.error(str(error))
    run_root = args.run_root.resolve()
    run_root.mkdir(parents=True, exist_ok=True)
    lock = (MODULE / "build/.timing-iteration.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if args.wait_lock else fcntl.LOCK_NB))
    except BlockingIOError:
        parser.error("A Retx timing iteration is running; use --wait-lock to queue")
    run = run_root / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    run.mkdir()
    print(f"ITERATION_DIR={run}", flush=True)
    paths, modules = source_paths()
    initial = hashes(paths)
    for path in paths:
        destination = run / "source" / path.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    (run / "source_hashes.json").write_text(json.dumps(initial, indent=2) + "\n")
    diff = subprocess.check_output(["git", "diff", "--binary", "--", "integrations/retx", *(str(p.relative_to(ROOT)) for p in modules)], cwd=ROOT)
    (run / "changes.patch").write_bytes(diff)
    env = dict(os.environ, PYTHON=sys.executable)
    verdict = {"scope": "M9-M11 registered-boundary standalone core benchmark, NOT board or main-datapath sign-off",
               "target_mhz": args.target_mhz, "period_ns": 1000/args.target_mhz, "family": args.family,
               "device": args.device, "seed": args.seed, "tests": {}, "tests_skipped": args.skip_tests,
               "fit_margin_ns": args.fit_margin_ns, "fit_period_ns": fit_period,
               "signoff_clock_restored_after_fit": False,
               "virtual_port_paths_excluded": True, "internal_paths_excluded": False, "board_io_passed": None}

    def execute(name: str, command: list[str], cwd: Path = MODULE, allowed: tuple[int, ...] = (0,), extra_env: dict[str, str] | None = None) -> None:
        print(f"STEP={name}", flush=True)
        with (run / f"{name}.log").open("w") as log:
            result = subprocess.run(command, cwd=cwd, env=dict(env, **(extra_env or {})), stdout=log, stderr=subprocess.STDOUT)
        if result.returncode not in allowed:
            raise RuntimeError(f"{name} failed ({result.returncode}); see {run / (name + '.log')}")

    try:
        execute("preflight", ["make", "preflight", f"PYTHON={sys.executable}"])
        if not args.skip_tests:
            for directory in [*modules, MODULE]:
                name = f"test-{directory.name}"
                execute(name, ["make", "test", f"PYTHON={sys.executable}", f"BSC={args.bsc}"], directory)
                xmls = list((directory / "build/cocotb/verilator").glob("results-*-short.xml"))
                if len(xmls) != 1:
                    raise RuntimeError(f"Expected one functional result: {directory}")
                verdict["tests"][name] = verify_xml(xmls[0])
                shutil.copy2(xmls[0], run / (name + ".xml"))
        if args.existing_bdir:
            execute("rtl-export", [sys.executable, str(MODULE / "tools/export_rtl.py"), "--bsc", args.bsc, "--bdir", str(args.existing_bdir.resolve()), "--output", str(run / "rtl")])
        else:
            execute("rtl-export", ["make", "timing-export", f"PYTHON={sys.executable}", f"BSC={args.bsc}", f"TIMING_BSC_DIR={run / 'bsc'}", f"TIMING_RTL_DIR={run / 'rtl'}"])
        if hashes(paths) != initial:
            raise RuntimeError("Relevant sources changed during RTL export; result is stale")
        bundle_manifest = json.loads((run / "rtl/manifest.json").read_text())
        frozen_project_tool = run / "source/integrations/retx/tools/quartus_project.tcl"
        frozen_report_tool = run / "source/integrations/retx/tools/report_timing.tcl"
        execute("wrapper-lint", ["iverilog", "-g2012", "-s", "retx_core_benchmark", "-o", str(run / "wrapper.vvp"), *map(str, (run / "rtl/rtl").glob("*.v"))])
        for simulator in ("verilator", "icarus"):
            name = f"test-exported-{simulator}"
            execute(name, ["make", "-o", "verilog", "run", f"SIM={simulator}", "SIM_TARGET=exported",
                           f"SIM_CONFIG={run / 'source/integrations/retx/tools/exported_sim_config.py'}",
                           f"PYTHON={sys.executable}", f"BSC={args.bsc}"],
                    extra_env={"RETX_RTL_BUNDLE": str(run / "rtl"), "RETX_RTL_SIM_BUILD": str(run / "exported-sim"),
                               "RETX_TEST_TOP": "mkRetxTop", "RETX_TEST_MODULE": "tests.test_top"})
            xml = run / f"exported-sim/{simulator}/results-exported-short.xml"
            verdict["tests"][name] = verify_xml(xml)
            shutil.copy2(xml, run / (name + ".xml"))
        undefined = run / "undefined-rtl"
        shutil.copytree(run / "rtl", undefined)
        (undefined / "rtl/00_no_initial_blocks.v").write_text("`define BSV_NO_INITIAL_BLOCKS\n", encoding="ascii")
        tops = ("mkRetxStateManager", "mkRetxReportEngine", "mkRetxRetryEngine", "mkRetxTop")
        test_modules = ("tests.test_state", "tests.test_report", "tests.test_retry", "tests.test_top")
        for directory, top, test_module in zip([*modules, MODULE], tops, test_modules):
            name = f"test-undefined-{top}"
            build = run / "undefined-sim" / top
            execute(name, ["make", "-o", "verilog", "run", "SIM=icarus", "SIM_TARGET=exported",
                           f"SIM_CONFIG={run / 'source/integrations/retx/tools/exported_sim_config.py'}",
                           f"PYTHON={sys.executable}", f"BSC={args.bsc}"], cwd=directory,
                    extra_env={"RETX_RTL_BUNDLE": str(undefined), "RETX_RTL_SIM_BUILD": str(build),
                               "RETX_TEST_TOP": top, "RETX_TEST_MODULE": test_module})
            xml = build / "icarus/results-exported-short.xml"
            verdict["tests"][name] = verify_xml(xml)
            shutil.copy2(xml, run / (name + ".xml"))
        verdict["undefined_initialization_checked"] = True
        execute("quartus-compile", ["quartus_sh", "-t", str(frozen_project_tool), str(run / "rtl"), str(run / "project"), args.family, args.device, str(args.target_mhz), str(args.seed), "compile", str(args.fit_margin_ns)])
        execute("timing-report", ["quartus_sta", "-t", str(frozen_report_tool), str(run / "project/retx_core"), str(args.target_mhz)], allowed=(0, 2))
        verdict.update(inspect_reports(run / "project", args.target_mhz))
        if not verdict["additional_reset_sequence_cycles"]:
            raise RuntimeError("Fitted reset sequence contract was not reported")
        verdict["signoff_clock_restored_after_fit"] = True
        for name, expected in bundle_manifest["rtl_sha256"].items():
            if hashlib.sha256((run / "rtl/rtl" / name).read_bytes()).hexdigest() != expected:
                raise RuntimeError(f"Frozen RTL bundle changed: {name}")
        verdict["active_sources_changed_after_export"] = hashes(paths) != initial
        verdict["state"] = "timing_passed_tests_skipped" if verdict["timing_passed"] and args.skip_tests else "passed" if verdict["timing_passed"] else "timing_failed"
        verdict["passed"] = verdict["timing_passed"] and not args.skip_tests
    except Exception as error:
        verdict.update(passed=False, state="flow_failed", error=str(error))
    (run / "result.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(json.dumps({"state": verdict["state"], "result": str(run / "result.json"), "error": verdict.get("error"), "problems": verdict.get("problems", [])}), flush=True)
    return 1 if verdict["state"] == "flow_failed" else 2 if not verdict["timing_passed"] else 0


if __name__ == "__main__":
    sys.exit(main())
