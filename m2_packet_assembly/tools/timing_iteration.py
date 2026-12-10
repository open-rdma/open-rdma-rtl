#!/usr/bin/env python3
"""One M2 OOC iteration: 0 pass, 2 timing/design-rule failure, 1 flow failure."""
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


def module_dirs() -> dict[int, Path]:
    mapping = (ROOT / "shared/make/modules.mk").read_text()
    return {int(n): ROOT / name for n, name in re.findall(r"^M(\d+)_DIR_NAME\s*:=\s*(\S+)", mapping, re.M)}


def sources() -> dict[str, str]:
    paths = [ROOT / "Makefile", ROOT / "AGENTS.md"]
    for base in (MODULE, ROOT / "shared"):
        paths.extend(p for p in base.rglob("*") if p.is_file()
                     and not {"build", "__pycache__"}.intersection(p.relative_to(base).parts)
                     and (p.suffix in {".bsv", ".py", ".tcl", ".sdc", ".mk"} or p.name == "Makefile"))
    paths.extend(module_dirs()[1] / "tools" / name for name in ("export_quartus_rtl.py", "listVlogFiles.tcl"))
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(paths))}


def verify_xml(path: Path, expected: int) -> dict:
    root = ET.parse(path).getroot()
    cases = root.findall(".//testcase")
    if len(cases) != expected or any(root.findall(f".//{tag}") for tag in ("failure", "error", "skipped")):
        raise RuntimeError(f"Expected {expected} passing tests without skips: {path}")
    return {"tests": len(cases), "passed": len(cases)}


def revision_name(target_mhz: float = 450) -> str:
    if not math.isfinite(target_mhz) or not 50 <= target_mhz <= 1000:
        raise ValueError("Target MHz must be finite and between 50 and 1000")
    return f"m2_core_{target_mhz:g}mhz".replace(".", "p")


def clock_period_ns(target_mhz: float = 450) -> float:
    revision_name(target_mhz)
    # Quartus timing-netlist resolution is 1 ps. Round down, never relax target.
    return math.floor(1_000_000 / target_mhz + 1e-9) / 1000


def fitter_period_ns(target_mhz: float, margin_ns: float) -> float:
    return math.floor((clock_period_ns(target_mhz) - margin_ns) * 1000 + 1e-9) / 1000


def timing_sdc(target_mhz: float = 450) -> str:
    revision_name(target_mhz)
    text = (MODULE / "quartus/m2_core_450mhz.sdc").read_text()
    if target_mhz != 450:
        text = text.replace("create_clock -name m2_clk -period 2.222",
                            f"create_clock -name m2_clk -period {clock_period_ns(target_mhz):.3f}")
    return text


def inspect_design_assistant(project: Path, target_mhz: float = 450) -> dict:
    revision = revision_name(target_mhz)
    output = project / "output_files"
    text = (output / f"{revision}.tq.drc.signoff.rpt").read_text()
    rules = {}
    for code, severity, violations, waived in re.findall(
            r"^;\s*([A-Z]+-\d+)\s+-[^;]+;\s*(High|Medium|Low)\s*;\s*([\d,+]+)\s*;\s*([\d,]+)\s*;", text, re.M):
        if code in rules:
            raise RuntimeError(f"Duplicate Design Assistant rule: {code}")
        rules[code] = {"severity": severity,
                       "violations": int(violations.replace(",", "").rstrip("+")),
                       "count_is_lower_bound": violations.endswith("+"),
                       "waived": int(waived.replace(",", ""))}
    if not {"CDC-50006", "CDC-50007", "FLP-10501"} <= rules.keys():
        raise RuntimeError("Incomplete Design Assistant signoff report")
    sta = (output / f"{revision}.sta.rpt").read_text()
    flags = {}
    for name in ("Design Closure Summary", "Timing Closure", "Design Assistant Summary"):
        matches = re.findall(rf"^;[ \t]*{re.escape(name)}[ \t]*;[ \t]*([^;\r\n]+?)[ \t]*;[ \t]*$", sta, re.M)
        if len(matches) != 1:
            raise RuntimeError(f"Missing or ambiguous {name}")
        flags[name] = matches[0].strip()
    problems = [f"Design Assistant High {code}: {rule['violations']} violations"
                for code, rule in rules.items()
                if rule["severity"] == "High" and rule["violations"]]
    problems.extend(f"Design Assistant High {code}: {rule['waived']} waived findings"
                    for code, rule in rules.items()
                    if rule["severity"] == "High" and rule["waived"])
    if flags["Design Closure Summary"] != "Pass":
        problems.append(f"Quartus Design Closure Summary: {flags['Design Closure Summary']}")
    if flags["Timing Closure"] != "Pass":
        problems.append(f"Quartus Timing Closure: {flags['Timing Closure']}")
    # Retain earlier-stage reset-release findings; OOC signoff is not board signoff.
    earlier = {}
    for stage, filename in (("elaborated", f"{revision}.drc.partitioned.rpt"),
                            ("synthesized", f"{revision}.drc.synthesized.rpt")):
        path = output / filename
        if not path.is_file():
            raise RuntimeError(f"Missing {stage} Design Assistant report")
        earlier[stage] = [{"rule": code, "severity": severity, "violations": count}
                          for code, severity, count in re.findall(
                              r"^;\s*([A-Z]+-\d+)\s+-[^;]+;\s*(High|Medium|Low)\s*;\s*([\d,+]+)\s*;", path.read_text(), re.M)
                          if int(count.replace(",", "").rstrip("+"))]
    return {"passed": not problems, "problems": problems, "summary": flags,
            "signoff_rules": rules, "earlier_stage_findings": earlier,
            "scope": "OOC timing signoff High rules and GUI Design Closure; NOT board/reset-release signoff"}


def inspect_reports(project: Path, target_mhz: float = 450,
                    setup_margin_goal_ns: float = 0) -> dict:
    revision = revision_name(target_mhz)
    if not math.isfinite(setup_margin_goal_ns) or setup_margin_goal_ns < 0:
        raise ValueError("Setup margin goal must be finite and nonnegative")
    sdc = (project / f"{revision}.sdc").read_text()
    # Require the exact reviewed constraint file, not just plausible exceptions.
    if sdc != timing_sdc(target_mhz):
        raise RuntimeError("Project SDC differs from reviewed M2 constraints")
    exceptions = re.findall(r"(?m)^\s*set_false_path[^\n]*", sdc)
    if sorted(s.strip() for s in exceptions) != sorted(("set_false_path -from $virtual_inputs", "set_false_path -to [all_outputs]")):
        raise RuntimeError("Unexpected timing exceptions")
    if re.search(r"(?m)^\s*set_(?:multicycle_path|max_delay|min_delay|clock_groups|disable_timing)\b", sdc):
        raise RuntimeError("Internal timing override is forbidden")
    reports = project / "timing_reports"
    with (reports / "summary.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    corners = sorted({int(r["corner"]) for r in rows})
    if not corners:
        raise RuntimeError("Missing timing corners")
    problems = []
    for corner in corners:
        for group in ("all_internal", "core_internal"):
            for kind in ("setup", "hold", "recovery", "removal"):
                found = [r for r in rows if int(r["corner"]) == corner and r["group"] == group and r["check"] == kind]
                if len(found) != 1 or (kind in {"setup", "hold"} and found[0]["slack_ns"] == "N/A"):
                    raise RuntimeError(f"Missing result: {corner}/{group}/{kind}")
                if found[0]["slack_ns"] != "N/A" and not math.isfinite(float(found[0]["slack_ns"])):
                    raise RuntimeError("Non-finite timing slack")
                if found[0]["slack_ns"] != "N/A" and float(found[0]["slack_ns"]) < 0:
                    problems.append(f"Negative {corner}/{group}/{kind}: {found[0]['slack_ns']} ns")
    pulse, fmax = {}, {}
    for corner in corners:
        text = (reports / f"corner_{corner}_min_pulse_width.rpt").read_text()
        match = re.search(r"Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)", text)
        if not match or not int(match[1]):
            raise RuntimeError("Missing min-pulse-width result")
        pulse[corner] = float(match[3])
        if int(match[2]) or pulse[corner] < 0:
            problems.append(f"Min pulse width failure: corner {corner}")
        text = (reports / f"corner_{corner}_fmax.rpt").read_text()
        match = re.search(r"^;\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*m2_clk\s*;", text, re.M)
        if not match:
            raise RuntimeError(f"Missing m2_clk Fmax at corner {corner}")
        fmax[corner] = {"fmax_mhz": float(match[1]), "restricted_fmax_mhz": float(match[2])}
        if min(float(match[1]), float(match[2])) < target_mhz:
            problems.append(f"Fmax below {target_mhz:g} MHz: corner {corner}")
    text = (reports / "check_timing.rpt").read_text()
    checks = {name: int(count) for name, count in re.findall(r"^;\s*(\w+)\s*;\s*(\d+)\s*;", text, re.M)}
    if not {"no_clock", "no_input_delay", "no_output_delay", "unsupported_latches"} <= checks.keys():
        raise RuntimeError("Incomplete constraint checks")
    problems.extend(f"Constraint issue {name}: {count}" for name, count in checks.items() if count)
    text = (reports / "unconstrained_paths.rpt").read_text()
    ucp = re.findall(r"^;\s*(.*?)\s*;\s*(\d+)\s*;\s*(\d+)\s*;", text, re.M)
    if not ucp:
        raise RuntimeError("Missing unconstrained path summary")
    problems.extend(f"Unconstrained {name}: setup={setup}, hold={hold}" for name, setup, hold in ucp if int(setup) or int(hold))
    with (reports / "registers.tsv").open() as stream:
        inventory = {row["group"]: int(row["registers"]) for row in csv.DictReader(stream, delimiter="\t")}
    if not {"all_internal", "core_internal", "m2", "aligner", "boundary"} <= inventory.keys():
        raise RuntimeError("Incomplete production register inventory")
    if any(inventory[name] <= 0 for name in ("m2", "aligner", "boundary")):
        raise RuntimeError("A production module has no retained registers")
    if inventory["all_internal"] <= inventory["core_internal"]:
        raise RuntimeError("Registered external boundary is missing")
    fit_summary = (project / f"output_files/{revision}.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit_summary:
        raise RuntimeError("Fitter did not complete")
    timing_passed = not problems
    design_assistant = inspect_design_assistant(project, target_mhz)
    problems.extend(design_assistant["problems"])
    worst_setup = min(float(r["slack_ns"]) for r in rows if r["check"] == "setup")
    worst_hold = min(float(r["slack_ns"]) for r in rows if r["check"] == "hold")
    return {"passed": not problems, "timing_passed": timing_passed,
            "worst_setup_slack_ns": worst_setup, "worst_hold_slack_ns": worst_hold,
            "requested_setup_margin_ns": setup_margin_goal_ns,
            "setup_margin_goal_met": timing_passed and worst_setup >= setup_margin_goal_ns,
            "setup_margin_shortfall_ns": max(0.0, setup_margin_goal_ns - worst_setup),
            "design_assistant_passed": design_assistant["passed"],
            "design_closure_passed": design_assistant["summary"]["Design Closure Summary"] == "Pass",
            "design_assistant": design_assistant, "problems": problems, "paths": rows,
            "fmax": fmax, "min_pulse_width_slack_ns": pulse, "constraint_checks": checks,
            "register_inventory": inventory, "fitter_summary": fit_summary}
