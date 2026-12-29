#!/usr/bin/env python3
"""Copy a tested routed RX snapshot and re-sign it at an explicit real clock."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import uuid

import timing_iteration as timing


def prepare_snapshot(reference: Path, destination: Path, target_mhz: float) -> dict:
    timing.revision_name(target_mhz)
    reference = reference.resolve()
    destination = destination.resolve()
    if destination.is_relative_to(reference):
        raise ValueError("A copied snapshot must be outside its reference directory")
    original = json.loads((reference / "result.json").read_text())
    revision = timing.report_revision(target_mhz, original["revision"])
    if original["state"] not in {"passed", "timing_failed", "design_rule_failed"} or not original["tests"]:
        raise RuntimeError("Reference must have completed functional gates, routing, and STA")
    timing.inspect_reports(reference / "project", original["target_mhz"], compiled_revision=revision)
    manifest = json.loads((reference / "rtl/manifest.json").read_text())
    for name, expected in manifest["sha256"].items():
        if hashlib.sha256((reference / "rtl/rtl" / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError(f"Reference RTL changed: {name}")
    # copytree refuses an existing destination; failed and passing evidence is
    # never overwritten, and the original routed database remains untouched.
    shutil.copytree(reference, destination)
    parent_result = destination / "parent_result.json"
    if parent_result.exists():
        parent_result = destination / f"parent_result_{uuid.uuid4().hex[:8]}.json"
    (destination / "result.json").rename(parent_result)
    project = destination / "project"
    parent_reports = project / "parent_timing_reports"
    if parent_reports.exists():
        parent_reports = project / f"parent_timing_reports_{uuid.uuid4().hex[:8]}"
    (project / "timing_reports").rename(parent_reports)
    (project / f"{revision}.sdc").write_text(timing.timing_sdc(target_mhz))
    qsf = project / f"{revision}.qsf"
    contents, count = re.subn(r"(?m)^set_global_assignment -name QIP_FILE .+$",
                             "set_global_assignment -name QIP_FILE ../rtl/rx.qip", qsf.read_text())
    if count != 1:
        raise RuntimeError("Expected exactly one RTL bundle assignment")
    qsf.write_text(contents)
    config = project / "timing_config.json"
    settings = json.loads(config.read_text())
    settings.setdefault("physical_fit_target_mhz", settings["target_mhz"])
    settings.update(target_mhz=target_mhz, period_ns=timing.clock_period_ns(target_mhz),
                    routed_snapshot_resigned=True)
    config.write_text(json.dumps(settings, indent=2) + "\n")
    provenance = {
        "parent": str(reference), "compiled_revision": revision,
        "parent_target_mhz": original["target_mhz"], "target_mhz": target_mhz,
        "parent_result_sha256": hashlib.sha256((reference / "result.json").read_bytes()).hexdigest(),
        "physical_netlist_refitted": False, "rtl_sha256": manifest["sha256"],
        "functional_evidence_source": str(reference),
        "scope": "Same routed netlist; fresh real-clock STA; NOT board I/O signoff",
    }
    (destination / "resign_provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    return original


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--target-mhz", required=True, type=float)
    parser.add_argument("--run-root", type=Path, default=timing.MODULE / "build/timing-iterations")
    args = parser.parse_args()
    timing.revision_name(args.target_mhz)
    args.run_root.mkdir(parents=True, exist_ok=True)
    run = args.run_root.resolve() / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-resign-" + uuid.uuid4().hex[:6])
    original = prepare_snapshot(args.reference, run, args.target_mhz)
    revision = original["revision"]
    project = run / "project"
    print(f"RESIGN_DIR={run}", flush=True)
    result = dict(original)
    result.update(target_mhz=args.target_mhz, period_ns=timing.clock_period_ns(args.target_mhz),
                  ideal_period_ns=1000 / args.target_mhz, iteration=str(run),
                  physical_fit_target_mhz=json.loads((project / "timing_config.json").read_text())["physical_fit_target_mhz"],
                  resign_provenance=json.loads((run / "resign_provenance.json").read_text()))
    try:
        for name, command, allowed in (
            ("resign-sta", ["quartus_sh", "-t", str(timing.MODULE / "tools/resign_sta.tcl"), str(project / revision)], (0,)),
            ("resign-report", ["quartus_sta", "-t", str(timing.MODULE / "tools/report_timing.tcl"),
                               str(project / revision), str(args.target_mhz)], (0, 2)),
        ):
            with (run / f"{name}.log").open("w") as log:
                completed = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
            if completed.returncode not in allowed:
                raise RuntimeError(f"{name} failed ({completed.returncode}); see {run / (name + '.log')}")
        result.update(timing.inspect_reports(project, args.target_mhz, compiled_revision=revision))
        result["state"] = ("passed" if result["passed"] else
                           "design_rule_failed" if result["timing_passed"] else "timing_failed")
    except Exception as error:
        result.update(passed=False, state="flow_failed", error=str(error))
    (run / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result.get(k) for k in (
        "state", "target_mhz", "worst_setup_slack_ns", "worst_hold_slack_ns", "problems", "error")}), flush=True)
    return 0 if result["passed"] else 2 if result["state"] != "flow_failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
