#!/usr/bin/env python3
"""One TX OOC iteration: 0 pass, 2 timing/design-rule failure, 1 flow failure."""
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
    for base in [MODULE, ROOT / "shared", *(module_dirs()[n] for n in range(0, 4))]:
        paths.extend(p for p in base.rglob("*") if p.is_file()
                     and not {"build", "__pycache__"}.intersection(p.relative_to(base).parts)
                     # Retx-only TB helpers are not imported by TX tests/export/preflight.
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
    return f"tx_core_{target_mhz:g}mhz".replace(".", "p")


def clock_period_ns(target_mhz: float = 400) -> float:
    revision_name(target_mhz)
    # Quartus timing-netlist resolution is 1 ps. Round down, never relax target.
    return math.floor(1_000_000 / target_mhz + 1e-9) / 1000


def fitter_period_ns(target_mhz: float, margin_ns: float) -> float:
    return math.floor((clock_period_ns(target_mhz) - margin_ns) * 1000 + 1e-9) / 1000


def timing_sdc(target_mhz: float = 400) -> str:
    revision_name(target_mhz)
    text = (MODULE / "quartus/tx_core_400mhz.sdc").read_text()
    if target_mhz != 400:
        text = text.replace("create_clock -name tx_clk -period 2.500",
                            f"create_clock -name tx_clk -period {clock_period_ns(target_mhz):.3f}")
    return text


def inspect_design_assistant(project: Path, target_mhz: float = 400, *, fullchain=False) -> dict:
    revision = ("full_chain_200mhz" if fullchain else revision_name(target_mhz))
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
                    setup_margin_goal_ns: float = 0, *, fullchain=False) -> dict:
    if fullchain and target_mhz != 200:
        raise ValueError("Full chain requires 5 ns")
    revision = "full_chain_200mhz" if fullchain else revision_name(target_mhz)
    if not math.isfinite(setup_margin_goal_ns) or setup_margin_goal_ns < 0:
        raise ValueError("Setup margin goal must be finite and nonnegative")
    sdc = (project / f"{revision}.sdc").read_text()
    # Require the exact reviewed constraint file, not just plausible exceptions.
    if sdc != timing_sdc(target_mhz):
        raise RuntimeError("Project SDC differs from reviewed TX constraints")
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
        match = re.search(r"^;\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*tx_clk\s*;", text, re.M)
        if not match:
            raise RuntimeError(f"Missing tx_clk Fmax at corner {corner}")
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
    required = {f"m{i}" for i in range(12 if fullchain else 4)} | {"boundary"}
    if fullchain:
        required.update({"compactor", "replay"})
    if not required.union({"all_internal", "core_internal"}) <= inventory.keys():
        raise RuntimeError("Incomplete production register inventory")
    if any(inventory[name] <= 0 for name in required):
        raise RuntimeError("A production module has no retained registers")
    if inventory["all_internal"] <= inventory["core_internal"]:
        raise RuntimeError("Registered external boundary is missing")
    fit_summary = (project / f"output_files/{revision}.fit.summary").read_text()
    if "Fitter Status : Successful" not in fit_summary:
        raise RuntimeError("Fitter did not complete")
    timing_passed = not problems
    design_assistant = inspect_design_assistant(project, target_mhz, fullchain=fullchain)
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--bsc", default=os.getenv("BSC", "bsc"))
    parser.add_argument("--run-root", type=Path, default=MODULE / "build/timing-iterations")
    parser.add_argument("--inspect-project", type=Path)
    parser.add_argument("--target-mhz", type=float, default=400)
    parser.add_argument("--setup-margin-ns", type=float, default=0,
                        help="Desired setup headroom; reported separately from frequency pass")
    parser.add_argument("--fit-margin-ns", type=float, default=0,
                        help="Tighten the fitter period only, then sign off at target-mhz")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    revision = revision_name(args.target_mhz)
    if (not math.isfinite(args.setup_margin_ns) or args.setup_margin_ns < 0
            or not math.isfinite(args.fit_margin_ns) or not 0 <= args.fit_margin_ns < clock_period_ns(args.target_mhz)
            or args.seed < 1):
        parser.error("Margins must be finite/nonnegative, fit margin below one period, seed positive")
    if args.inspect_project:
        result = inspect_reports(args.inspect_project.resolve(), args.target_mhz, args.setup_margin_ns)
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
    verdict = {"scope": "complete production M0-M3 registered-boundary OOC, NOT board I/O sign-off",
               "target_mhz": args.target_mhz, "ideal_period_ns": 1000 / args.target_mhz,
               "period_ns": clock_period_ns(args.target_mhz),
               "requested_setup_margin_ns": args.setup_margin_ns, "fit_margin_ns": args.fit_margin_ns,
               "fit_period_ns": fitter_period_ns(args.target_mhz, args.fit_margin_ns),
               "seed": args.seed, "revision": revision,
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
        # Module short suites cover configurations and experimental MRC paths as
        # well as the full-chain integration tests below.
        for number, target, count, build in ((0, "default", 11, "build"),
                                             (0, "decoder", 2, "build/decoder"),
                                             (0, "doorbell", 2, "build/doorbell"),
                                             (1, "dma", 14, "build/dma"),
                                             (1, "compactor", 3, "build/compactor"),
                                             (2, "default", 9, "build"),
                                             (3, "default", 25, "build")):
            directory = module_dirs()[number]
            command = ["make", "-C", str(directory), "run", "SIM=icarus", "SUITE=short",
                       f"SIM_TARGET={target}", f"PYTHON={sys.executable}", f"BSC={args.bsc}"]
            if target != "default":
                command.append(f"TARGET={target}")
            execute(f"test-m{number}-{target}", command)
            xml = directory / f"{build}/cocotb/icarus/results-{target}-short.xml"
            verdict["tests"][f"m{number}-{target}"] = verify_xml(xml, count)
            shutil.copy2(xml, run / f"test-m{number}-{target}.xml")
        execute("production-verilog", ["make", "production-verilog", f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
        execute("export-rtl", [sys.executable, "tools/export_quartus.py", "--bsc", args.bsc,
                               "--reference-tools", str(module_dirs()[1] / "tools"),
                               "--bdir", str(MODULE / "build/production/verilog"), "--output", str(run / "rtl")])
        manifest = json.loads((run / "rtl/manifest.json").read_text())
        verdict["export_profile"] = manifest["export_profile"]
        verdict["bram2_contract"] = manifest["bram2_contract"]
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
        execute("iverilog-check", ["iverilog", "-g2012", "-s", "tx_core_benchmark", "-o", str(run / "check.vvp"),
                                   *map(str, sorted(sim_rtl.glob("*.v")))])
        env.update(TX_RTL_BUNDLE=str(run / "rtl"), TX_RTL_TEST_DIR=str(run / "functional"), TX_RTL_SIM_DIR=str(sim_rtl))
        for simulator in ("verilator", "icarus"):
            env["SIM"] = simulator
            execute(f"test-integration-{simulator}", ["make", "test", f"SIM={simulator}",
                    f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            for target, count in (("integration", 5), ("m0chain", 7), ("m0doorbellchain", 1),
                                  ("m0mrcchain", 1), ("m0mrc64chain", 8)):
                xml = MODULE / f"build/{target}/cocotb/{simulator}/results-{target}-short.xml"
                verdict["tests"][f"{target}-{simulator}"] = verify_xml(xml, count)
                shutil.copy2(xml, run / f"test-{target}-{simulator}.xml")
            execute(f"test-production-{simulator}", ["make", "test-production", f"SIM={simulator}",
                    f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
            xml = MODULE / f"build/production/cocotb/{simulator}/results-production-short.xml"
            verdict["tests"][f"production-{simulator}"] = verify_xml(xml, 3)
            shutil.copy2(xml, run / f"test-production-{simulator}.xml")
            if simulator == "icarus":
                env["TX_BRAM2_MONITOR"] = "1"
                execute(f"test-exported-{simulator}", [sys.executable, "-m", "openrdma_flow_tb.sim.runner",
                        "--project-root", str(MODULE), "--config", str(MODULE / "tools/bundle_sim_config.py"),
                        "--target", "tx_rtl", "--suite", "short"])
                xml = run / f"functional/{simulator}/results-tx_rtl-short.xml"
                verdict["tests"][f"exported-{simulator}"] = verify_xml(xml, 3)
                shutil.copy2(xml, run / f"test-exported-{simulator}.xml")
                if (run / f"test-exported-{simulator}.log").read_text().count("BRAM2_CONTRACT_VERIFIED") != 2:
                    raise RuntimeError("Missing exact-bundle BRAM2 contract monitor evidence")
                verdict["bram2_contract_checked"] = True
                env.pop("TX_BRAM2_MONITOR")
        execute("test-negative", ["make", "test-negative", "TARGET=integration", "SIM=icarus",
                                f"PYTHON={sys.executable}", f"BSC={args.bsc}"])
        verdict["negative_cases_passed"] = 4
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
