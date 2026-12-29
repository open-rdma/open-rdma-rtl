#!/usr/bin/env python3
"""One RX OOC iteration: 0 pass, 2 timing/design-rule failure, 1 flow failure."""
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


def module_dirs() -> dict[int, Path]:
    mapping = (ROOT / "shared/make/modules.mk").read_text()
    return {int(n): ROOT / name for n, name in re.findall(r"^M(\d+)_DIR_NAME\s*:=\s*(\S+)", mapping, re.M)}


def sources() -> dict[str, str]:
    paths = [ROOT / "Makefile", ROOT / "AGENTS.md"]
    for base in [MODULE, ROOT / "shared", *(module_dirs()[n] for n in range(1, 9))]:
        paths.extend(p for p in base.rglob("*") if p.is_file()
                     and not {"build", "__pycache__"}.intersection(p.relative_to(base).parts)
                     # Retx-only TB helpers are not imported by RX tests/export/preflight.
                     and not p.is_relative_to(ROOT / "shared/python/openrdma_flow_tb/retx")
                     and (p.suffix in {".bsv", ".py", ".tcl", ".sdc", ".mk"} or p.name == "Makefile"))
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(paths))}


def verify_xml(path: Path, expected: int) -> dict:
    root = ET.parse(path).getroot()
    cases = root.findall(".//testcase")
    if len(cases) != expected or any(root.findall(f".//{tag}") for tag in ("failure", "error", "skipped")):
        raise RuntimeError(f"Expected {expected} passing tests without skips: {path}")
    return {"tests": len(cases), "passed": len(cases)}


def revision_name(target_mhz: float = 400) -> str:
    if not math.isfinite(target_mhz) or not 50 <= target_mhz <= 1000:
        raise ValueError("Target MHz must be finite and between 50 and 1000")
    return f"rx_core_{target_mhz:g}mhz".replace(".", "p")


def clock_period_ns(target_mhz: float = 400) -> float:
    revision_name(target_mhz)
    # Quartus timing-netlist resolution is 1 ps. Round down, never relax target.
    return math.floor(1_000_000 / target_mhz + 1e-9) / 1000


def fitter_period_ns(target_mhz: float, margin_ns: float) -> float:
    return math.floor((clock_period_ns(target_mhz) - margin_ns) * 1000 + 1e-9) / 1000


def timing_sdc(target_mhz: float = 400) -> str:
    revision_name(target_mhz)
    text = (MODULE / "quartus/rx_core_400mhz.sdc").read_text()
    if target_mhz != 400:
        text = text.replace("create_clock -name rx_clk -period 2.500",
                            f"create_clock -name rx_clk -period {clock_period_ns(target_mhz):.3f}")
    return text


def report_revision(target_mhz: float, compiled_revision: str | None = None) -> str:
    default = revision_name(target_mhz)
    if compiled_revision is None:
        return default
    if not re.fullmatch(r"rx_core_\d+(?:p\d+)?mhz", compiled_revision):
        raise ValueError("Invalid compiled RX revision")
    return compiled_revision


def inspect_design_assistant(project: Path, target_mhz: float = 400,
                             compiled_revision: str | None = None) -> dict:
    revision = report_revision(target_mhz, compiled_revision)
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


def inspect_reports(project: Path, target_mhz: float = 400,
                    setup_margin_goal_ns: float = 0,
                    compiled_revision: str | None = None) -> dict:
    # Routed snapshots can be re-signed at a new clock without renaming their
    # compiled database. SDC and frequency gates still use the actual target.
    revision = report_revision(target_mhz, compiled_revision)
    if not math.isfinite(setup_margin_goal_ns) or setup_margin_goal_ns < 0:
        raise ValueError("Setup margin goal must be finite and nonnegative")
    sdc = (project / f"{revision}.sdc").read_text()
    # Require the exact reviewed constraint file, not just plausible exceptions.
    if sdc != timing_sdc(target_mhz):
        raise RuntimeError("Project SDC differs from reviewed RX constraints")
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
        match = re.search(r"^;\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*rx_clk\s*;", text, re.M)
        if not match:
            raise RuntimeError(f"Missing rx_clk Fmax at corner {corner}")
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
    if not {"all_internal", "core_internal", "m4", "m5", "m6", "m7", "m8"} <= inventory.keys():
        raise RuntimeError("Incomplete production register inventory")
    if any(inventory[name] <= 0 for name in ("m4", "m5", "m6", "m7", "m8")):
        raise RuntimeError("A production module has no retained registers")
    if inventory["all_internal"] <= inventory["core_internal"]:
        raise RuntimeError("Registered external boundary is missing")
    fit_summary = (project / f"output_files/{revision}.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit_summary:
        raise RuntimeError("Fitter did not complete")
    fit = (project / f"output_files/{revision}.fit.rpt").read_text().splitlines()
    start = next(i for i, line in enumerate(fit) if line.startswith(";") and "Fitter RAM Summary" in line)
    header = next(i for i in range(start + 1, start + 8) if "M20K blocks" in fit[i])
    columns = [v.strip() for v in fit[header].split(";")[1:-1]]
    banks, pending_banks = [], []
    for number in range(header + 2, len(fit)):
        if not fit[number].startswith(";"):
            break
        values = [v.strip() for v in fit[number].split(";")[1:-1]]
        if len(values) != len(columns):
            continue
        row = dict(zip(columns, values))
        if "window_pendingPackets" in row["Name"]:
            if row["Type"] != "M20K" or int(row["Port A Depth"]) != 64 or int(row["Port A Width"]) != 217:
                problems.append(f"Wrong pending-packet RAM mapping: {row['Name']}")
            pending_banks.append(row)
        match = re.search(r"buffer_lanes_([0-3])_(even|odd)Payload_memory", row["Name"])
        if match:
            if row["Type"] != "M20K" or int(row["Port A Depth"]) != 1040 or int(row["Port A Width"]) != 256:
                problems.append(f"Wrong payload RAM mapping: {row['Name']}")
            banks.append({"lane": int(match[1]), "bank": match[2], "m20k": float(row["M20K blocks"]), "report_line": number + 1})
    if len(banks) != 8 or {(r["lane"], r["bank"]) for r in banks} != {(i, b) for i in range(4) for b in ("even", "odd")}:
        problems.append("Expected eight complete production payload RAM banks")
    if len(pending_banks) != 1:
        problems.append("Expected complete 64x217 M6 pending-packet M20K memory")
    timing_passed = not problems
    design_assistant = inspect_design_assistant(project, target_mhz, compiled_revision)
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
            "register_inventory": inventory, "payload_banks": banks, "fitter_summary": fit_summary}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--bsc", default=os.getenv("BSC", "bsc"))
    parser.add_argument("--run-root", type=Path, default=MODULE / "build/timing-iterations")
    parser.add_argument("--inspect-project", type=Path)
    parser.add_argument("--inspect-revision",
                        help="Compiled database revision for re-signed routed snapshots; inspect only")
    parser.add_argument("--target-mhz", type=float, default=400)
    parser.add_argument("--setup-margin-ns", type=float, default=0,
                        help="Desired setup headroom; reported separately from frequency pass")
    parser.add_argument("--fit-margin-ns", type=float, default=0,
                        help="Tighten the fitter period only, then sign off at target-mhz")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--logic-fifo-profile", choices=("none", "m4-control", "m4-ingress", "rx-control"), default="none")
    args = parser.parse_args()
    revision = revision_name(args.target_mhz)
    if (not math.isfinite(args.setup_margin_ns) or args.setup_margin_ns < 0
            or not math.isfinite(args.fit_margin_ns) or not 0 <= args.fit_margin_ns < clock_period_ns(args.target_mhz)
            or args.seed < 1):
        parser.error("Margins must be finite/nonnegative, fit margin below one period, seed positive")
    if args.inspect_revision and not args.inspect_project:
        parser.error("--inspect-revision requires --inspect-project")
    if args.inspect_project:
        result = inspect_reports(args.inspect_project.resolve(), args.target_mhz,
                                 args.setup_margin_ns, args.inspect_revision)
        print(json.dumps(result, indent=2))
        return 0 if result["passed"] else 2
    run_root = args.run_root.resolve()
    run_root.mkdir(parents=True, exist_ok=True)
    (MODULE / "build").mkdir(exist_ok=True)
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
    diff = subprocess.run(["git", "diff", "--binary"], cwd=ROOT, text=True, capture_output=True, check=True)
    (run / "changes.patch").write_text(diff.stdout)
    env = dict(os.environ, PYTHON=sys.executable, BSC=args.bsc,
               PYTHONPATH=str(ROOT / "shared/python") + ":" + str(ROOT / "shared/generated/retx/python"))
    verdict = {"scope": "complete production M4-M8 registered-boundary OOC, NOT board I/O sign-off",
               "target_mhz": args.target_mhz, "ideal_period_ns": 1000 / args.target_mhz,
               "period_ns": clock_period_ns(args.target_mhz),
               "requested_setup_margin_ns": args.setup_margin_ns, "fit_margin_ns": args.fit_margin_ns,
               "fit_period_ns": fitter_period_ns(args.target_mhz, args.fit_margin_ns),
               "seed": args.seed, "revision": revision, "logic_fifo_profile": args.logic_fifo_profile,
               "family": args.family, "device": args.device,
               "virtual_port_paths_excluded": True, "internal_paths_excluded": False,
               "board_io_passed": None, "iteration": str(run), "tests": {}}

    def execute(name: str, command: list[str], allowed: tuple[int, ...] = (0,)) -> None:
        print(f"STEP={name}", flush=True)
        with (run / f"{name}.log").open("w") as log:
            result = subprocess.run(command, cwd=MODULE, env=env, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode not in allowed:
            raise RuntimeError(f"{name} failed ({result.returncode}); see {run / (name + '.log')}")

    try:
        execute("automation-unit-tests", [sys.executable, "-m", "unittest", "discover", "-s", "tools", "-p", "test_*.py", "-v"])
        execute("preflight", ["make", "-C", str(ROOT), "preflight", f"PYTHON={sys.executable}"])
        execute("test-error-arbiter", ["make", "test-error-arbiter", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
        if "PASS: 22528 error arbitration combinations checked" not in (run / "test-error-arbiter.log").read_text():
            raise RuntimeError("Exhaustive error arbitration regression did not finish")
        verdict["error_arbitration_combinations_checked"] = 22528
        execute("test-m6-divide", ["make", "-C", str(module_dirs()[6]), "test-divide",
                                  f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
        if "PASS: 2228224 radix4 quotient/remainder cases checked" not in (run / "test-m6-divide.log").read_text():
            raise RuntimeError("Radix4 arithmetic verification did not finish")
        verdict["division_reference_cases_checked"] = 2228224
        execute("test-m8-psn-lifetime", ["make", "-C", str(module_dirs()[8]), "test-psn-lifetime",
                                       f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
        if "PASS: 8388610 consecutive retires preserve queued and late ordered flags" not in (run / "test-m8-psn-lifetime.log").read_text():
            raise RuntimeError("Ordered PSN lifetime regression did not finish")
        verdict["ordered_psn_lifetime_retires_checked"] = 8388610
        execute("production-verilog", ["make", "production-verilog", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
        execute("export-rtl", [sys.executable, "tools/export_quartus.py", "--bsc", args.bsc,
                               "--reference-tools", str(module_dirs()[1] / "tools"),
                               "--bdir", str(MODULE / "build/production/verilog"), "--output", str(run / "rtl"),
                               "--logic-fifo-profile", args.logic_fifo_profile])
        quartus = shutil.which("quartus_sh")
        if quartus is None:
            raise RuntimeError("quartus_sh not found")
        models = [Path(quartus).resolve().parents[1] / "eda/sim_lib/altera_mf.v",
                  Path(quartus).resolve().parents[2] / "ip/altera/subsystems/hssi_ss/example_project/common_f/altera_mf.v"]
        model = next((p for p in models if p.is_file()), None)
        if model is None:
            raise RuntimeError("Cannot locate installed altera_mf.v RAM simulation model")
        sim_rtl = run / "exported-sim"
        shutil.copytree(run / "rtl/rtl", sim_rtl)
        shutil.copy2(model, sim_rtl / "altera_mf.v")
        verdict["altera_mf_model"] = str(model)
        verdict["altera_mf_sha256"] = hashlib.sha256(model.read_bytes()).hexdigest()
        execute("iverilog-check", ["iverilog", "-g2012", "-s", "rx_core_benchmark", "-o", str(run / "check.vvp"),
                                   *map(str, sorted(sim_rtl.glob("*.v")))])
        env.update(RX_RTL_BUNDLE=str(run / "rtl"), RX_RTL_TEST_DIR=str(run / "functional"), RX_RTL_SIM_DIR=str(sim_rtl))
        for simulator in ("verilator", "icarus"):
            env["SIM"] = simulator
            execute(f"test-m4-core-{simulator}", ["make", "-C", str(module_dirs()[4]),
                    "test", "TARGET=core", f"SIM={simulator}", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            m4_xml = module_dirs()[4] / f"build/core/cocotb/{simulator}/results-core-short.xml"
            verdict["tests"][f"m4-core-{simulator}"] = verify_xml(m4_xml, 12)
            shutil.copy2(m4_xml, run / f"test-m4-core-{simulator}.xml")
            execute(f"test-m5-core-{simulator}", ["make", "-C", str(module_dirs()[5]),
                    "test-long", f"SIM={simulator}", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            m5_xml = module_dirs()[5] / f"build/cocotb/{simulator}/results-default-long.xml"
            verdict["tests"][f"m5-core-{simulator}"] = verify_xml(m5_xml, 8)
            shutil.copy2(m5_xml, run / f"test-m5-core-{simulator}.xml")
            execute(f"test-m6-core-{simulator}", ["make", "-C", str(module_dirs()[6]),
                    "test-long", f"SIM={simulator}", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            m6_xml = module_dirs()[6] / f"build/cocotb/{simulator}/results-default-long.xml"
            verdict["tests"][f"m6-core-{simulator}"] = verify_xml(m6_xml, 18)
            shutil.copy2(m6_xml, run / f"test-m6-core-{simulator}.xml")
            execute(f"test-m7-core-{simulator}", ["make", "-C", str(module_dirs()[7]),
                    "test", f"SIM={simulator}", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            m7_xml = module_dirs()[7] / f"build/cocotb/{simulator}/results-default-short.xml"
            verdict["tests"][f"m7-core-{simulator}"] = verify_xml(m7_xml, 26)
            shutil.copy2(m7_xml, run / f"test-m7-core-{simulator}.xml")
            execute(f"test-m8-core-{simulator}", ["make", "-C", str(module_dirs()[8]),
                    "test", f"SIM={simulator}", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            m8_xml = module_dirs()[8] / f"build/cocotb/{simulator}/results-default-short.xml"
            verdict["tests"][f"m8-core-{simulator}"] = verify_xml(m8_xml, 13)
            shutil.copy2(m8_xml, run / f"test-m8-core-{simulator}.xml")
            # The installed Altera functional RAM model is validated with Icarus.
            # Verilator still runs both integration suites using BSC's generic model.
            if simulator == "icarus":
                execute(f"test-exported-{simulator}", [sys.executable, "-m", "openrdma_flow_tb.sim.runner",
                        "--project-root", str(MODULE), "--config", str(MODULE / "tools/bundle_sim_config.py"),
                        "--target", "rx_rtl", "--suite", "short"])
                xml = run / f"functional/{simulator}/results-rx_rtl-short.xml"
                verdict["tests"][f"exported-{simulator}"] = verify_xml(xml, 5)
                shutil.copy2(xml, run / f"test-exported-{simulator}.xml")
            execute(f"test-integration-{simulator}", ["make", "test", f"SIM={simulator}",
                    f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            for target, count in (("rx_top", 5), ("tx_rx_loopback", 1)):
                xml = MODULE / f"build/{target}/cocotb/{simulator}/results-{target}-short.xml"
                verdict["tests"][f"{target}-{simulator}"] = verify_xml(xml, count)
                shutil.copy2(xml, run / f"test-{target}-{simulator}.xml")
        project = run / "project"
        execute("quartus-compile", ["quartus_sh", "-t", str(MODULE / "tools/quartus_project.tcl"),
                                   str(run / "rtl"), str(project), args.family, args.device, "compile",
                                   f"{args.target_mhz:g}", str(args.seed), f"{args.fit_margin_ns:g}"])
        execute("timing-report", ["quartus_sta", "-t", str(MODULE / "tools/report_timing.tcl"),
                                  str(project / revision), f"{args.target_mhz:g}"], allowed=(0, 2))
        verdict.update(inspect_reports(project, args.target_mhz, args.setup_margin_ns))
        if sources() != initial:
            raise RuntimeError("Sources changed during iteration; timing result is stale")
        verdict["state"] = ("passed" if verdict["passed"] else
                            "design_rule_failed" if verdict["timing_passed"] else "timing_failed")
    except Exception as error:
        verdict.update(passed=False, state="flow_failed", error=str(error))
    (run / "result.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(json.dumps({k: verdict.get(k) for k in ("state", "iteration", "problems", "error")}), flush=True)
    return 0 if verdict["passed"] else (2 if verdict["state"] in {"timing_failed", "design_rule_failed"} else 1)


if __name__ == "__main__":
    sys.exit(main())
