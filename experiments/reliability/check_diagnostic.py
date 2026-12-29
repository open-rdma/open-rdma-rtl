#!/usr/bin/env python3
"""Independent raw-event check of direct-instance M6 and replay handshakes.

Only the rising-edge observer format is accepted. Historical repeated level
samples are not silently collapsed into unique physical lifecycle events.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared/python"))
from openrdma_flow_tb.evidence import read_json, read_jsonl


def bits(value, offset, width):
    return (value >> offset) & ((1 << width) - 1)


def validate(run_dir: Path) -> dict:
    errors = []
    ledger = []
    try:
        events = read_jsonl(run_dir / "events.jsonl")
        trace = read_jsonl(run_dir / "m6-internal.jsonl")
        replay = read_jsonl(run_dir / "replay-lifecycle.jsonl")
        cfg = read_json(run_dir / "config.json")
        if not trace or not replay:
            errors.append("empty M6/replay trace")
        if cfg.get("m6_trace_time_unit") != "2 ns model cycles; sc_time_stamp ps / 2000":
            errors.append("missing trace time-unit contract")
        times = [int(e["cycle"]) for e in trace]
        if any(a >= b for a, b in zip(times, times[1:])):
            errors.append("M6 samples are not unique increasing rising-edge cycles")
        end_time = max(float(e["time"]) for e in events)
        if not times or times[0] != 0 or times[-1] > end_time + 1:
            errors.append("internal/external timestamps disagree")
        qps = cfg["qps"]
        initial = int(cfg["initial_psn"])
        active_samples = [e for e in trace if int(e.get("RST_N", 0)) == 1]
        for idx, qpn in enumerate(qps):
            name = f"window_states_{idx}"
            states = [(int(e["cycle"]), int(e[name], 16)) for e in active_samples if name in e]
            configured = [e for e in events if e["event"] == "configure_qp" and e["attrs"]["qpn"] == qpn]
            if len(configured) != 1 or not any(
                    cycle >= configured[0]["time"] and bits(state, 193, 24) == (initial - 1) & 0xFFFFFF
                    for cycle, state in states):
                errors.append(f"QP {qpn}: no configured initial-ACK witness")
            for cqe in [e for e in events if e["event"] == "cqe" and e["attrs"]["qp"] == qpn]:
                psn = cqe["attrs"]["last_psn"]
                if not any(cycle <= cqe["time"] and ((bits(state, 193, 24) - psn) & 0xFFFFFF) < 0x800000
                           for cycle, state in states):
                    errors.append(f"QP {qpn}: CQE PSN {psn} lacks preceding internal cumulative-ACK witness")
        arrivals = {(e["attrs"]["qp"], e["attrs"]["psn"]): float(e["time"])
                    for e in events if e["event"] == "network_arrival"}
        packet_witnesses = set()
        for sample in active_samples:
            if 1 <= int(sample["window_phase"]) <= 17:
                raw = int(sample["window_packetReg"], 16)
                qp, psn = bits(raw, 177, 24), bits(raw, 153, 24)
                if (qp, psn) in arrivals and sample["cycle"] >= arrivals[qp, psn] - 40:
                    packet_witnesses.add((qp, psn))
        timeout_events = [e for e in events if e["event"] == "rx_error" and e["attrs"].get("code") == 17]
        for event in timeout_events:
            wanted = event["attrs"]
            matches = []
            for sample in active_samples:
                raw = int(sample["window_scanPacketReg"], 16)
                if (sample["window_phase"] == 19 and sample["window_scanValidReg"] == 1
                        and sample["window_scanDisposition"] == 3 and sample["window_scanAgeReg"] == 15
                        and bits(raw, 177, 24) == wanted["qp"] and bits(raw, 153, 24) == wanted["psn"]
                        and 0 <= event["time"] - sample["cycle"] <= 50):
                    matches.append(sample)
            if not matches:
                errors.append("external code17 has no matching internal age15 timeout witness")
        seqs = [e["seq"] for e in replay]
        if seqs != list(range(len(replay))):
            errors.append("lifecycle sequence has missing/duplicate samples")
        allowed = {"replay_allocate_accept", "m9_sent_accept", "replay_retire_accept",
                   "replay_store_retire", "m9_retired_ack_consume"}
        if any(e["event"] not in allowed for e in replay):
            errors.append("observer is a historical level/rule-enable trace, not edge handshakes")
        by_handle = defaultdict(lambda: defaultdict(list))
        slots = {}
        last_ack = {}
        reuse_count = 0
        samples_by_time = {int(e["cycle"]): e for e in trace}
        release_events = [e for e in events if e["event"] == "lifecycle" and e["attrs"].get("action") == "release"]
        for e in replay:
            handle = int(e["handle"])
            slot = handle & 63
            by_handle[handle][e["event"]].append(e)
            if e["cycle"] > end_time:
                errors.append("lifecycle timestamp exceeds external terminal")
            if e["event"] == "replay_allocate_accept":
                if (int(e["allocated_before"]) >> slot) & 1:
                    errors.append("allocate accepted into a physically live replay slot")
                if slot in slots:
                    old = slots[slot]
                    if old not in last_ack or last_ack[old] >= e["cycle"] or handle >> 6 <= old >> 6:
                        errors.append("reused physical slot before full-handle retired ACK or without generation advance")
                    reuse_count += 1
                slots[slot] = handle
            if e["event"] == "replay_store_retire":
                if e.get("ack_handle") != handle or not ((int(e["allocated_before"]) >> slot) & 1):
                    errors.append("store retire lacks live full-handle ownership")
                sample = samples_by_time.get(int(e["cycle"]))
                if sample is None or (int(sample["replay_allocated_after"]) >> slot) & 1:
                    errors.append("store retire handshake did not clear physical allocation bit")
            if e["event"] == "m9_retired_ack_consume":
                last_ack[handle] = e["cycle"]
            ledger.append({"cycle": e["cycle"], "seq": e["seq"], "action": e["event"],
                           "handle": handle, "slot": slot, "generation": handle >> 6})
        sent_keys = set()
        for handle, kinds in by_handle.items():
            for name in allowed:
                if len(kinds[name]) != 1:
                    errors.append(f"handle {handle}: {name} count is not exactly one")
            if any(len(kinds[name]) != 1 for name in allowed):
                continue
            chain = [kinds[name][0] for name in ("replay_allocate_accept", "m9_sent_accept",
                     "replay_retire_accept", "replay_store_retire", "m9_retired_ack_consume")]
            if any(a["seq"] >= b["seq"] or a["cycle"] > b["cycle"] for a, b in zip(chain, chain[1:])):
                errors.append(f"handle {handle}: physical lifecycle order violated")
            raw = int(kinds["m9_sent_accept"][0]["sent_raw_hex"], 16)
            # RetxSentEventHw: qpn24, epoch16, psn24, index18, record32, replay32, token32.
            qp, psn, record, replay_handle = bits(raw, 154, 24), bits(raw, 114, 24), bits(raw, 64, 32), bits(raw, 32, 32)
            sent_keys.add((qp, psn, record))
            matching = [e for e in release_events if (e["attrs"]["qp"], e["attrs"]["psn"], e["attrs"]["record_handle"]) == (qp, psn, record)]
            if replay_handle != handle or len(matching) != 1 or matching[0]["time"] > chain[2]["cycle"]:
                errors.append(f"handle {handle}: no preceding matching external M9 release")
        if len(sent_keys) != len(release_events) or len(by_handle) != len(release_events):
            errors.append("physical replay lifecycle does not match external release count")
        if trace and int(trace[-1].get("replay_allocated_after", -1)) != 0:
            errors.append("physical replay allocations remain at end of drained run")
        return {"status": "FAIL" if errors else "PASS", "errors": errors,
                "scope": "bounded loopback M6 instance/time binding and unique physical replay retirement; no reset claim",
                "m6_samples": len(trace), "packet_binding_witnesses": sorted(packet_witnesses),
                "timeout_witnesses": len(timeout_events), "replay_event_counts": dict(Counter(e["event"] for e in replay)),
                "released_packets": len(release_events), "full_handles": len(by_handle), "slot_reuses": reuse_count,
                "ledger": ledger}
    except (KeyError, IndexError, TypeError, ValueError, OSError) as exc:
        return {"status": "FAIL", "errors": [f"invalid diagnostic evidence: {exc}"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--ledger", type=Path)
    args = parser.parse_args()
    result = validate(args.run_dir)
    if args.ledger and result.get("ledger"):
        with args.ledger.open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=("cycle", "seq", "action", "handle", "slot", "generation"))
            writer.writeheader()
            writer.writerows(result["ledger"])
    result.pop("ledger", None)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["status"] == "PASS" else 1)
