#!/usr/bin/env python3
"""Create, validate, and index OpenRDMA experiment evidence runs.

The validator intentionally treats a process exit code as insufficient: PASS is
computed from non-empty raw events, artifact hashes, and the independent oracle.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared" / "python"))

from openrdma_flow_tb.evidence import (  # noqa: E402
    CHECKER_VERSION, aggregate_events, artifact, read_json, read_jsonl,
    sha256_file, utc_now, validate_run, write_json,
)
from openrdma_flow_tb.provenance import source_state  # noqa: E402


def run_command(argv: list[str], timeout: int = 30) -> dict:
    try:
        result = subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=timeout)
        return {"argv": argv, "exit_code": result.returncode,
                "output": result.stdout[-8000:]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"argv": argv, "exit_code": None, "error": str(exc)}


def tool_versions() -> dict:
    python = os.environ.get("PYTHON", sys.executable)
    bsc = os.environ.get("BSC", "/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc")
    verilator = os.environ.get("VERILATOR", shutil.which("verilator") or "verilator")
    tools = {
        "python": run_command([python, "-c", "import sys,cocotb; print(sys.version); print('cocotb', cocotb.__version__)"]),
        "bsc": run_command([bsc, "-help"]),
        "verilator": run_command([verilator, "--version"]),
        "yosys": run_command([shutil.which("yosys") or "yosys", "-V"]),
        "quartus": run_command([shutil.which("quartus_sh") or "quartus_sh", "--version"]),
        "icarus": run_command([shutil.which("iverilog") or "iverilog", "-V"]),
    }
    for value in tools.values():
        argv = value.get("argv", [])
        executable = argv[0] if argv else None
        if executable and Path(executable).is_file():
            value["executable_sha256"] = sha256_file(Path(executable))
    return tools


def relative_name(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return os.path.relpath(path.resolve(), root.resolve())


def harness_state(root: Path, names: list[str]) -> dict:
    files = {}
    for name in names:
        path = (root / name).resolve()
        if path.is_dir():
            candidates = sorted(item for item in path.rglob("*")
                                if item.is_file() and "__pycache__" not in item.parts
                                and "build" not in item.parts)
        elif path.is_file():
            candidates = [path]
        else:
            raise FileNotFoundError(path)
        for item in candidates:
            files[relative_name(item, root)] = sha256_file(item)
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"sha256": digest, "files": files}


def init_run(args: argparse.Namespace) -> Path:
    root = args.root.resolve()
    if not (root / "AGENTS.md").is_file():
        raise ValueError(f"Not an OpenRDMA repository: {root}")
    config = read_json(args.config.resolve())
    for key in ("top", "workload", "measurement"):
        if key not in config:
            raise ValueError(f"config requires {key}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = args.run_id or f"{stamp}-{args.case}"
    run_dir = root / "results" / "experiments" / args.experiment / run_id
    if run_dir.exists():
        raise FileExistsError(f"Run directory already exists: {run_dir}")
    (run_dir / "logs").mkdir(parents=True)
    write_json(run_dir / "config.json", config)
    source = source_state(root)
    write_json(run_dir / "source-manifest.json", source)
    write_json(run_dir / "tools.json", tool_versions())
    harness = harness_state(root, args.harness)
    artifacts = [artifact(run_dir / "config.json", run_dir),
                 artifact(run_dir / "source-manifest.json", run_dir),
                 artifact(run_dir / "tools.json", run_dir)]
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "experiment_id": args.experiment,
        "case_id": args.case,
        "status": "RUNNING",
        "created_utc": utc_now(),
        "evidence_level": args.evidence_level,
        "source": {
            "git_commit": source["git_commit"],
            "git_dirty": bool(source["git_status"]),
            "git_status": source["git_status"],
            "active_source_sha256": source["source_sha256"],
        },
        "harness": harness,
        "tools": read_json(run_dir / "tools.json"),
        "top": config["top"],
        "parameters": config.get("parameters", {}),
        "workload": config["workload"],
        "model_clock_period_ns": config.get("model_clock_period_ns", 2.0),
        "network": config.get("network", {}),
        "measurement": config["measurement"],
        "artifacts": artifacts,
        "checker": {"version": CHECKER_VERSION, "result": "NOT_RUN"},
        "limitations": config.get("limitations", []),
        "notes": config.get("notes", []),
    }
    write_json(run_dir / "manifest.json", manifest)
    print(run_dir)
    return run_dir


def validate_one(run_dir: Path, expected_incomplete: bool,
                 require_current_source: bool) -> dict:
    result = validate_run(run_dir, expected_incomplete=expected_incomplete)
    if require_current_source:
        manifest = read_json(run_dir / "manifest.json")
        root = run_dir
        while root.parent != root and not (root / "AGENTS.md").is_file():
            root = root.parent
        actual = source_state(root)
        if actual["source_sha256"] != manifest["source"]["active_source_sha256"]:
            result["status"] = "FAIL"
            result["errors"].append("active source fingerprint differs from source-manifest.json")
    # Validation is itself evidence.  Exclude validation.json from its own
    # artifact list to avoid a circular hash, then persist the final result.
    manifest = read_json(run_dir / "manifest.json")
    manifest["artifacts"] = [item for item in manifest.get("artifacts", [])
                             if item.get("path") != "validation.json"]
    write_json(run_dir / "oracle.json", result.get("oracle", {
        "status": "FAIL", "errors": result["errors"], "event_count": 0,
    }))
    summary = {
        "run_id": run_dir.name,
        "status": result["status"],
        "checker_version": CHECKER_VERSION,
        "metrics": result.get("oracle", {}),
        "errors": result["errors"],
        "limitations": result.get("limitations", []),
    }
    write_json(run_dir / "summary.json", summary)
    for name in ("oracle.json", "summary.json"):
        path = run_dir / name
        manifest["artifacts"] = [item for item in manifest["artifacts"] if item.get("path") != name]
        manifest["artifacts"].append(artifact(path, run_dir))
    manifest["checker"] = {"version": CHECKER_VERSION, "result": result["status"],
                           "errors": result["errors"]}
    write_json(run_dir / "manifest.json", manifest)
    write_json(run_dir / "validation.json", result)
    return result


def index_runs(results_root: Path) -> dict:
    rows = []
    for validation_path in sorted(results_root.glob("E*/**/validation.json")):
        run_dir = validation_path.parent
        try:
            manifest = read_json(run_dir / "manifest.json")
            validation = read_json(validation_path)
            summary = read_json(run_dir / "summary.json") if (run_dir / "summary.json").is_file() else {}
            oracle = validation.get("oracle", {})
            recorded_status = validation.get("status")
            supersession_path = run_dir / "revalidation-burst-scope.json"
            supersession = None
            supersession_error = None
            if supersession_path.is_file():
                candidate = read_json(supersession_path)
                expected_hashes = candidate.get("original_evidence_sha256", {})
                hash_errors = [name for name, digest in expected_hashes.items()
                               if not (run_dir / name).is_file()
                               or sha256_file(run_dir / name) != digest]
                if hash_errors:
                    supersession_error = "revalidation evidence hash mismatch: " + ", ".join(sorted(hash_errors))
                elif candidate.get("supersedes_legacy_pass") is True:
                    supersession = candidate
            rows.append({
                "experiment_id": manifest.get("experiment_id"),
                "run_id": manifest.get("run_id"),
                "case_id": manifest.get("case_id"),
                "evidence_level": manifest.get("evidence_level"),
                "evidence_class": manifest.get("evidence_class", "experiment-run"),
                "status": (supersession.get("fresh_checker_status")
                           if supersession else ("FAIL" if supersession_error else recorded_status)),
                "recorded_status": recorded_status,
                "superseded": (supersession is not None or supersession_error is not None
                               or any("superseded" in part for part in run_dir.relative_to(results_root).parts)),
                "supersession_record": (str(supersession_path.relative_to(results_root))
                                        if supersession else None),
                "supersession_error": supersession_error,
                "git_commit": manifest.get("source", {}).get("git_commit"),
                "active_source_sha256": manifest.get("source", {}).get("active_source_sha256"),
                "harness_sha256": manifest.get("harness", {}).get("sha256"),
                "event_count": oracle.get("event_count"),
                "accepted_messages": oracle.get("messages", {}).get("accepted"),
                "payload_bytes": oracle.get("messages", {}).get("payload_bytes"),
                "error_count": (len(supersession.get("fresh_errors", []))
                                if supersession else
                                (1 if supersession_error else len(validation.get("errors", [])))),
                "run_dir": str(run_dir.relative_to(results_root)),
                "superseded": (supersession is not None or supersession_error is not None
                               or any("superseded" in part for part in run_dir.relative_to(results_root).parts)),
            })
        except Exception as exc:
            rows.append({"experiment_id": validation_path.parent.parent.name,
                         "run_id": validation_path.parent.name,
                         "status": "FAIL", "error_count": 1,
                         "run_dir": str(run_dir.relative_to(results_root)),
                         "error": str(exc)})
    result = {"checker_version": CHECKER_VERSION, "generated_utc": utc_now(),
              "run_count": len(rows), "runs": rows}
    write_json(results_root / "index.json", result)
    if rows:
        with (results_root / "index.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=sorted({key for row in rows for key in row}))
            writer.writeheader()
            writer.writerows(rows)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    subparsers = parser.add_subparsers(dest="command", required=True)
    init = subparsers.add_parser("init", help="create an immutable run directory")
    init.add_argument("--experiment", required=True, choices=["E1", "E2", "E3", "E4", "E5", "E6"])
    init.add_argument("--case", required=True)
    init.add_argument("--config", type=Path, required=True)
    init.add_argument("--run-id")
    init.add_argument("--evidence-level", required=True,
                      choices=["model-only", "RTL-only", "network-only", "RTL-loopback",
                               "live-cosimulation", "implementation-only", "bounded-formal"])
    init.add_argument("--harness", action="append", required=True,
                      help="experiment directory or file to fingerprint; repeatable")
    validate = subparsers.add_parser("validate", help="fail-closed validation from raw events")
    validate.add_argument("--run-dir", type=Path, required=True)
    validate.add_argument("--expected-incomplete", action="store_true")
    validate.add_argument("--require-current-source", action="store_true")
    index = subparsers.add_parser("index", help="index all validated runs")
    index.add_argument("--results-root", type=Path)
    args = parser.parse_args()
    if args.command == "init":
        init_run(args)
        return 0
    if args.command == "validate":
        result = validate_one(args.run_dir.resolve(), args.expected_incomplete,
                              args.require_current_source)
        print(json.dumps({"status": result["status"], "errors": result["errors"]}, indent=2))
        return 0 if result["status"] in {"PASS", "EXPECTED_INCOMPLETE"} else 1
    results_root = (args.results_root or args.root / "results" / "experiments").resolve()
    result = index_runs(results_root)
    print(json.dumps({"run_count": result["run_count"], "index": str(results_root / "index.json")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
