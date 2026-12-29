"""Combine validated E1 model/RTL aggregates without rerunning simulations."""
from __future__ import annotations
import csv, hashlib, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared/python"))
from openrdma_flow_tb.evidence import read_json, validate_run, write_json

BASE = ROOT / "results/experiments/E1"
OUT = BASE / "submission-comparison.json"
rows = []
for relative, level in (("matrix", "model-only"), ("b2-matrix-r2", "RTL-only")):
    directory = BASE / relative
    source_rows = read_json(directory / "submission-comparison.json")
    for row in source_rows:
        run_dir = directory / row["run_id"]
        validation = validate_run(run_dir)
        if validation["status"] != "PASS" or row["status"] != "PASS":
            raise RuntimeError(f"Refusing unvalidated row: {run_dir}: {validation['errors']}")
        manifest = read_json(run_dir / "manifest.json")
        row = dict(row)
        row["evidence_level"] = level
        row["implementation"] = "model" if level == "model-only" else "rtl"
        row["aggregate_source"] = relative
        row["parameters"] = manifest.get("parameters", {})
        row["active_source_sha256"] = manifest["source"]["active_source_sha256"]
        # Missing measurements stay null; never infer them from another path.
        for key in ("steady_doorbell_ii_mean_cycles", "steady_doorbell_ii_min_cycles",
                    "steady_doorbell_ii_max_cycles", "full_window_rate_bits_per_cycle",
                    "dma_occupancy_high_water", "payload_reorder_high_water_bytes",
                    "stall_cycles_modeled"):
            row.setdefault(key, None)
        rows.append(row)
if len(rows) != 129 or sum(r["evidence_level"] == "model-only" for r in rows) != 96 or sum(r["evidence_level"] == "RTL-only" for r in rows) != 33:
    raise RuntimeError(f"Unexpected combined row counts: {len(rows)}")
write_json(OUT, rows)
fields = sorted(set().union(*(row.keys() for row in rows)))
with (BASE / "submission-comparison.csv").open("w", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
summary = {
    "row_count": len(rows), "pass_count": sum(r["status"] == "PASS" for r in rows),
    "model_only_count": 96, "rtl_only_count": 33,
    "aggregate_sha256": hashlib.sha256(OUT.read_bytes()).hexdigest(),
    "source_aggregates": {
        "matrix": hashlib.sha256((BASE / "matrix/submission-comparison.json").read_bytes()).hexdigest(),
        "b2-matrix-r2": hashlib.sha256((BASE / "b2-matrix-r2/submission-comparison.json").read_bytes()).hexdigest(),
    },
    "limitations": ["B0/B1 are model-only; B2 is RTL-only. Absolute cycles are not a hardware comparison.",
        "Missing metrics remain null/BLOCKED and are never inferred across evidence levels."],
}
write_json(BASE / "submission-comparison-manifest.json", summary)
print(json.dumps(summary, indent=2))
