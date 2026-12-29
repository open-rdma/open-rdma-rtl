"""Experiment evidence primitives.

Only standard-library dependencies are used.  Event logs are canonical JSONL;
aggregation always starts from raw events and never trusts summary.json.
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .schema_check import resolve_refs, validate as schema_validate

SCHEMA_VERSION = 1
CHECKER_VERSION = "openrdma-evidence-1"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def write_jsonl(path: Path, events: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as stream:
        for event in events:
            stream.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    events = []
    with path.open() as stream:
        for lineno, line in enumerate(stream, 1):
            if line.strip():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
                if not isinstance(event, dict):
                    raise ValueError(f"{path}:{lineno}: event must be a JSON object")
                events.append(event)
    return events


def artifact(path: Path, base: Path | None = None) -> dict:
    path = path.resolve()
    return {
        "path": str(path.relative_to(base.resolve())) if base else str(path),
        "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
    }


def percentile(values: list[float], quantile: float) -> float | None:
    """Linear-interpolated empirical percentile, matching numpy's default."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] * (upper - position) + ordered[upper] * (position - lower)


def distribution(values: list[float], unit: str) -> dict:
    return {
        "unit": unit,
        "count": len(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "mean": statistics.fmean(values) if values else None,
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
    }


def aggregate_events(events: list[dict], clock_period_ns: float = 2.0,
                     expected_incomplete: bool = False) -> dict:
    """Recompute metrics from handshake events.

    Unit conversion is explicit.  Event identity is (event, endpoint, msg, qp,
    index).  Only monotonic seq is required globally; timestamps can interleave
    across independent channels and are not a substitute for event identity.
    """
    errors: list[str] = []
    if not events:
        errors.append("events.jsonl is empty")
    seqs = [event.get("seq") if isinstance(event, dict) else None for event in events]
    if any(not isinstance(seq, int) for seq in seqs):
        errors.append("every event needs an integer seq")
    elif seqs != sorted(set(seqs)):
        errors.append("event seq values must be unique and monotonically increasing")

    required = {"seq", "event", "time_unit", "endpoint", "attrs"}
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            errors.append(f"event {index}: event must be an object")
            continue
        missing = required - event.keys()
        if missing:
            errors.append(f"event {index}: missing fields {sorted(missing)}")
        if isinstance(event.get("attrs"), dict):
            qp = event["attrs"].get("qp")
            if "qp" in event["attrs"] and (not isinstance(qp, int) or isinstance(qp, bool) or not 0 <= qp < 2**24):
                errors.append(f"event {index}: qp must be an unsigned 24-bit integer")
        if event.get("time_unit") not in {"cycle", "ns"}:
            errors.append(f"event {index}: invalid time_unit")
        elif event.get("time_unit") == "cycle" and not isinstance(event.get("time"), (int, float)):
            errors.append(f"event {index}: cycle event needs numeric time")
        if not isinstance(event.get("attrs"), dict):
            errors.append(f"event {index}: attrs must be an object")

    def cycle_time(event: dict) -> float | None:
        value = event.get("time")
        if not isinstance(value, (int, float)):
            return None
        if event.get("time_unit") == "ns":
            return value / clock_period_ns
        return float(value)

    by_key: dict[tuple, dict] = {}
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get("event")
        if not isinstance(kind, str):
            kind = ""
        by_kind[kind].append(event)
        attrs = event.get("attrs", {})
        if not isinstance(attrs, dict) or "msg" not in attrs:
            continue
        endpoint = event.get("endpoint", "")
        if not isinstance(endpoint, str):
            endpoint = repr(endpoint)
        msg = attrs["msg"]
        qp = attrs.get("qp")
        index = attrs.get("index")
        try:
            key = (kind, endpoint, msg, qp, index)
            hash(key)
        except TypeError:
            errors.append(f"event identity contains unhashable attrs: seq {event.get('seq')}")
            continue
        if key in by_key:
            errors.append(f"duplicate event identity: {key}")
        by_key[key] = event

    def matched_events(kinds: set[str], msg: int, endpoint: str | None = None) -> list[dict]:
        result = []
        for event in events:
            if not isinstance(event, dict):
                continue
            if event.get("event") not in kinds:
                continue
            attrs = event.get("attrs", {})
            if attrs.get("msg") != msg:
                continue
            if endpoint is not None and event.get("endpoint") != endpoint:
                continue
            result.append(event)
        return result

    def first(kinds: set[str], msg: int, endpoint: str | None = None) -> dict | None:
        candidates = matched_events(kinds, msg, endpoint)
        return min(candidates, key=lambda event: event.get("seq", 0)) if candidates else None

    def last(kinds: set[str], msg: int, endpoint: str | None = None) -> dict | None:
        candidates = matched_events(kinds, msg, endpoint)
        return max(candidates, key=lambda event: event.get("seq", 0)) if candidates else None

    messages = sorted({event.get("attrs", {}).get("msg") for event in events
                       if isinstance(event, dict) and isinstance(event.get("attrs", {}), dict)
                       and isinstance(event["attrs"].get("msg"), int)})
    latencies: dict[str, dict] = {}
    starts = [("doorbell_to_request", {"doorbell_accepted"}, {"request_accepted"}),
              ("request_to_first_dma", {"request_accepted"}, {"dma_req_first"}),
              ("first_dma_to_first_payload", {"dma_req_first"}, {"payload_first"}),
              ("doorbell_to_first_payload", {"doorbell_accepted"}, {"payload_first"}),
              ("doorbell_to_last_payload", {"doorbell_accepted"}, {"payload_last"}),
              ("request_to_commit", {"request_accepted"}, {"tx_commit"})]
    pairs: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    for label, start_kinds, end_kinds in starts:
        for msg in messages:
            start, end = first(start_kinds, msg), last(end_kinds, msg)
            if start is not None and end is not None:
                pairs[label].append((start, end))
    for label, candidates in pairs.items():
        values = []
        for start, end in candidates:
            start_time, end_time = cycle_time(start), cycle_time(end)
            if start_time is None or end_time is None or end_time < start_time:
                errors.append(f"{label}: missing or negative timestamp for msg {start.get('attrs', {}).get('msg')}")
            else:
                values.append(end_time - start_time)
        latencies[label] = distribution(values, "cycle")

    payload_sizes = Counter()
    payload_bytes = 0
    first_payload_counts = Counter()
    last_payload_counts = Counter()
    for event in by_kind["payload_last"]:
        value = event.get("attrs", {}).get("bytes")
        if isinstance(value, int) and value >= 0:
            # payload_last.bytes is the cumulative completed message size, not
            # the last packet/beat size.  Exactly one terminal event per message
            # is required; summing duplicate terminals would hide corruption.
            payload_sizes[event["attrs"].get("msg")] = value
            payload_bytes += value
    for event in by_kind["payload_first"]:
        first_payload_counts[event.get("attrs", {}).get("msg")] += 1
    for event in by_kind["payload_last"]:
        last_payload_counts[event.get("attrs", {}).get("msg")] += 1
    for msg in sorted(set(first_payload_counts) | set(last_payload_counts)):
        if not expected_incomplete and first_payload_counts[msg] != 1:
            errors.append(f"msg {msg}: expected exactly one payload_first, got {first_payload_counts[msg]}")
        if not expected_incomplete and last_payload_counts[msg] != 1:
            errors.append(f"msg {msg}: expected exactly one payload_last, got {last_payload_counts[msg]}")
    expected_sizes = {}
    for event in by_kind["doorbell_accepted"]:
        attrs = event.get("attrs", {})
        msg = attrs.get("msg")
        value = attrs.get("payload_bytes")
        try:
            hash(msg)
        except TypeError:
            continue  # identity validation already records a fail-closed error
        if isinstance(value, int) and not isinstance(value, bool):
            expected_sizes[msg] = value
    for msg, expected in expected_sizes.items():
        if msg in payload_sizes and payload_sizes[msg] != expected:
            errors.append(f"msg {msg}: payload bytes {payload_sizes[msg]} != expected {expected}")
    missing_payload = sorted(set(expected_sizes) - set(payload_sizes))
    if missing_payload and not expected_incomplete:
        errors.append(f"messages without payload_last: {missing_payload[:20]}")

    begin = [event for event in by_kind["measurement_begin"]]
    end = [event for event in by_kind["measurement_end"]]
    measurement_cycles = None
    payload_goodput_bits_per_cycle = None
    if len(begin) == len(end) == 1:
        begin_time, end_time = cycle_time(begin[0]), cycle_time(end[0])
        if begin_time is None or end_time is None or end_time <= begin_time:
            errors.append("measurement interval must have positive duration")
        else:
            measurement_cycles = end_time - begin_time
            begin_seq, end_seq = begin[0].get("seq"), end[0].get("seq")
            measured_msgs = {event.get("attrs", {}).get("msg") for event in by_kind["payload_last"]
                             if isinstance(begin_seq, int) and isinstance(end_seq, int)
                             and begin_seq <= event.get("seq", -1) <= end_seq}
            measured_bytes = sum(payload_sizes.get(msg, 0) for msg in measured_msgs)
            payload_goodput_bits_per_cycle = measured_bytes * 8 / measurement_cycles
    elif events and not expected_incomplete:
        errors.append("expected exactly one measurement_begin and one measurement_end")

    committed = {event.get("attrs", {}).get("msg") for event in by_kind["tx_commit"]}
    if committed != set(expected_sizes) and not expected_incomplete:
        errors.append("tx_commit message set differs from doorbell_accepted message set")

    lifecycle = Counter(event.get("attrs", {}).get("action") for event in by_kind["lifecycle"])
    network = Counter(event.get("event") for event in events
                      if isinstance(event, dict) and event.get("event", "").startswith("network_"))
    return {
        "checker_version": CHECKER_VERSION,
        "status": "FAIL" if errors else ("EXPECTED_INCOMPLETE" if expected_incomplete else "PASS"),
        "errors": errors,
        "event_count": len(events),
        "event_counts": dict(sorted(Counter(event.get("event", "") for event in events
                                             if isinstance(event, dict)).items())),
        "messages": {
            "accepted": len(expected_sizes),
            "payload_completed": len(payload_sizes),
            "committed": len(committed),
            "payload_bytes": payload_bytes,
        },
        "latency": latencies,
        "measurement": {
            "cycles": measurement_cycles,
            "duration_ns": measurement_cycles * clock_period_ns if measurement_cycles is not None else None,
            "payload_goodput_bits_per_cycle": payload_goodput_bits_per_cycle,
            "payload_goodput_bits_per_ns": payload_goodput_bits_per_cycle if payload_goodput_bits_per_cycle is not None else None,
            "clock_period_ns": clock_period_ns,
        },
        "network_counts": dict(sorted(network.items())),
        "lifecycle_counts": {str(key): value for key, value in sorted(lifecycle.items())},
        "limitations": ["Cycle metrics are model-time, not achieved hardware clock or wire goodput."],
    }


def validate_event_schema(events: list[dict]) -> list[str]:
    root = Path(__file__).resolve().parents[3] / "experiment-design" / "schema" / "events.schema.json"
    schema = resolve_refs(read_json(root))
    # JSONL is validated as one event per line, rather than as one JSON array.
    event_schema = schema["oneOf"][0]
    errors = []
    for index, event in enumerate(events):
        errors.extend(f"event {index}: {message}" for message in schema_validate(event, event_schema))
    return errors


def validate_run(run_dir: Path, expected_incomplete: bool = False) -> dict:
    """Fail-closed validation of one experiment run's evidence package."""
    errors: list[str] = []
    manifest_path = run_dir / "manifest.json"
    events_path = run_dir / "events.jsonl"
    if not manifest_path.is_file():
        return {"checker_version": CHECKER_VERSION, "status": "FAIL", "errors": ["missing manifest.json"]}
    try:
        manifest = read_json(manifest_path)
    except Exception as exc:
        return {"checker_version": CHECKER_VERSION, "status": "FAIL", "errors": [f"invalid manifest: {exc}"]}
    for key in ("run_id", "experiment_id", "case_id", "status", "source", "harness", "tools", "top", "parameters", "workload", "measurement", "artifacts", "checker"):
        if key not in manifest:
            errors.append(f"manifest missing {key}")
    source = manifest.get("source", {})
    for key in ("git_commit", "git_dirty", "active_source_sha256"):
        if key not in source:
            errors.append(f"manifest.source missing {key}")
    harness = manifest.get("harness", {})
    if "sha256" not in harness or not isinstance(harness.get("files"), dict):
        errors.append("manifest.harness requires sha256 and files")
    workload = manifest.get("workload", {})
    for key in ("messages", "payload_sizes", "qps", "seeds"):
        if key not in workload:
            errors.append(f"manifest.workload missing {key}")
    measurement = manifest.get("measurement", {})
    for key in ("warmup_messages", "measurement_messages", "drain_policy"):
        if key not in measurement:
            errors.append(f"manifest.measurement missing {key}")
    if not events_path.is_file():
        errors.append("missing events.jsonl")
        events = []
    else:
        try:
            events = read_jsonl(events_path)
        except Exception as exc:
            errors.append(str(exc))
            events = []
    listed_events = [item for item in manifest.get("artifacts", []) if item.get("path") == "events.jsonl"]
    if len(listed_events) != 1:
        errors.append("manifest.artifacts must list events.jsonl exactly once")
    elif events_path.is_file() and listed_events[0].get("sha256") != sha256_file(events_path):
        errors.append("events.jsonl SHA-256 mismatch")
    for item in manifest.get("artifacts", []):
        relative = Path(item.get("path", ""))
        if relative.is_absolute() or ".." in relative.parts:
            errors.append(f"artifact path escapes run directory: {item.get('path')}")
            continue
        path = run_dir / relative
        if not path.resolve().is_relative_to(run_dir.resolve()):
            errors.append(f"artifact path escapes run directory: {item.get('path')}")
            continue
        if not path.is_file():
            errors.append(f"missing artifact: {item.get('path')}")
        elif sha256_file(path) != item.get("sha256"):
            errors.append(f"artifact SHA-256 mismatch: {item.get('path')}")

    clock = manifest.get("model_clock_period_ns", 2.0)
    if not isinstance(clock, (int, float)) or clock <= 0:
        errors.append("model_clock_period_ns must be positive")
        clock = 2.0
    oracle = aggregate_events(events, clock, expected_incomplete=expected_incomplete or manifest.get("status") == "EXPECTED_INCOMPLETE")
    errors.extend(oracle["errors"])
    try:
        manifest_schema_root = Path(__file__).resolve().parents[3] / "experiment-design" / "schema" / "run_manifest.schema.json"
        errors.extend(schema_validate(manifest, resolve_refs(read_json(manifest_schema_root))))
        errors.extend(validate_event_schema(events))
    except (ValueError, KeyError, FileNotFoundError) as exc:
        errors.append(f"schema validation error: {exc}")
    if manifest.get("status") in {"PLANNED", "RUNNING", "UNVALIDATED", "FAILED", "CANCELLED", "BLOCKED"}:
        errors.append(f"manifest status {manifest.get('status')} is not independently validated evidence")
    status = "FAIL" if errors else oracle["status"]
    return {
        "checker_version": CHECKER_VERSION,
        "status": status,
        "errors": errors,
        "manifest_path": str(manifest_path),
        "events_sha256": sha256_file(events_path) if events_path.is_file() else None,
        "oracle": oracle,
        "limitations": manifest.get("limitations", []),
    }
