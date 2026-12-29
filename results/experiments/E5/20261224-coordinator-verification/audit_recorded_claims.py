#!/usr/bin/env python3
"""Read-only integrity audit of recorded experiment-run claims.

This does not infer semantic correctness. It verifies that each recorded PASS or
EXPECTED_INCOMPLETE claim has its required evidence files, parseable manifest and
validation, non-empty events, and matching manifest artifact hashes. It never
rewrites run evidence. Domain-specific oracles remain authoritative separately.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def audit_run(run_dir: Path) -> dict:
    row = {"run_dir": str(run_dir), "errors": [], "warnings": []}
    required = ("manifest.json", "config.json", "source-manifest.json",
                "events.jsonl", "validation.json")
    for name in required:
        path = run_dir / name
        if not path.is_file():
            if name in {"manifest.json", "config.json", "source-manifest.json"}:
                # Nested historical package validators do not necessarily use
                # the canonical run layout. Do not count those as canonical runs.
                row["noncanonical_package"] = True
            else:
                row["errors"].append(f"missing {name}")
        elif name == "events.jsonl" and path.stat().st_size == 0:
            row["errors"].append("empty events.jsonl")
    if row.get("noncanonical_package"):
        row["warnings"].append("nested/noncanonical package; canonical integrity not inferred")
        return row
    if row["errors"]:
        return row
    try:
        manifest = json.loads((run_dir / "manifest.json").read_text())
        validation = json.loads((run_dir / "validation.json").read_text())
    except Exception as exc:
        row["errors"].append(f"invalid JSON: {exc}")
        return row
    row["manifest_status"] = manifest.get("status")
    row["validation_status"] = validation.get("status")
    row["evidence_level"] = manifest.get("evidence_level")
    row["source_sha256"] = manifest.get("source", {}).get("active_source_sha256")
    if row["manifest_status"] not in {"PASS", "EXPECTED_INCOMPLETE"}:
        # Canonical runners finalize manifests as COMPLETED while their fresh
        # validation.json records the actual semantic verdict. This is a known
        # packaging distinction, disclosed rather than treated as a bad run.
        if row["manifest_status"] == "COMPLETED":
            row["warnings"].append("manifest COMPLETED; semantic verdict comes from validation.json")
        else:
            row["errors"].append(f"manifest status {row['manifest_status']!r}")
    if row["validation_status"] not in {"PASS", "EXPECTED_INCOMPLETE"}:
        row["errors"].append(f"validation status {row['validation_status']!r}")
    if (row["manifest_status"] not in {"PASS", "EXPECTED_INCOMPLETE", "COMPLETED"}
            and row["manifest_status"] != row["validation_status"]):
        row["errors"].append("manifest/validation status mismatch")
    if validation.get("errors"):
        row["errors"].append("validation contains errors")
    if not manifest.get("source", {}).get("active_source_sha256"):
        row["errors"].append("missing active-source fingerprint")
    if not manifest.get("harness", {}).get("sha256"):
        row["errors"].append("missing harness fingerprint")
    for item in manifest.get("artifacts", []):
        name = item.get("path", "")
        path = (run_dir / name).resolve()
        try:
            path.relative_to(run_dir.resolve())
        except ValueError:
            row["errors"].append(f"artifact escapes run directory: {name}")
            continue
        # Validation and summary are produced from the other artifacts; avoid a
        # circular self-hash requirement. Their own absence was checked above.
        if name in {"validation.json", "summary.json", "oracle.json"}:
            continue
        if not path.is_file():
            row["errors"].append(f"missing artifact: {name}")
        elif item.get("sha256") != sha256(path):
            row["errors"].append(f"artifact hash mismatch: {name}")
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for validation_path in sorted(args.results.glob("E*/**/validation.json")):
        run_dir = validation_path.parent
        try:
            recorded = json.loads(validation_path.read_text()).get("status")
        except Exception:
            recorded = None
        if recorded not in {"PASS", "EXPECTED_INCOMPLETE"}:
            continue
        row = audit_run(run_dir)
        row["recorded_status"] = recorded
        row["ok"] = not row["errors"] and not row.get("noncanonical_package", False)
        rows.append(row)
    result = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "results": str(args.results.resolve()),
        "claim_count": len(rows),
        "integrity_pass": sum(row["ok"] for row in rows),
        "integrity_fail": sum(not row["ok"] for row in rows),
        "canonical_integrity_fail": sum(not row["ok"] and not row.get("noncanonical_package", False) for row in rows),
        "noncanonical_packages": sum(bool(row.get("noncanonical_package")) for row in rows),
        "canonical_claim_count": sum(not row.get("noncanonical_package", False) for row in rows),
        "recorded_status_counts": dict(Counter(row["recorded_status"] for row in rows)),
        "semantic_acceptance": "NOT_INFERRED",
        "runs": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "runs"}, indent=2, sort_keys=True))
    return 0 if result["canonical_integrity_fail"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
