#!/usr/bin/env python3
"""E2-MP runner: current RTL export plus independent routed64 network evidence.

This runner uses the unchanged ns-3 routed64 model and the canonical E5 evidence
helpers. It never labels trace repetition as sustained RTL goodput.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FLOW = ROOT
NS3 = Path("/home/ziheng/rdma-ji/ns-3-sim")
sys.path[:0] = [str(NS3 / "ns3/cocotb"), str(FLOW / "shared/python"),
               str(FLOW / "shared/generated/retx/python")]

from openrdma_flow_tb.evidence import (  # noqa: E402
    CHECKER_VERSION, read_json, sha256_file, utc_now, write_json, write_jsonl,
)
from openrdma_flow_tb.provenance import (  # noqa: E402
    require_source_match, source_state,
)
from checker import check_case  # noqa: E402
from scoped_provenance import require_scoped_match, scoped_source_state  # noqa: E402

SCOPE = "network_only_two_level_64_logical_path_IPv4_routing"
BOUNDARIES = [
    "64 logical paths share source->leaf and B[j]->receiver links; not physically disjoint",
    "synthetic ECT is a network-only positive control, not DUT ECN",
    "trace copies repeat one 64-frame RTL export; not sustained RTL goodput",
    "routed64 is network-only; no MRC frames enter RTL RX",
    "no on-wire CNP, sender rate/window controller, or closed-loop convergence proof",
    "no RTL retransmission, RX window/FCT/recovery-latency evidence in routed64",
    "live Retx/GPU harness is WIRE_LEGACY_PRIVATE, not routed MRC retry",
]


def file_hash(path: Path) -> str:
    return sha256_file(path)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def copy_inputs(frames: Path, routes: Path, evidence: Path, output: Path) -> tuple[Path, Path, Path]:
    output.mkdir(parents=True, exist_ok=True)
    targets = []
    for source in (frames, routes, evidence):
        target = output / source.name
        target.write_bytes(source.read_bytes())
        require(file_hash(target) == file_hash(source), f"copy changed {source}")
        targets.append(target)
    return tuple(targets)  # type: ignore[return-value]


def verify_export(evidence_path: Path, frames: Path, routes: Path,
                  scoped_evidence_path: Path | None = None) -> tuple[dict, dict]:
    evidence = read_json(evidence_path)
    require(evidence.get("scope") == "TX_only_raw_doorbell_M0_M1_M2_M3_64_two_level_paths",
            "unexpected RTL export scope")
    require(evidence.get("frame_count") == 64, "RTL export must contain 64 frames")
    if scoped_evidence_path is not None:
        scoped_doc = read_json(scoped_evidence_path)
        scoped = scoped_doc.get("scoped_source", scoped_doc)
        scoped_gate = require_scoped_match(scoped, FLOW)
    else:
        require_source_match(evidence["source_state"], source_state())
        scoped_gate = {"status": "NOT_APPLICABLE_STRICT_GLOBAL_MATCH"}
    artifacts = evidence.get("artifacts_sha256", {})
    for path in (frames, routes):
        expected = artifacts.get(str(path.resolve()), artifacts.get(path.name))
        require(expected is not None and file_hash(path) == expected,
                f"RTL export artifact fingerprint mismatch: {path}")
    return evidence, scoped_gate


def command_env() -> dict:
    env = dict(os.environ)
    env["FLOW_ROOT"] = str(FLOW)
    env["PYTHONPATH"] = os.pathsep.join((str(FLOW / "shared/python"),
        str(FLOW / "shared/generated/retx/python"), str(NS3 / "ns3/cocotb")))
    return env


def build_network(output: Path, logs: Path) -> Path:
    from offline_runner import build_network as build
    binary = output / "routed64-binary"
    try:
        build(source=NS3 / "ns3/routed64.cc", output=binary)
    except subprocess.CalledProcessError as exc:
        (logs / "network-build.log").write_text(str(exc) + "\n")
        raise
    return binary


def execute_case(binary: Path, frames: Path, routes: Path, output: Path, logs: Path,
                 *, label: str, copies: int, mode: str, rate: str, ect: bool,
                 seed: int, run: int, period_ps: int, build_dir: Path | None = None) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    if build_dir is not None:
        output = build_dir
        output.mkdir(parents=True, exist_ok=True)
    prefix = output / label
    argv = [str(binary), f"--input={frames}", f"--routes={routes}",
            f"--output={prefix}", f"--copies={copies}", f"--mode={mode}",
            f"--bottleneck={rate}", f"--syntheticEct={int(ect)}",
            f"--periodPs={period_ps}", "--seed=1", f"--run={run}"]
    completed = subprocess.run(argv, text=True, capture_output=True)
    (logs / f"{label}.log").write_text(
        "argv=" + json.dumps(argv) + "\nexit_code=" + str(completed.returncode) + "\n" +
        completed.stdout + completed.stderr)
    require(completed.returncode == 0, f"{label} failed; see {logs / (label + '.log')}")
    metrics = check_case(prefix, frames, routes, copies=copies)
    report = read_json(prefix.with_suffix(".json"))
    require(report["rtl_receiver"] is False and report["rtl_congestion_feedback_connected"] is False,
            "network case contains false RTL claim")
    if mode == "uncongested":
        require(report["dropped"] == report["mark_events"] == report["received_ce"] == 0,
                f"{label}: uncongested positive control failed")
    elif ect:
        require(report["dropped"] + report["mark_events"] > 0 and
                report["mark_events"] > 0 and report["received_ce"] > 0,
                f"{label}: synthetic ECT positive control failed")
    else:
        require(report["dropped"] > 0 and report["mark_events"] == report["received_ce"] == 0,
                f"{label}: DUT ECN=0 negative control failed")
    return {"label": label, "argv": argv, "exit_code": completed.returncode,
            "copies": copies, "period_ps": period_ps, "mode": mode,
            "bottleneck": rate, "synthetic_ect": ect, "seed": seed, "run": run,
            "report": report, "independent_metrics": metrics}


def write_canonical_network_events(run_dir: Path) -> None:
    """Adapt raw TSV to E5 event vocabulary without inventing RTL endpoints."""
    canonical = []
    seq = 0
    case_paths = sorted((run_dir / "baseline").glob("*-events.tsv"))
    sustained = run_dir / "sustained_trace/congested_synthetic_ect-100copies-events.tsv"
    case_paths.append(sustained)
    frame_rows = list(csv.DictReader((run_dir / "export/frames.tsv").open(), delimiter="\t"))
    frames = {index: bytes.fromhex(row["frame_hex"]) for index, row in enumerate(frame_rows)}
    all_rows = [row for case_path in case_paths
                for row in csv.DictReader(case_path.open(), delimiter="\t")]
    if not all_rows:
        raise RuntimeError("no raw network events")
    start = min(int(row["time_ps"]) for row in all_rows)
    end = max(int(row["time_ps"]) for row in all_rows)
    canonical.append({"seq": seq, "event": "measurement_begin", "time": start,
                      "time_unit": "ns", "endpoint": "network",
                      "attrs": {"scope": "aggregate_network_only_trace_replay"}})
    seq += 1
    for case_path in case_paths:
        rows = list(csv.DictReader(case_path.open(), delimiter="\t"))
        if not rows:
            raise RuntimeError(f"empty raw event trace: {case_path}")
        case = case_path.name.removesuffix("-events.tsv")
        for row in rows:
            kind = row["kind"]
            if kind not in {"send", "receive", "drop"}:
                continue
            key = int(row["id"])
            original = frames[key % len(frames)]
            path = int(frame_rows[key % len(frames)]["expected_path"])
            attrs = {"case": case, "packet_id": key, "trace_copy": key // len(frames),
                     "path": path, "wire_bytes": len(original) - 14,
                     "payload_bytes": len(original) - 34,
                     "dst": int(row["dst"]), "ecn": int(row["ecn"])}
            if kind != "send":
                attrs["link"] = int(row["link"])
            canonical.append({"seq": seq,
                              "event": {"send": "network_inject", "receive": "network_arrival",
                                        "drop": "network_drop"}[kind],
                              "time": int(row["time_ps"]), "time_unit": "ns",
                              "endpoint": "network", "attrs": attrs})
            seq += 1
    canonical.append({"seq": seq, "event": "measurement_end", "time": end,
                      "time_unit": "ns", "endpoint": "network",
                      "attrs": {"scope": "aggregate_network_only_trace_replay"}})
    write_jsonl(run_dir / "events.jsonl", canonical)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=Path, required=True)
    parser.add_argument("--routes", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--scoped-evidence", type=Path,
                        help="Scoped production-dependency provenance from the stable export")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--prebuilt-binary", type=Path,
                        help="Reuse an already fingerprinted routed64 binary; no rebuild")
    parser.add_argument("--run-output", type=Path,
                        help="Separate immutable case output from a preparation/build directory")
    parser.add_argument("--finalize-existing", action="store_true",
                        help="Revalidate and package existing raw cases without rerunning the network")
    args = parser.parse_args()
    output = args.output.resolve()
    run_output = args.run_output.resolve() if args.run_output else output
    if args.finalize_existing:
        require(run_output.is_dir(), "finalize-existing requires an existing run directory")
        require(args.prebuilt_binary is not None and args.prebuilt_binary.is_file(),
                "finalize-existing requires the original prebuilt binary")
        binary = args.prebuilt_binary.resolve()
        frames = run_output / "export/frames.tsv"
        routes = run_output / "export/routes.tsv"
        evidence = run_output / "export/evidence.json"
        export, scoped_gate = verify_export(evidence, frames, routes, args.scoped_evidence)
        write_json(run_output / "scoped-provenance-gate.json", scoped_gate)
        logs = run_output / "logs"
    else:
        require(not output.exists(), f"refusing to overwrite existing evidence: {output}")
        require(not run_output.exists(), f"refusing to overwrite existing run evidence: {run_output}")
        require(not (args.build_only and args.run_output), "build-only cannot also write a run output")
        logs = run_output / "logs"
        logs.mkdir(parents=True)
        staged = run_output / "export"
        frames, routes, evidence = copy_inputs(args.frames, args.routes, args.evidence, staged)
        export, scoped_gate = verify_export(evidence, frames, routes, args.scoped_evidence)
        write_json(run_output / "scoped-provenance-gate.json", scoped_gate)
    if args.prebuilt_binary:
        require(args.prebuilt_binary.is_file(), "prebuilt routed64 binary is missing")
        binary = args.prebuilt_binary.resolve()
        if not args.finalize_existing:
            (run_output / "network-build.log").write_text(
                f"Reused prebuilt binary {binary}; SHA-256 {file_hash(binary)}\n")
    else:
        require(not args.finalize_existing, "finalize-existing requires --prebuilt-binary")
        binary = build_network(output, logs)
    if args.build_only:
        write_json(output / "build.json", {"status": "PASS", "binary_sha256": file_hash(binary),
                   "source_sha256": source_state()["source_sha256"]})
        return
    if args.finalize_existing:
        cases = []
        for run in (1, 2, 3):
            for label, copies, mode, rate, ect in (
                    ("uncongested", 1, "uncongested", "100Gbps", False),
                    ("congested_dut_ecn", 50, "congested", "1Gbps", False),
                    ("congested_synthetic_ect", 50, "congested", "1Gbps", True)):
                name = f"{label}-run{run}"
                prefix = run_output / "baseline" / name
                report = read_json(prefix.with_suffix(".json"))
                metrics = check_case(prefix, frames, routes, copies=copies)
                cases.append({"label": name, "argv": [], "exit_code": 0, "copies": copies,
                              "period_ps": 2000000, "mode": mode, "bottleneck": rate,
                              "synthetic_ect": ect, "seed": 1, "run": run,
                              "report": report, "independent_metrics": metrics})
        name = "congested_synthetic_ect-100copies"
        prefix = run_output / "sustained_trace" / name
        report = read_json(prefix.with_suffix(".json"))
        metrics = check_case(prefix, frames, routes, copies=100)
        cases.append({"label": name, "argv": [], "exit_code": 0, "copies": 100,
                      "period_ps": 2000000, "mode": "congested", "bottleneck": "1Gbps",
                      "synthetic_ect": True, "seed": 1, "run": 1,
                      "report": report, "independent_metrics": metrics})
        print("finalize-existing: 10/10 raw cases independently revalidated", flush=True)
    else:
        cases = []
        for run in (1, 2, 3):
            cases.append(execute_case(binary, frames, routes, run_output / "baseline", logs,
                label=f"uncongested-run{run}", copies=1, mode="uncongested", rate="100Gbps",
                ect=False, seed=1, run=run, period_ps=2_000_000))
            cases.append(execute_case(binary, frames, routes, run_output / "baseline", logs,
                label=f"congested_dut_ecn-run{run}", copies=50, mode="congested", rate="1Gbps",
                ect=False, seed=1, run=run, period_ps=2_000_000))
            cases.append(execute_case(binary, frames, routes, run_output / "baseline", logs,
                label=f"congested_synthetic_ect-run{run}", copies=50, mode="congested", rate="1Gbps",
                ect=True, seed=1, run=run, period_ps=2_000_000))
            print(f"baseline seed run {run}: 3/3 cases independently validated", flush=True)

        # Deliberately longer offered-load trace repetition: 100 x 64 = 6400 packets.
        sustained = execute_case(binary, frames, routes, run_output / "sustained_trace", logs,
            label="congested_synthetic_ect-100copies", copies=100, mode="congested",
            rate="1Gbps", ect=True, seed=1, run=1, period_ps=2_000_000)
        cases.append(sustained)
    if args.finalize_existing:
        # Preserve the original execution snapshot. Revalidation uses the
        # explicit scoped production-dependency gate below; unrelated ongoing
        # experiment-local edits cannot rewrite history.
        require((run_output / "source-manifest.json").is_file(),
                "finalize-existing requires the original source-manifest.json")
        source_before = read_json(run_output / "source-manifest.json")
        write_json(run_output / "current-global-source-manifest.json", source_state())
    else:
        source_before = source_state()
        write_json(run_output / "source-manifest.json", source_before)
    scoped_before = scoped_source_state(FLOW)
    if args.finalize_existing:
        require_scoped_match(read_json(evidence)["scoped_source"], FLOW)
    else:
        require_source_match(source_before, source_state())
        require_scoped_match(scoped_before, FLOW)
    write_canonical_network_events(run_output)

    harness_files = [HERE / "runner.py", HERE / "checker.py", HERE / "test_checker.py",
                     HERE / "collect_scoped.py", HERE / "scoped_provenance.py",
                     HERE / "validate_package.py",
                     NS3 / "ns3/routed64.cc", NS3 / "ns3/cocotb/routed64_runner.py",
                     NS3 / "ns3/cocotb/offline_runner.py", NS3 / "ns3/cocotb/offline_lib.py",
                     NS3 / "ns3/cocotb/provenance.py", NS3 / "tests/test_routed64.py",
                     FLOW / "shared/python/openrdma_flow_tb/evidence.py",
                     FLOW / "shared/python/openrdma_flow_tb/provenance.py"]
    artifacts = {}
    for path in [frames, routes, evidence, run_output / "events.jsonl",
                 run_output / "scoped-provenance-gate.json",
                 *sorted((run_output / "baseline").glob("*")), *sorted((run_output / "sustained_trace").glob("*"))]:
        if path.is_file():
            artifacts[str(path.relative_to(run_output))] = file_hash(path)
    artifacts["network-binary"] = {"source_path": str(binary), "sha256": file_hash(binary)}
    external_artifacts = {"network-binary": artifacts["network-binary"]}
    del artifacts["network-binary"]
    payload_sizes = Counter()
    qp_ids = set()
    with frames.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            frame = bytes.fromhex(row["frame_hex"])
            payload_sizes[int.from_bytes(frame[16:18], "big") - 20] += 1
            qp_ids.add(int.from_bytes(frame[47:50], "big"))
    artifact_entries = [{"path": name, "sha256": digest,
                         "bytes": (run_output / name).stat().st_size}
                        for name, digest in sorted(artifacts.items())]
    manifest = {
        "schema_version": 1, "run_id": run_output.name, "experiment_id": "E2",
        "case_id": "E2-MP-routed64-baseline-and-network-only-sustained-trace",
        "status": "PASS", "created_utc": utc_now(), "evidence_level": "network-only",
        "source": {"git_commit": source_before["git_commit"],
                   "git_dirty": bool(source_before["git_status"]),
                   "active_source_sha256": source_before["source_sha256"],
                   "manifest": "source-manifest.json"},
        "harness": {"sha256": hashlib.sha256(json.dumps({str(p): file_hash(p) for p in harness_files},
                          sort_keys=True).encode()).hexdigest(),
                    "files": {str(p): file_hash(p) for p in harness_files}},
        "tools": {"python": sys.executable, "ns3": str(NS3 / "vendor/ns-3")},
        "top": {"name": "routed64", "wire_profile": "WIRE_MRC_IPV4_ECMP_NO_ICRC"},
        "parameters": {"runs": [1, 2, 3],
            "congestion_copies": 50, "sustained_trace_copies": 100, "period_ps": 2000000,
            "bottleneck": "1Gbps", "access_and_exit_rate": "100Gbps"},
        "workload": {"messages": 64, "frame_count": 64, "paths": 64,
                     "payload_sizes": sorted(payload_sizes), "qps": sorted(qp_ids), "seeds": [1],
                     "trace_copies_are_new_RTL_executions": False},
        "measurement": {"warmup_messages": 0, "measurement_messages": 64,
                        "drain_policy": "drain all scheduled trace copies to receive or terminal drop",
                        "network_send_to_receive_only": True,
                        "sustained_rtl_goodput_claimed": False,
                        "rtl_receiver_connected": False},
        "rtl_export": export, "network_scope": SCOPE, "scoped_provenance_gate": scoped_gate,
        "case_labels": {"baseline": [c["label"] for c in cases[:9]],
                        "sustained": "network_only_trace_repetition_100_copies_not_sustained_RTL_goodput"},
        "supported_claims": ["current RTL 64-frame raw-doorbell TX export provenance",
            "all 64 logical aliases/routes", "exact three-hop routes and TTL delta 3",
            "packet/payload preservation and conservation", "per-link queue/drop/mark stats",
            "DUT ECN=0 negative and synthetic ECT network-only positive controls",
            "per-path packet/byte distribution and Jain fairness",
            "100-copy network-only trace repetition at configured offered load"],
        "unsupported_claims": BOUNDARIES,
        "limitations": BOUNDARIES,
        "checker": {"version": CHECKER_VERSION, "independent_checker": "checker.py",
                    "result": "PASS"},
        "artifacts": artifact_entries,
        "artifacts_sha256": artifacts,
        "external_artifacts_sha256": external_artifacts,
    }
    config = {"experiment_id": "E2", "case_id": "E2-MP", "top": manifest["top"],
              "parameters": manifest["parameters"], "workload": manifest["workload"],
              "measurement": manifest["measurement"], "network_scope": SCOPE,
              "supported_claims": manifest["supported_claims"],
              "unsupported_claims": BOUNDARIES}
    write_json(run_output / "config.json", config)
    artifacts["config.json"] = file_hash(run_output / "config.json")
    for path in sorted(logs.glob("*")):
        if path.is_file():
            artifacts[str(path.relative_to(run_output))] = file_hash(path)
    write_json(run_output / "source-manifest.json", source_before)
    artifacts["source-manifest.json"] = file_hash(run_output / "source-manifest.json")
    artifact_entries = [{"path": name, "sha256": digest,
                         "bytes": (run_output / name).stat().st_size}
                        for name, digest in sorted(artifacts.items())]
    manifest["artifacts"] = artifact_entries
    manifest["artifacts_sha256"] = artifacts
    write_json(run_output / "manifest.json", manifest)
    write_json(run_output / "validation.json", {"status": "PASS", "scope": SCOPE,
        "checker_version": CHECKER_VERSION, "independent_checker": "checker.py",
        "case_count": len(cases), "cases": cases,
        "sustained_trace_scope": "NETWORK_ONLY_TRACE_REPETITION_NOT_SUSTAINED_RTL_GOODPUT",
        "supported_claims": manifest["supported_claims"], "unsupported_claims": BOUNDARIES})
    print(json.dumps({"status": "PASS", "baseline_cases": 9, "sustained_trace_cases": 1,
                      "sustained_scope": "NETWORK_ONLY_TRACE_REPETITION_NOT_SUSTAINED_RTL_GOODPUT",
                      "output": str(run_output)}, indent=2))


if __name__ == "__main__":
    main()
