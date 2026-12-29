#!/usr/bin/env python3
"""Aggregate only independently validated E2 runs and export raw lifecycle CSV."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from openrdma_flow_tb.evidence import read_json, read_jsonl, write_json
from checker import oracle_run

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results/experiments/E2"


def validated_runs():
    for path in sorted(RESULTS.glob("*/validation.json")):
        run_dir = path.parent
        validation = read_json(path)
        if validation.get("status") not in {"PASS", "EXPECTED_INCOMPLETE"}:
            continue
        # Recompute from raw events and archived fingerprints on every
        # aggregation.  A stale/forged validation.json cannot admit a row.
        try:
            fresh = oracle_run(run_dir, check_active_source=True, write_oracle=False)
        except Exception:
            continue
        if fresh.get("status") not in {"PASS", "EXPECTED_INCOMPLETE"}:
            continue
        if validation.get("status") != fresh.get("status"):
            continue
        yield run_dir, read_json(run_dir / "manifest.json"), fresh


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=RESULTS)
    args = parser.parse_args()
    rows = []
    ledger = []
    for run_dir, manifest, oracle in validated_runs():
        cfg = manifest["parameters"]
        rows.append({
            "run_id": manifest["run_id"], "case_id": manifest["case_id"],
            "status": oracle["status"], "evidence_level": manifest["evidence_level"],
            "messages": oracle["accepted_messages"], "completed": oracle["completed_messages"],
            "payload_sizes": ";".join(map(str, cfg["sizes"])), "qps": manifest["workload"]["qps"],
            "seed": cfg["seed"], "drops": oracle["network_drops"],
            "retry_commits": oracle["retry_commits"], "m11_sent": oracle["m11_sent_results"],
            "dma_bytes": oracle["dma_bytes"], "releases": oracle["release_records"],
            "input_allocations": oracle["input_allocations"],
            "wall_seconds": manifest.get("wall_seconds"),
            "active_source_sha256": manifest["source"]["active_source_sha256"],
            "harness_sha256": manifest["harness"]["sha256"],
        })
        for event in read_jsonl(run_dir / "events.jsonl"):
            if event["event"] != "lifecycle":
                continue
            attrs = event["attrs"]
            ledger.append({
                "run_id": manifest["run_id"], "seq": event["seq"],
                "time_cycles": event["time"], "endpoint": event["endpoint"],
                "action": attrs.get("action"), "resource": attrs.get("resource"),
                "msg": attrs.get("msg"), "qp": attrs.get("qp"), "slot": attrs.get("slot"),
                "generation": attrs.get("generation"), "psn": attrs.get("psn"),
                "record_handle": attrs.get("record_handle"),
                "physical_retirement_observed": attrs.get("physical_retirement_observed"),
            })
    with (args.output / "reliability-summary.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else ["run_id"])
        writer.writeheader()
        writer.writerows(rows)
    with (args.output / "lifecycle-ledger.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(ledger[0]) if ledger else ["run_id"])
        writer.writeheader()
        writer.writerows(ledger)
    write_json(args.output / "reliability-summary.json", {
        "schema_version": 1, "validated_run_count": len(rows),
        "selection": "existing PASS/EXPECTED_INCOMPLETE validation plus fresh E2 domain oracle from raw events, manifest artifact hashes and archived source/harness fingerprints",
        "runs": rows,
        "limitations": ["No ns-3 live co-simulation in these RTL-loopback runs.",
                        "M9 release is not physical replay-store retirement.",
                        "Deterministic single-sample runs do not report tail percentiles."],
    })
    print(json.dumps({"validated_runs": len(rows), "ledger_rows": len(ledger)}, indent=2))


if __name__ == "__main__":
    main()
