#!/usr/bin/env python3
"""Archive completed E3 Quartus projects and compute aggregate CSV/JSON."""
from __future__ import annotations
import argparse, csv, hashlib, json, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inspect_reports import inspect


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
    return h.hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--revision", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--bundle", type=Path)
    a = p.parse_args()
    if a.run.exists(): raise RuntimeError(f"Refusing existing run {a.run}")
    a.run.mkdir(parents=True)
    result = inspect(a.project.resolve(), a.revision)
    rc_path = a.run.parent.parent / "logs" / f"continue-{a.revision.replace('_seed', '-seed')}.rc"
    result["fitter_status"] = "Successful" if result["fitter_status"] == "Successful" else "MISSING_OR_FAILED"
    if result["fitter_status"] != "Successful" and rc_path.is_file():
        rc = rc_path.read_text().strip()
        result["continuation_returncode"] = int(rc) if rc.lstrip("-").isdigit() else rc
        result["fitter_status"] = "FITTER_FAILED" if rc == "0" else "INCOMPLETE_STOPPED_NO_FIT_SUMMARY"
    if result["fitter_status"] != "Successful":
        # Never leak partial/planned resource values into fitted metric fields.
        result["fitter"] = {}
    result["seed"] = a.seed
    result["target_mhz"] = 400.0; result["period_ns"] = 2.5
    result["device"] = "AGIB027R29A1E2VC"; result["quartus"] = "25.1.0 Build 129 Patch 0.36 SC Pro Edition"
    result["fitter_status"] = "Successful" if result["fitter_status"] == "Successful" else result["fitter_status"]
    if a.bundle:
        shutil.copytree(a.bundle, a.run / "bundle")
        result["rtl_manifest"] = json.loads((a.run / "bundle/manifest.json").read_text())
    # Keep complete project evidence, including failed/intermediate reports.
    shutil.copytree(a.project, a.run / "project")
    (a.run / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    artifacts = []
    for f in sorted(a.run.rglob("*")):
        if f.is_file() and f.name != "artifacts.json":
            artifacts.append({"path": str(f.relative_to(a.run)), "bytes": f.stat().st_size, "sha256": sha(f)})
    (a.run / "artifacts.json").write_text(json.dumps({"schema_version": 1, "self_excluded": "artifacts.json", "artifacts": artifacts}, indent=2) + "\n")
    print(json.dumps({"run": str(a.run), "fitter_status": result["fitter_status"], "timing_passed": result["timing"]["passed"], "problems": result["timing"]["problems"]}, indent=2))

if __name__ == "__main__": main()
