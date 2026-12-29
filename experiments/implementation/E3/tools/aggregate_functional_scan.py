#!/usr/bin/env python3
"""Revalidate final bounded functional runs and aggregate only real evidence."""
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results",type=Path,default=ROOT/"results/experiments/E3-functional-20261226")
    a=p.parse_args(); results=a.results.resolve(); rows=[]; missing=[]
    expected=[("dma",f"dma-n{n}-seed{s}-r3",n,s) for n in (1,2,4,8) for s in (1,7)]
    expected += [("qp",f"qp-q{n}-seed{s}-r2",n,s) for n in (1,2,4) for s in (1,7)]
    expected += [("m3depth",f"m3depth-d{n}-seed{s}-r1",n,s) for n in (1,2,4) for s in (1,7)]
    for kind,name,value,seed in expected:
        run=results/name
        if not (run/"manifest.json").is_file(): missing.append(name); continue
        checker=HERE/("check_dma_scan.py" if kind=="dma" else "check_qp_m3_scan.py")
        cmd=[sys.executable,str(checker),"--run-dir",str(run)]
        if kind!="dma": cmd += ["--kind",kind]
        result=subprocess.run(cmd,text=True,capture_output=True)
        if result.returncode:
            rows.append({"kind":kind,"run_id":name,"value":value,"seed":seed,"status":"FAIL_CHECKER","positive_tests":0,"negative_controls":0,"timing":"NOT_RUN"})
            continue
        v=json.loads(result.stdout); m=json.loads((run/"manifest.json").read_text())
        rows.append({"kind":kind,"run_id":name,"value":value,"seed":seed,"status":v["status"],
                     "positive_tests":v.get("tests",v.get("positive_tests")),
                     "negative_controls":len(m.get("negative_controls",{})) if kind!="m3depth" else 1,
                     "timing":"NOT_RUN"})
    summary={"scope":"Bounded M1, complete-chain QP, and M3 physical channel-depth functional scans only",
             "rows":rows,"missing_runs":missing,"functional_matrix_complete":not missing and all(r["status"]=="PASS" for r in rows),
             "positive_tests":sum(r["positive_tests"] for r in rows),"expected_failure_controls":sum(r["negative_controls"] for r in rows),
             "timing":"NOT_RUN","overall_E3_acceptance_complete":False}
    (results/"functional-summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n")
    with (results/"functional-summary.csv").open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=["kind","run_id","value","seed","status","positive_tests","negative_controls","timing"])
        writer.writeheader(); writer.writerows(rows)
    print(json.dumps(summary,indent=2,sort_keys=True))
    if not summary["functional_matrix_complete"]: raise SystemExit(1)


if __name__=="__main__": main()
