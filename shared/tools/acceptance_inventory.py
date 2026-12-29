#!/usr/bin/env python3
"""Report the experiment package's actual acceptance status.

This is an inventory/gate, not a substitute for each experiment's checker.
A work package is not complete merely because its report exists: validated run
counts and explicit blockers are printed for human review.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    results = args.root / "results" / "experiments"
    index_path = results / "index.json"
    index = json.loads(index_path.read_text()) if index_path.is_file() else {"runs": []}
    by_experiment = {}
    for experiment in ("E1", "E2", "E2-MP", "E3", "E4", "E5", "E6"):
        if experiment == "E2-MP":
            # E2-MP uses the E2 manifest enum because the shared schema has no
            # separate multipath experiment ID. Group indexed runs by their
            # preserved result directory, not by relabeling their manifests.
            runs = [row for row in index.get("runs", [])
                    if str(row.get("run_dir", "")).startswith("E2-MP/")]
        else:
            runs = [row for row in index.get("runs", [])
                    if row.get("experiment_id") == experiment
                    and not str(row.get("run_dir", "")).startswith("E2-MP/")]
        active_runs = [row for row in runs if not row.get("superseded", False)]
        statuses = Counter(row.get("status", "MISSING") for row in active_runs)
        reports = {
            "E1": args.root / "experiments/submission/REPORT.md",
            "E2": args.root / "experiments/reliability/REPORT.md",
            "E2-MP": args.root / "experiments/reliability/multipath/REPORT.md",
            "E3": args.root / "experiments/implementation/E3/REPORT.md",
            "E4": args.root / "experiments/formal/REPORT.md",
            "E5": args.root / "results/experiments/E5/REPORT.md",
            "E6": args.root / "results/experiments/E6/REPORT.md",
        }
        report = reports[experiment]
        by_experiment[experiment] = {
            "validated_runs": len(active_runs),
            "superseded_runs": len(runs) - len(active_runs),
            "status_counts": dict(sorted(statuses.items())),
            "report_present": report.is_file(),
            "acceptance": "REVIEW_REQUIRED",
        }
    # Deliberately conservative: no automatic all-complete claim.  The design
    # requires semantic checks (matrix coverage, equivalence, all-corner STA,
    # assumptions/mutations) that cannot be inferred from a run count.
    result = {
        "generated_from": str(index_path),
        "packages": by_experiment,
        "complete": False,
        "reason": "Semantic acceptance requires review of each REPORT.md, independent checker, negative controls, and explicit blockers.",
    }
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
