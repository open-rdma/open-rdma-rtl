#!/usr/bin/env python3
"""Recompute the coordinator's final technical gate from saved artifacts.

This verifies regression evidence integrity and production-source preservation.
It deliberately does not turn the experiment acceptance inventory into PASS:
semantic acceptance remains a review of each experiment report and its blockers.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

PRODUCTION_SCOPES = (
    "m0_doorbell_analysis/", "m1_dma_engine/", "m2_packet_assembly/",
    "m3_mrc_tx_scheduler/", "m4_rx_packet_buffer/", "m5_rx_packet_parser/",
    "m6_rx_rq_bitmap/", "m7_rx_dma_placement/", "m8_rx_ordered_queue/",
    "m9_retx_state_manager/", "m10_retx_report_engine/",
    "m11_retx_retry_engine/", "integrations/", "shared/bsv/",
    "shared/generated/", "shared/make/", "retx_runtime/",
)
SUMMARY_RE = re.compile(r"TESTS=(\d+) PASS=(\d+) FAIL=(\d+) SKIP=(\d+)")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text())


def exitcode(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--audit-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    audit = args.audit_dir.resolve()
    logs = audit / "logs"
    errors: list[str] = []
    checks: dict[str, object] = {}

    preflight_rc = exitcode(logs / "preflight.exitcode")
    checks["preflight"] = {"exit_code": preflight_rc,
                           "log_sha256": sha256(logs / "preflight.log")}
    if preflight_rc != 0:
        errors.append("preflight exit code is not zero")

    import_rc = exitcode(logs / "check-imports.exitcode")
    checks["import_origins"] = {
        "exit_code": import_rc,
        "log_sha256": sha256(logs / "check-imports.log"),
    }
    if import_rc != 0:
        errors.append("canonical import-origin gate failed")

    schema_audit = read_json(audit / "manifest-schema-audit.json")
    checks["manifest_schema"] = {
        "canonical_manifests": schema_audit.get("canonical_manifests"),
        "schema_failures": schema_audit.get("schema_failures"),
    }
    if schema_audit.get("schema_failures") != 0:
        errors.append("canonical manifest schema audit failed")

    shared_rc = exitcode(logs / "shared-tool-tests.exitcode")
    shared_text = (logs / "shared-tool-tests.log").read_text(errors="replace")
    match = re.search(r"Ran (\d+) tests", shared_text)
    shared_tests = int(match.group(1)) if match else 0
    checks["shared_tool_tests"] = {
        "exit_code": shared_rc, "tests": shared_tests,
        "ok_marker": bool(re.search(r"^OK$", shared_text, re.MULTILINE)),
        "log_sha256": sha256(logs / "shared-tool-tests.log"),
    }
    if shared_rc != 0 or not shared_tests or not checks["shared_tool_tests"]["ok_marker"]:
        errors.append("shared evidence-tooling tests did not pass")

    negative_rc = exitcode(logs / "test-negative.exitcode")
    negative_text = (logs / "test-negative.log").read_text(errors="replace")
    negative_suites = [int(value) for value in re.findall(
        r"全部 (\d+) 个 expected-fatal 用例通过", negative_text)]
    negative_cases = re.findall(r"^通过 [^\n]+:", negative_text, re.MULTILINE)
    checks["negative_suite"] = {
        "exit_code": negative_rc, "suite_counts": negative_suites,
        "case_marker_count": len(negative_cases),
        "log_sha256": sha256(logs / "test-negative.log"),
    }
    if (negative_rc != 0 or len(negative_suites) != 4
            or sum(negative_suites) != 32 or len(negative_cases) != 32):
        errors.append("negative suite is incomplete or failed")

    all_rc = exitcode(logs / "test-all.exitcode")
    if all_rc is None:
        errors.append("test-all has no terminal exit code")
        checks["test_all"] = {"exit_code": None, "complete": False}
    else:
        all_text = (logs / "test-all.log").read_text(errors="replace")
        rows = [tuple(map(int, values)) for values in SUMMARY_RE.findall(all_text)]
        totals = [sum(row[index] for row in rows) for index in range(4)]
        checks["test_all"] = {
            "exit_code": all_rc, "suite_summary_count": len(rows),
            "tests": totals[0], "pass": totals[1], "fail": totals[2],
            "skip": totals[3], "log_sha256": sha256(logs / "test-all.log"),
        }
        if all_rc != 0 or not rows or totals[2] != 0:
            errors.append("test-all failed or has no complete suite summaries")

    baseline = read_json(root / "results/experiments/_baseline/"
                         "20261222-pre-experiment/source-manifest.json")["files"]
    scoped = {name: digest for name, digest in baseline.items()
              if name.startswith(PRODUCTION_SCOPES)}
    changed = []
    missing = []
    for name, digest in sorted(scoped.items()):
        path = root / name
        if not path.is_file():
            missing.append(name)
        elif sha256(path) != digest:
            changed.append(name)
    checks["production_preservation"] = {
        "baseline_files": len(scoped), "changed_files": changed,
        "missing_files": missing,
        "byte_identical": not changed and not missing,
    }
    if changed or missing:
        errors.append("production source differs from the pre-experiment baseline")

    claims_path = audit / "recorded-claims-integrity.json"
    claims = read_json(claims_path)
    checks["recorded_claims_integrity"] = {
        key: claims.get(key) for key in (
            "claim_count", "canonical_claim_count", "canonical_integrity_fail",
            "noncanonical_packages", "semantic_acceptance")
    }
    if claims.get("canonical_integrity_fail") != 0:
        errors.append("canonical recorded-claim integrity check failed")

    inventory_path = root / "results/experiments/acceptance-inventory.json"
    if inventory_path.is_file():
        inventory = read_json(inventory_path)
        checks["acceptance_inventory"] = {
            "complete": inventory.get("complete"),
            "reason": inventory.get("reason"),
        }
    else:
        checks["acceptance_inventory"] = {"complete": None,
                                          "reason": "inventory not generated"}
        errors.append("acceptance inventory is missing")

    result = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "root": str(root),
        "technical_gate_pass": not errors,
        "errors": errors,
        "checks": checks,
        "experiment_acceptance_complete": False,
        "boundary": ("A passing technical gate means regressions and evidence integrity "
                     "are consistent. It does not close experiment-specific BLOCKED "
                     "items or establish physical performance/board signoff."),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
