#!/usr/bin/env python3
"""Corrupt copies of functional evidence; never alter archived positive runs."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parent


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results",type=Path,required=True); a=p.parse_args()
    results=a.results.resolve(); controls=results/"checker-negative-controls"
    if controls.exists(): raise RuntimeError(f"Refusing existing {controls}")
    controls.mkdir(); outcomes=[]
    runs={"dma":"dma-n1-seed1-r3","qp":"qp-q1-seed1-r2","m3depth":"m3depth-d1-seed1-r1"}
    for kind,name in runs.items():
        source=results/name
        for mutation in ("semantic_corruption","source_fingerprint","missing_xml"):
            run=controls/f"{kind}-{mutation}"; run.mkdir()
            manifest=json.loads((source/"manifest.json").read_text())
            for relative in manifest["artifacts"]:
                dest=run/relative; dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(source/relative,dest)
            if kind=="dma": shutil.copy2(source/"source-variant-provenance.json",run/"source-variant-provenance.json")
            if mutation=="semantic_corruption":
                relative={"dma":"sim/reuse-result.json","qp":"sim/semantic.json","m3depth":"sim/m3-observations.json"}[kind]
                path=run/relative; obj=json.loads(path.read_text())
                if kind=="dma": obj["tags"][0]=7
                elif kind=="qp":
                    obj["requests"][0]["physAddr"] ^= 1
                    obj["request_sha256"]=hashlib.sha256(json.dumps(obj["requests"],sort_keys=True).encode()).hexdigest()
                    manifest["request_sha256"]=obj["request_sha256"]
                else:
                    row=obj["packets"][0]; data=bytearray.fromhex(row["frame_hex"]); data[-1]^=1; row["frame_hex"]=data.hex()
                path.write_text(json.dumps(obj,indent=2,sort_keys=True)+"\n")
                # Re-seal the changed bytes to test semantic reconstruction rather
                # than relying only on the easy fingerprint-mismatch rejection.
                manifest["artifacts"][relative]=hashlib.sha256(path.read_bytes()).hexdigest()
            elif mutation=="source_fingerprint":
                relative=next(iter(manifest["provenance"]))
                manifest["provenance"][relative]="0"*64
            else:
                path=next((run/"sim").glob("results*.xml")); path.unlink()
            (run/"manifest.json").write_text(json.dumps(manifest,indent=2,sort_keys=True)+"\n")
            checker=HERE/("check_dma_scan.py" if kind=="dma" else "check_qp_m3_scan.py")
            cmd=[sys.executable,str(checker),"--run-dir",str(run)]
            if kind!="dma": cmd += ["--kind",kind]
            result=subprocess.run(cmd,capture_output=True,text=True)
            (run/"checker.log").write_text(result.stdout+result.stderr)
            outcomes.append({"kind":kind,"mutation":mutation,"checker_rc":result.returncode,
                             "status":"PASS_EXPECTED_REJECTION" if result.returncode else "FAIL_ACCEPTED_CORRUPTION"})
    summary={"status":"PASS" if all(r["checker_rc"] for r in outcomes) else "FAIL","controls":outcomes,
             "scope":"Evidence-checker effectiveness only; not a DUT mutation/formal result"}
    (controls/"summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n")
    print(json.dumps(summary,indent=2,sort_keys=True))
    if summary["status"]!="PASS": raise SystemExit(1)


if __name__=="__main__": main()
