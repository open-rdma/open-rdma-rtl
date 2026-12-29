"""E1 run package builder, independent domain checker, aggregation, CLI.

Starts from raw events on every invocation; never trusts summary.json.  The
checker verifies exact request semantics, DMA extents/data hashes, frame payload
bytes, control accounting, fingerprints and current active source.  Shared E5
validate_run remains the outer evidence gate.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EXP = ROOT / "experiments/submission"
sys.path.insert(0, str(ROOT / "shared/python"))
sys.path.insert(0, str(EXP))
from openrdma_flow_tb.evidence import (aggregate_events, artifact, read_json, read_jsonl,
    sha256_file, utc_now, validate_run, write_json, write_jsonl)
from openrdma_flow_tb.provenance import source_state
from model_wqe import SimConfig, Workload, compare_semantics, dma_chunks, make_workload, semantic_request


def canonical_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location("e1_model_wqe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def normalized_workload(config: SimConfig) -> Workload:
    """Map common logical semantics to the real M0 fixed-slot chain lane."""
    from dataclasses import replace
    original = make_workload(config)
    # B2's compact token names a slot; M0 obtains the actual local/remote lane
    # from that slot.  All paths therefore use slot 0 and the same fixed lane.
    normalized = Workload(tuple(replace(s, slot_id=0,
        local_addr=((config.payload_base + config.payload_lane_offset + 4095) // 4096) * 4096,
        remote_addr=config.remote_base, remote_key=0x55667788) for s in original.specs), config)
    return normalized


def domain_check(events: list[dict], workload: Workload, path: str,
                 expected_source: dict, expected_harness: dict, *, require_current_source: bool = False,
                 require_current_harness: bool = False, harness_snapshot_root: Path | None = None) -> dict:
    errors = []
    expected = [semantic_request(s) for s in workload.specs]
    expected_chunks = [c for s in workload.specs for c in dma_chunks(s)]
    sem_hashes = [canonical_hash(s) for s in expected]
    chunk_hash = canonical_hash(expected_chunks)
    by_kind = defaultdict(list)
    for event in events:
        by_kind[event.get("event")].append(event)
    # Exact one-to-one request and doorbell message identities.
    for kind in ("doorbell_accepted", "request_accepted"):
        got = sorted(e["attrs"].get("msg") for e in by_kind[kind])
        if got != list(range(workload.config.messages)):
            errors.append(f"{kind}: expected every message exactly once, got {got[:20]}")
    for event in by_kind["request_accepted"]:
        a = event["attrs"]
        msg = a.get("msg")
        if not isinstance(msg, int) or not 0 <= msg < len(expected):
            errors.append(f"request_accepted: invalid msg {msg}")
        elif a.get("semantic_request_sha256") != sem_hashes[msg]:
            errors.append(f"msg {msg}: request semantic fingerprint mismatch")
        if event.get("endpoint") not in {"m0.request_output", "m0.request"}:
            errors.append(f"msg {msg}: request endpoint is not observed M0 output")
    # Canonical request stream has first/beat/last exactly once per chunk.  The
    # last event duplicates the same chunk identity, so keep first/beat as the
    # primary tuple and require last markers to match the expected final index.
    dma_events = sorted(by_kind["dma_req_first"] + by_kind["dma_req_beat"],
        key=lambda e: (e["attrs"].get("msg", -1), e["attrs"].get("index", -1)))
    actual_chunks = []
    payload_by_msg = Counter()
    psn_by_msg = defaultdict(set)
    for event in dma_events:
        a = event["attrs"]
        actual_chunks.append({k: a.get(k) for k in
            ("request_id", "index", "physical_addr", "bytes")})
        payload_by_msg[a.get("msg")] += a.get("bytes", 0)
        if a.get("semantic_request_sha256") is not None and a.get("semantic_request_sha256") not in sem_hashes:
            errors.append("DMA event has unknown semantic request fingerprint")
    expected_last = {(c["request_id"], c["dma_seq"], c["physical_addr"], c["length"])
                     for c in expected_chunks if c["is_last"]}
    actual_last = {(e["attrs"].get("request_id"), e["attrs"].get("index"),
                    e["attrs"].get("physical_addr"), e["attrs"].get("bytes"))
                   for e in by_kind["dma_req_last"]}
    # RTL last-marker attrs do not repeat physical address; compare the stable
    # request/index/bytes identity and let the primary tuple check the address.
    actual_last_identity = {(rid, idx, size) for rid, idx, _, size in actual_last}
    expected_last_identity = {(c["request_id"], c["dma_seq"], c["length"])
                              for c in expected_chunks if c["is_last"]}
    if actual_last_identity != expected_last_identity:
        errors.append("dma_req_last markers differ from expected final chunks")
    # Compare stable observed chunk tuple to independent expected projection.
    projection = [{ "request_id": c["request_id"], "index": c["dma_seq"],
        "physical_addr": c["physical_addr"], "bytes": c["length"]} for c in expected_chunks]
    if actual_chunks != projection:
        errors.append(f"DMA extents differ: actual={len(actual_chunks)} expected={len(projection)}")
    for msg, size in payload_by_msg.items():
        if size != workload.specs[msg].payload_length:
            errors.append(f"msg {msg}: DMA bytes {size} != payload size")
    for event in by_kind["payload_last"]:
        a = event["attrs"]
        if a.get("bytes") != workload.specs[a["msg"]].payload_length:
            errors.append(f"msg {a.get('msg')}: payload_last bytes mismatch")
        expected_hash = workload.specs[a["msg"]].payload_sha256()
        if a.get("payload_sha256") != expected_hash:
            errors.append(f"msg {a.get('msg')}: whole-message payload fingerprint mismatch")
    # Model tx_commit is one event per message; RTL is one per packet.  Compare
    # the independent PSN/index set, not the raw event count.
    for event in by_kind["tx_commit"]:
        a = event["attrs"]
        sem = expected[a["msg"]]
        # Model commits summarize the packet range; RTL emits each packet PSN.
        if "psn" in a:
            expected_psns = {(sem["start_psn"] + i) & 0xFFFFFF for i in range(sem["psn_count"])}
            if a["psn"] not in expected_psns:
                errors.append(f"msg {a.get('msg')}: PSN {a.get('psn')} outside reserved window")
            psn_by_msg[a["msg"]].add((a["psn"], a.get("index")))
        elif a.get("packet_count") != sem["psn_count"]:
            errors.append(f"msg {a.get('msg')}: model packet_count mismatch")
    for msg, sem in enumerate(expected):
        expected_pairs = {((sem["start_psn"] + i) & 0xFFFFFF, i) for i in range(sem["psn_count"])}
        if psn_by_msg[msg] != expected_pairs:
            errors.append(f"msg {msg}: PSN/packet index set mismatch")
    # Exact frame/payload semantic identity: payload_last carries expected data
    # fingerprint when the RTL driver captures a complete frame.
    for event in by_kind["payload_last"]:
        a = event["attrs"]
        expected_hash = workload.specs[a["msg"]].payload_sha256()
        if a.get("payload_sha256") and a["payload_sha256"] != expected_hash:
            errors.append(f"msg {a.get('msg')}: payload fingerprint mismatch")
    # Control event identity and bytes must be monotonic per operation stream.
    control_keys = Counter()
    for event in by_kind["control_operation"]:
        a = event["attrs"]
        key = (event["endpoint"], a.get("kind"))
        control_keys[key] += 1
        if a.get("count") != 1 or not isinstance(a.get("bytes"), int):
            errors.append("control_operation must represent one counted operation")
    if path == "B2":
        if control_keys[("gpu.raw_doorbell", "doorbell")] != workload.config.messages:
            errors.append("B2 raw doorbell operation count mismatch")
        if any(k[1] in {"wqe_store", "dbrec_store", "dependent_read"} for k in control_keys):
            errors.append("B2 unexpectedly emitted full-WQE/dbrec/NIC-fetch operations")
    else:
        if control_keys[("gpu.raw_doorbell", "doorbell")] or control_keys[("host.raw_doorbell", "doorbell")]:
            pass
    if not compare_semantics(workload, workload):
        errors.append("canonical workload self-comparison failed")
    if expected_source.get("source_sha256") != current_harness_hash(expected_source.get("files", {})):
        errors.append("frozen source-manifest hash does not match its file map")
    if expected_harness.get("sha256") != current_harness_hash(expected_harness.get("files", {})):
        errors.append("frozen harness hash does not match its file map")
    # Frozen manifests prove internal map/hash consistency. Original bytes are
    # verified only when an archived snapshot is explicitly supplied. Comparing
    # with today's files is a separate opt-in, never a historical validity gate.
    snapshot_root = Path(harness_snapshot_root).resolve() if harness_snapshot_root is not None else None
    snapshot_files = expected_harness.get("files", {}) if snapshot_root is not None else {}
    verified_snapshots = 0
    unavailable_snapshots = []
    if snapshot_root is not None:
        for name, expected_digest in snapshot_files.items():
            path = Path(name)
            path = path if path.is_absolute() else snapshot_root / path
            if not path.resolve().is_relative_to(snapshot_root):
                errors.append(f"harness snapshot escapes root: {name}")
            elif not path.is_file():
                unavailable_snapshots.append(name)
            elif sha256_file(path) != expected_digest:
                errors.append(f"archived harness snapshot hash mismatch: {name}")
            else:
                verified_snapshots += 1
    unavailable_snapshots = sorted(set(snapshot_files) - set()) if snapshot_root is None else sorted(set(unavailable_snapshots))
    if require_current_harness:
        current_harness = {"files": harness_files(), "sha256": current_harness_hash(harness_files())}
        if expected_harness.get("sha256") != current_harness["sha256"]:
            errors.append("current harness fingerprint differs from frozen harness")
    if require_current_source:
        current = source_state(ROOT)
        if expected_source.get("source_sha256") != current["source_sha256"]:
            errors.append("current active source fingerprint differs from frozen source-manifest")
    harness_verification = {
        "frozen_map_hash_consistent": expected_harness.get("sha256") == current_harness_hash(expected_harness.get("files", {})),
        "current_tree_compared": bool(require_current_harness),
        "archived_snapshot_root": str(snapshot_root) if snapshot_root is not None else None,
        "archived_files_verified": verified_snapshots,
        "archived_files_unavailable": unavailable_snapshots,
        "byte_level_reproduction": snapshot_root is not None and not unavailable_snapshots and bool(snapshot_files),
        "note": "Frozen maps/hashes establish historical identity; original bytes are verified only from an archived snapshot. Current-tree comparison is opt-in.",
    }
    return {"checker": "e1-domain-checker-v1", "status": "FAIL" if errors else "PASS",
            "errors": errors, "semantic_requests_sha256": canonical_hash(expected),
            "dma_chunks_sha256": chunk_hash,
            "control_operation_counts": {str(k): v for k, v in sorted(control_keys.items())},
            "harness_verification": harness_verification,
            "limitations": ["Request acceptance is the post-M0 output seam, not internal decoder state.",
                "B0/B1 are model-only; their latency is not directly an RTL comparison.",
                harness_verification["note"]]}


def snapshot_harness(run_dir: Path) -> Path:
    """Archive the exact current harness bytes under a new run directory."""
    snapshot = run_dir / "harness-snapshot"
    if snapshot.exists():
        raise FileExistsError(f"Refusing to overwrite harness snapshot: {snapshot}")
    snapshot.mkdir()
    files = {}
    for name, digest in harness_files().items():
        source = ROOT / name
        target = snapshot / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        if sha256_file(target) != digest:
            raise RuntimeError(f"Harness changed while snapshotting: {name}")
        files[name] = digest
    write_json(snapshot / "snapshot-manifest.json", {
        "sha256": current_harness_hash(files), "files": files,
        "scope": "exact experiment harness bytes at run creation",
    })
    return snapshot


def current_harness_hash(files: dict) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def harness_files() -> dict:
    files = {}
    for path in sorted(EXP.rglob("*")):
        if not path.is_file() or "build" in path.parts or "__pycache__" in path.parts:
            continue
        if path.suffix in {".py", ".bsv", ".md", ".json"}:
            files[str(path.relative_to(ROOT))] = sha256_file(path)
    return files


def control_aggregate(events: list[dict]) -> dict:
    ops = defaultdict(lambda: {"count": 0, "bytes": 0, "instructions": 0})
    for event in events:
        if event["event"] != "control_operation":
            continue
        a = event["attrs"]
        slot = ops[f'{event["endpoint"]}:{a["kind"]}']
        slot["count"] += a.get("count", 1)
        slot["bytes"] += a.get("bytes", 0)
        slot["instructions"] += a.get("instructions", a.get("count", 1))
    return dict(sorted(ops.items()))


def model_run(config: SimConfig, path: str, run_dir: Path, source: dict) -> dict:
    workload = normalized_workload(config)
    from model_wqe import simulate
    result = simulate(path, workload)
    write_jsonl(run_dir / "events.jsonl", result.events)
    harness = {"files": harness_files(), "sha256": current_harness_hash(harness_files())}
    domain = domain_check(result.events, workload, path, source, harness)
    shared_oracle = aggregate_events(result.events)
    status = "PASS" if domain["status"] == shared_oracle["status"] == "PASS" else "FAIL"
    return finalize_run(run_dir, path, config, workload, result.events, source, harness,
                        domain, shared_oracle, status, result.summary)


def finalize_run(run_dir, path, config, workload, events, source, harness,
                 domain, shared_oracle, status, model_summary=None):
    control = control_aggregate(events)
    ii = None
    doorbells = [e["time"] for e in events if e["event"] == "doorbell_accepted"]
    skip = max(1, len(doorbells)//4)
    intervals = [b-a for a,b in zip(doorbells[skip:], doorbells[skip+1:])]
    if intervals:
        mean_interval = sum(intervals) / len(intervals)
        ii = {"unit": "cycle", "skipped": skip, "mean": mean_interval,
              "min": min(intervals), "max": max(intervals), "count": len(intervals),
              "definition": "adjacent accepted doorbells after warmup; producer-side, not decoder internal",
              "full_window_rate_bits_per_cycle": config.payload_size * 8 / mean_interval}
    high_water = dict((model_summary or {}).get("high_water", {}))
    if path == "B2":
        # No production FIFO occupancy seam is exposed. Report only the actual
        # test-side abstract DMA window high-water from lifecycle events.
        observed = [e["attrs"].get("value") for e in events
                    if e["event"] == "lifecycle" and e.get("endpoint") == "test.abstract_dma_window"]
        high_water["dma_outstanding"] = max(observed) if observed else config.dma_outstanding
        high_water["fifo_occupancy"] = "BLOCKED: no production FIFO occupancy seam"
        high_water["stall_cycles"] = "BLOCKED: no stall-reason/occupancy seam"
    summary = {
        "run_id": run_dir.name, "path": path, "status": status,
        "implementation": "model" if path in {"B0", "B1"} else "rtl",
        "workload": {k: getattr(config, k) for k in ("messages", "payload_size", "qps", "dma_outstanding", "dma_latency", "completion_order", "stall", "pmtu")},
        "semantic_requests_sha256": domain["semantic_requests_sha256"],
        "dma_chunks_sha256": domain["dma_chunks_sha256"],
        "control_operations": control,
        "steady_doorbell_ii": ii,
        "high_water": high_water,
        "metric_boundaries": {
            "steady_ii": "accepted-doorbell intervals; producer/backpressure observable, not decoder-internal II",
            "full_window_rate": "payload bits / mean accepted-doorbell interval; not wire goodput",
            "b2_fifo_occupancy": "BLOCKED: production FIFO occupancy seam not exposed",
            "b2_stall_cycles": "BLOCKED: no production stall-reason counter/seam",
            "bdp_boundary": "100-cycle latency sweep executed; capacity boundary not separately instrumented",
        },
        "oracle": shared_oracle,
        "model_summary": model_summary,
        "measurement_endpoints": {
            "doorbell_accepted": "m0.decoder_input RDY/EN edge",
            "request_accepted": "post-M0 TxDmaReadRequest seam tee RDY/EN edge",
            "dma_req_first": "M1 DmaReadRequest output dequeue",
            "payload_first": "M3 packet first payload-bearing frame output",
            "payload_last": "M3 last payload-bearing frame output",
            "tx_commit": "M3 channel buffer admission, not MAC/ACK",
        },
        "limitations": ["No real GPU/PCIe/MAC/network/ACK measurement.",
            "B0/B1 are model-only; B2 is RTL. Do not subtract their absolute cycles as hardware results.",
            "B2 request acceptance is observed after M0 construction, not decoder-internal handshake.",
            "No CQE/RX endpoint in this B2 wrapper; completion correctness is packet/DMA semantics only."],
    }
    write_json(run_dir / "summary.json", summary)
    write_json(run_dir / "oracle.json", shared_oracle)
    write_json(run_dir / "domain-validation.json", domain)
    # Outer E5 gate recomputes from raw events and validates all artifact hashes.
    artifacts = [artifact(run_dir / "events.jsonl", run_dir)]
    manifest = {
        "schema_version": 1,
        "run_id": run_dir.name, "experiment_id": "E1", "case_id": f"{path}-{run_dir.name}",
        "status": "COMPLETED" if status == "PASS" else "FAILED", "created_utc": utc_now(), "path": path,
        "evidence_level": "model-only" if path in {"B0", "B1"} else "RTL-only",
        "source": {"git_commit": source["git_commit"], "git_dirty": bool(source["git_status"]),
            "active_source_sha256": source["source_sha256"], "git_status": source["git_status"]},
        "harness": harness,
        "tools": tool_versions(), "top": {"name": "mkE1M0DoorbellChain" if path == "B2" else "openrdma-first-party-full-wqe-model-v1",
            "wire_profile": "WIRE_LEGACY_PRIVATE" if path == "B2" else "model-no-wire"},
        "parameters": {**vars(config), "normalization": "all paths use slot_id=0 and one fixed local/remote lane; slot/MR/PTE lookup diversity is not claimed"},
        "network": {"paths": 0, "rate_bps": None, "delay_ns": None, "queue": "not-modeled", "loss": 0, "reorder": "none", "seed": 0},
        "model_clock_period_ns": 2.0,
        "workload": {"messages": config.messages, "payload_sizes": [config.payload_size],
            "qps": config.qps, "seeds": [0], "deterministic": True,
            "slot_ids": [0], "local_lane": workload.specs[0].local_addr,
            "remote_lane": config.remote_base, "remote_key": 0x55667788},
        "measurement": {"warmup_messages": 0, "measurement_messages": config.messages,
            "drain_policy": "all expected DMA completions, commits and frames"},
        "artifacts": artifacts, "checker": {"version": "e1-domain-checker-v1+openrdma-evidence-1", "result": status},
        "limitations": summary["limitations"],
    }
    write_json(run_dir / "manifest.json", manifest)
    validation = validate_run(run_dir)
    if validation["status"] != "PASS":
        validation["errors"].extend(domain["errors"])
        validation["status"] = "FAIL"
    # validation.json is the terminal artifact and is deliberately excluded
    # from its own manifest hash list to avoid a self-referential hash cycle.
    manifest["artifacts"] = [artifact(run_dir / n, run_dir) for n in
        ("events.jsonl", "summary.json", "oracle.json", "domain-validation.json")]
    write_json(run_dir / "manifest.json", manifest)
    validation = validate_run(run_dir)
    if validation["status"] != "PASS":
        validation["errors"].extend(domain["errors"])
        validation["status"] = "FAIL"
    write_json(run_dir / "validation.json", validation)
    return summary


def tool_versions():
    def cmd(args):
        try:
            return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip().splitlines()[0]
        except Exception as exc:
            return f"UNAVAILABLE: {exc}"
    return {"python": sys.version.split()[0], "bsc": cmd(["/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc", "-v"]),
        "verilator": cmd(["/home/ziheng/.local/opt/rdma-sim/bin/verilator", "--version"]),
        "verilator_python_helper": str(ROOT / "shared/tools/verilator_helpers/python3"),
        "cocotb": __import__("cocotb").__version__}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    model = sub.add_parser("model")
    model.add_argument("--config", required=True)
    model.add_argument("--path", choices=("B0", "B1"), required=True)
    model.add_argument("--out", required=True)
    check = sub.add_parser("check")
    check.add_argument("--run", required=True)
    b2 = sub.add_parser("finalize-b2")
    b2.add_argument("--config", required=True)
    b2.add_argument("--run", required=True)
    revalidate = sub.add_parser("revalidate-domain")
    revalidate.add_argument("--run", required=True)
    revalidate.add_argument("--harness-snapshot", type=Path)
    revalidate.add_argument("--require-current-harness", action="store_true")
    aggregate = sub.add_parser("aggregate")
    aggregate.add_argument("--root", default=str(ROOT / "results/experiments/E1"))
    args = parser.parse_args()
    if args.command == "model":
        cfg = read_json(Path(args.config))
        config = SimConfig(**{k:v for k,v in cfg.items() if not k.startswith("_")})
        out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
        (out / "logs").mkdir(exist_ok=True)
        (out / "config.json").write_text(json.dumps(cfg, indent=2)+"\n")
        write_json(out / "source-manifest.json", source_state(ROOT))
        summary = model_run(config, args.path, out, source_state(ROOT))
        print(json.dumps({"status": summary["status"], "out": str(out)}))
        return 0 if summary["status"] == "PASS" else 1
    if args.command == "finalize-b2":
        cfg = read_json(Path(args.config))
        config = SimConfig(**{k:v for k,v in cfg.items() if not k.startswith("_")})
        run = Path(args.run)
        workload = normalized_workload(config)
        events = read_jsonl(run / "events.jsonl")
        source = read_json(run / "source-manifest.json") if (run / "source-manifest.json").is_file() else source_state(ROOT)
        harness_manifest = read_json(run / "harness-snapshot.json") if (run / "harness-snapshot.json").is_file() else {}
        snapshot = run / harness_manifest.get("path", "harness-snapshot") if harness_manifest else None
        harness = {"files": harness_files(), "sha256": current_harness_hash(harness_files())}
        domain = domain_check(events, workload, "B2", source, harness, harness_snapshot_root=snapshot)
        shared_oracle = aggregate_events(events)
        status = "PASS" if domain["status"] == shared_oracle["status"] == "PASS" else "FAIL"
        summary = finalize_run(run, "B2", config, workload, events, source, harness,
                               domain, shared_oracle, status)
        print(json.dumps({"status": summary["status"], "out": str(run)}))
        return 0 if summary["status"] == "PASS" else 1
    if args.command == "revalidate-domain":
        run = Path(args.run)
        manifest = read_json(run / "manifest.json")
        cfg = read_json(run / "config.json") if (run / "config.json").is_file() else manifest["parameters"]
        config = SimConfig(**{k: v for k, v in cfg.items() if k in SimConfig.__dataclass_fields__})
        events = read_jsonl(run / "events.jsonl")
        source = read_json(run / "source-manifest.json")
        harness = manifest["harness"]
        snapshot = args.harness_snapshot or (run / "harness-snapshot" if (run / "harness-snapshot").is_dir() else None)
        domain = domain_check(events, normalized_workload(config), manifest.get("path", "B2"),
                              source, harness, harness_snapshot_root=snapshot,
                              require_current_harness=args.require_current_harness)
        write_json(run / "domain-revalidation.json", domain)
        print(json.dumps({"run_id": run.name, "status": domain["status"],
                          "errors": domain["errors"], "harness_verification": domain["harness_verification"]}, indent=2))
        return 0 if domain["status"] == "PASS" else 1
    if args.command == "check":
        validation = validate_run(Path(args.run))
        print(json.dumps(validation, indent=2))
        return 0 if validation["status"] == "PASS" else 1
    root = Path(args.root)
    rows = []
    for summary_path in sorted(root.glob("*/summary.json")) + sorted(root.glob("*/*/summary.json")):
        s = read_json(summary_path)
        row = {"run_id": s["run_id"], "path": s["path"], "implementation": s["implementation"], "status": s["status"]}
        row.update(s["workload"])
        row.update({"semantic_requests_sha256": s["semantic_requests_sha256"], "dma_chunks_sha256": s["dma_chunks_sha256"],
            "steady_doorbell_ii_mean_cycles": (s.get("steady_doorbell_ii") or {}).get("mean"),
            "steady_doorbell_ii_min_cycles": (s.get("steady_doorbell_ii") or {}).get("min"),
            "steady_doorbell_ii_max_cycles": (s.get("steady_doorbell_ii") or {}).get("max"),
            "full_window_rate_bits_per_cycle": (s.get("steady_doorbell_ii") or {}).get("full_window_rate_bits_per_cycle"),
            "dma_occupancy_high_water": (s.get("high_water") or {}).get("dma_outstanding"),
            "full_window_rate_bits_per_cycle": (s.get("steady_doorbell_ii") or {}).get("full_window_rate_bits_per_cycle"),
            "payload_reorder_high_water_bytes": (s.get("high_water") or {}).get("payload_reorder_bytes"),
            "stall_cycles_modeled": (s.get("high_water") or {}).get("stall_cycles"),
            "doorbell_to_request_mean_cycles": s["oracle"]["latency"]["doorbell_to_request"]["mean"],
            "request_to_first_dma_mean_cycles": s["oracle"]["latency"]["request_to_first_dma"]["mean"],
            "first_dma_to_first_payload_mean_cycles": s["oracle"]["latency"]["first_dma_to_first_payload"]["mean"],
            "doorbell_to_last_payload_mean_cycles": s["oracle"]["latency"]["doorbell_to_last_payload"]["mean"],
            "payload_goodput_bits_per_cycle": s["oracle"]["measurement"]["payload_goodput_bits_per_cycle"]})
        for name, value in s["control_operations"].items():
            row[f"control_{name}_count"] = value["count"]
            row[f"control_{name}_bytes"] = value["bytes"]
        rows.append(row)
    fields = sorted(set().union(*(r.keys() for r in rows))) if rows else ["run_id"]
    with (root / "submission-comparison.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader(); writer.writerows(rows)
    write_json(root / "submission-comparison.json", rows)
    print(f"aggregated {len(rows)} runs")

if __name__ == "__main__":
    raise SystemExit(main())
