#!/usr/bin/env python3
"""Independent fail-closed validator for preserved E2-MP fault packages.

Reads raw TSV/config only; never executes the network binary. Recomputes all
cases, checks saved summaries/validation, artifact and harness hashes, and the
recorded extension provenance gate.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "shared/python"), str(HERE)]
from checker import check_case  # noqa: E402
from openrdma_flow_tb.evidence import read_json, sha256_file, write_json  # noqa: E402
from openrdma_flow_tb.provenance import source_state  # noqa: E402
from scoped_provenance import (  # noqa: E402
    require_recorded_extension_match, require_recorded_successor_match,
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def cross_check_saved_validation(saved: dict, recomputed: dict) -> None:
    require(saved.get("status") == "PASS", "saved validation is not PASS")
    require(saved.get("case_count") == len(recomputed) == 12,
            "saved validation must contain exactly 12 cases")
    require(set(saved.get("cases", {})) == set(recomputed), "saved case names differ from config matrix")
    for name, fresh in recomputed.items():
        old = saved["cases"][name]
        require(old.get("report") == fresh["report"], f"{name}: saved report differs from raw TSV")
        require(old.get("independent_metrics") == fresh["independent_metrics"],
                f"{name}: saved independent metrics differ from recomputation")
        require(old.get("contract") == fresh["contract"], f"{name}: saved fault contract differs from config")
        require(old.get("control") == fresh["control"] and old.get("seed_run") == fresh["seed_run"],
                f"{name}: saved control/seed differs from config")


def validate_fault_package(run_dir: Path) -> dict:
    run_dir = run_dir.resolve()
    manifest = read_json(run_dir / "manifest.json")
    config = read_json(run_dir / "config.json")
    require(manifest.get("status") == "PASS" and manifest.get("evidence_level") == "network-only",
            "manifest is not a PASS network-only fault run")
    require(manifest.get("experiment_id") == "E2" and
            manifest.get("case_id") in {"E2-MP-faults", "E2-MP-faults-successor"},
            "not an E2-MP fault package")
    successor = manifest.get("case_id") == "E2-MP-faults-successor"
    require(manifest.get("sustained_rtl_goodput_claimed") is False and
            manifest.get("rtl_receiver_connected") is False, "false RTL claim in manifest")
    require(config.get("network_scope") == "network_only", "config is not network-only")
    require(config.get("case_id") == manifest.get("case_id"), "config case mismatch")

    listed = manifest.get("artifacts")
    require(isinstance(listed, list) and listed, "manifest lacks E5 artifact entries")
    seen = set()
    for item in listed:
        relative = Path(item.get("path", ""))
        require(not relative.is_absolute() and ".." not in relative.parts,
                f"artifact path escapes run directory: {relative}")
        require(str(relative) not in seen, f"duplicate artifact entry: {relative}")
        seen.add(str(relative))
        path = run_dir / relative
        require(path.is_file(), f"missing artifact: {relative}")
        require(sha256_file(path) == item.get("sha256"), f"artifact hash mismatch: {relative}")
        require(path.stat().st_size == item.get("bytes"), f"artifact size mismatch: {relative}")
    for required in ("config.json", "source-manifest.json", "events.jsonl",
                     "export/frames.tsv", "export/routes.tsv", "export/evidence.json", "routed64_faults"):
        require(required in seen, f"manifest missing required artifact: {required}")

    harness = manifest.get("harness", {})
    require(bool(harness.get("files")), "manifest lacks harness fingerprints")
    for name, expected in harness["files"].items():
        path = Path(name)
        require(path.is_file() and sha256_file(path) == expected, f"harness fingerprint mismatch: {name}")

    export = read_json(run_dir / "export/evidence.json")
    require(export.get("frame_count") == 64, "export is not the 64-frame RTL trace")
    gate_function = require_recorded_successor_match if successor else require_recorded_extension_match
    gate = gate_function(export["scoped_source"], ROOT)
    saved_gate = manifest.get("scoped_provenance_gate", {})
    require(saved_gate.get("scope") == gate["scope"] and
            saved_gate.get("production_source_sha256_current") == gate["production_source_sha256_current"],
            "saved provenance gate differs from independent recomputation")

    params = config.get("parameters", {})
    require(set(params) == {"no_fault", "single_loss", "burst_loss", "path_skew"},
            "config control set changed")
    expected_controls = {"no_fault": {}, "single_loss": {"lossPacket": 7},
                         "burst_loss": {"lossBurstStart": 8, "lossBurstCount": 4},
                         "path_skew": {"pathSkewNs": 200}}
    require(params == expected_controls, "fault parameters differ from the validated matrix")
    frames, routes = run_dir / "export/frames.tsv", run_dir / "export/routes.tsv"
    recomputed = {}
    for seed_run in (1, 2, 3):
        for control in ("no_fault", "single_loss", "burst_loss", "path_skew"):
            name = f"{control}-run{seed_run}"
            values = params[control]
            contract = {"loss_packet": values.get("lossPacket", -1),
                        "loss_burst_start": values.get("lossBurstStart", -1),
                        "loss_burst_count": values.get("lossBurstCount", 0),
                        "path_skew_ns": values.get("pathSkewNs", 0), "period_ps": 2000000}
            prefix = run_dir / "cases" / name
            report = read_json(prefix.with_suffix(".json"))
            metrics = check_case(prefix, frames, routes, copies=1, fault_contract=contract)
            expected_faults = {"no_fault": 0, "single_loss": 1, "burst_loss": 4, "path_skew": 0}[control]
            require(metrics["totals"]["fault_dropped_packets"] == expected_faults,
                    f"{name}: injected fault count mismatch")
            require(metrics["totals"]["dropped_packets"] == 0, f"{name}: unexpected RED drop")
            require(metrics["totals"]["delivered_packets"] == 64 - expected_faults,
                    f"{name}: delivered count mismatch")
            if control == "path_skew":
                require(metrics["delivery_order"]["inversion_pairs"] == 63 and
                        metrics["planned_send_order"]["send_time_inversion_pairs"] == 42,
                        f"{name}: skew/reorder result changed")
            recomputed[name] = {"control": control, "seed_run": seed_run, "contract": contract,
                                "report": report, "independent_metrics": metrics}
    saved = read_json(run_dir / "validation.json")
    cross_check_saved_validation(saved, recomputed)
    return {"status": "PASS", "scope": "independent_E2_MP_fault_package_validation",
            "checker_mode": "raw_TSV_recompute_no_network_execution", "case_count": 12,
            "active_source_sha256": source_state()["source_sha256"],
            "scoped_provenance_gate": gate, "cases": recomputed,
            "saved_validation_cross_checked": True,
            "unsupported_claims": config.get("limitations", [])}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = validate_fault_package(args.run_dir)
    except Exception as exc:
        result = {"status": "FAIL", "errors": [str(exc)]}
    if args.output:
        write_json(args.output, result)
    print(json.dumps({"status": result["status"], "errors": result.get("errors", []),
                      "output": str(args.output) if args.output else None}, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
