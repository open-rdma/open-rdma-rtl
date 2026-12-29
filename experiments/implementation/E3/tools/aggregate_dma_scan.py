#!/usr/bin/env python3
"""Aggregate only independently checked saved DMA scan evidence."""
from __future__ import annotations
import csv, json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4] / "results/experiments/E3-scans"


def main():
    rows = []
    for p in sorted(ROOT.glob("*/manifest.json")):
        run = p.parent
        m = json.loads(p.read_text())
        v = json.loads((run/"independent-validation.json").read_text())
        cap = json.loads((run/"sim/capacity-result.json").read_text())
        reset = json.loads((run/"sim/reset-result.json").read_text())
        rows.append({"run_id":m["run_id"],"outstanding":m["outstanding"],"seed":m["seed"],
                     "status":m["status"],"independent_status":v["status"],
                     "positive_tests":v["tests"],"positive_suites":v["suite_count"],
                     "negative_controls":sum(v["negative_controls"].values()),
                     "capacity_status":cap["status"],"reset_status":reset["status"],
                     "distinct_live_tags":len(set(cap["observed_live_tags"])),
                     "timing":"NOT_RUN"})
    fields = ["run_id","outstanding","seed","status","independent_status","positive_tests","positive_suites",
              "negative_controls","capacity_status","reset_status","distinct_live_tags","timing"]
    with (ROOT/"dma-scan-summary.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
    by_n = {}
    for n in (1,2,4,8):
        selected = [r for r in rows if r["outstanding"]==n and r["status"]=="PASS" and r["independent_status"]=="PASS"]
        by_n[str(n)] = {"runs":len(selected),"seeds":sorted(r["seed"] for r in selected),
                        "complete":len(selected)>=2,"timing":"NOT_RUN"}
    summary = {"schema_version":1,"experiment":"E3-DMA-scan","runs":rows,"by_outstanding":by_n,
               "acceptance_complete":all(v["complete"] for v in by_n.values()),
               "scope":"Bounded M1 functional/capacity/reset/negative evidence; no fitted timing or cycle equivalence"}
    (ROOT/"dma-scan-summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n")
    print(json.dumps(summary,indent=2,sort_keys=True))


if __name__ == "__main__": main()
