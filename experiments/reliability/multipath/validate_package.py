#!/usr/bin/env python3
"""Fail-closed independent validation of one completed E2-MP routed64 package."""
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
from scoped_provenance import require_scoped_match  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def validate_package(run_dir: Path) -> dict:
    run_dir = run_dir.resolve()
    manifest = read_json(run_dir / "manifest.json")
    require(manifest.get("status") == "PASS" and manifest.get("evidence_level") == "network-only",
            "manifest is not a PASS network-only run")
    require(manifest.get("experiment_id") == "E2" and manifest.get("case_id", "").startswith("E2-MP"),
            "E2-MP must be indexed under E2")
    require(manifest.get("measurement", {}).get("sustained_rtl_goodput_claimed") is False,
            "manifest falsely claims sustained RTL goodput")
    require(manifest.get("measurement", {}).get("rtl_receiver_connected") is False,
            "manifest falsely claims RTL RX connection")
    export_evidence = read_json(run_dir / "export/evidence.json")
    scoped = export_evidence["scoped_source"]
    scoped_gate = require_scoped_match(scoped, ROOT)
    source = read_json(run_dir / "source-manifest.json")
    harness = manifest.get("harness", {})
    require(bool(harness.get("files")), "manifest lacks harness fingerprints")
    for name, expected in harness["files"].items():
        path = Path(name)
        require(path.is_file() and sha256_file(path) == expected, f"harness fingerprint mismatch: {name}")
    artifacts = manifest.get("artifacts_sha256", {})
    require("config.json" in artifacts and "source-manifest.json" in artifacts,
            "manifest lacks config/source artifacts")
    require(bool(manifest.get("artifacts")), "manifest lacks E5 artifact entries")
    for name, expected in artifacts.items():
        path = run_dir / name
        require(path.is_file() and sha256_file(path) == expected, f"artifact fingerprint mismatch: {name}")
    external = manifest.get("external_artifacts_sha256", {})
    for name, item in external.items():
        path = Path(item["source_path"])
        require(path.is_file() and sha256_file(path) == item["sha256"],
                f"external artifact fingerprint mismatch: {name}")
    export = run_dir / "export"
    frames, routes = export / "frames.tsv", export / "routes.tsv"
    cases = {}
    for run in (1, 2, 3):
        for label, copies in (("uncongested", 1), ("congested_dut_ecn", 50),
                              ("congested_synthetic_ect", 50)):
            name = f"{label}-run{run}"
            cases[name] = check_case(run_dir / "baseline" / name, frames, routes, copies=copies)
    name = "congested_synthetic_ect-100copies"
    cases[name] = check_case(run_dir / "sustained_trace" / name, frames, routes, copies=100)
    require(len(cases) == 10, "expected nine baseline cases and one sustained trace case")
    sustained = cases[name]["totals"]
    require(sustained["sent"] == 6400, "sustained trace case did not offer 100 x 64 packets")
    return {"status": "PASS", "scope": "independent_E2_MP_package_validation",
            "active_source_sha256": source_state()["source_sha256"], "case_count": len(cases),
            "scoped_provenance_gate": scoped_gate,
            "cases": cases,
            "sustained_trace_scope": "NETWORK_ONLY_TRACE_REPETITION_NOT_SUSTAINED_RTL_GOODPUT",
            "unsupported_claims": manifest.get("unsupported_claims", [])}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = validate_package(args.run_dir)
    except Exception as exc:
        result = {"status": "FAIL", "errors": [str(exc)]}
    if args.output:
        write_json(args.output, result)
    print(json.dumps({"status": result["status"], "errors": result.get("errors", []),
                      "output": str(args.output) if args.output else None}, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
