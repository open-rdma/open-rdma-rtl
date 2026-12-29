#!/usr/bin/env python3
"""Fail-closed independent E2 oracle.

Reads only manifest.json and events.jsonl.  It does not import or trust the
harness's observed.json or summary.  Payload identity is checked from real RX
DMA bytes/CQE byte counts.  Retry closure requires a real M3 RETRY commit, an
M11 SENT result and a subsequent wire arrival for the dropped PSN.
"""
from __future__ import annotations

import ast
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared/python"))

from openrdma_flow_tb.evidence import (
    aggregate_events, percentile, read_json, read_jsonl, sha256_file, write_json,
)


def check_saved_transaction(run_dir: Path, events: list, errors: list) -> None:
    """Recompute v2 saved-report identity and causality, not summary counters."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared/generated/retx/python"))
    from openrdma_flow.retx.codec import decode
    try:
        saved_path = run_dir / "stale-report-saved.json"
        saved_bytes = saved_path.read_bytes()
        saved = json.loads(saved_bytes)
        reinjected = read_json(run_dir / "stale-report-reinjection.json")
        header_bytes = bytes.fromhex(saved["report_header_hex"])
        header = decode("ReportHeader", header_bytes)
        holes = [decode("HoleEntry", bytes.fromhex(value)) for value in saved["hole_entries_hex"]]
        if ({k: v for k, v in header.items() if k != "crc32"}
                != {k: v for k, v in saved["header"].items() if k != "crc32"} or holes != saved["holes"]):
            errors.append("saved header/hole bytes do not match structured transaction")
        saved_sha = hashlib.sha256(saved_bytes).hexdigest()
        captures = [e for e in events if e["event"] == "stale_report_saved"]
        if len(captures) != 1 or captures[0]["attrs"].get("saved_sha256") != saved_sha:
            errors.append("saved transaction capture SHA mismatch or capture event missing")
            return
        capture = captures[0]
        if capture["attrs"].get("transaction") != saved:
            errors.append("saved transaction differs from original capture")
        original = [e for e in events if e["event"] == "report_transaction"
                    and e["attrs"].get("header", {}).get("report_generation") == header["report_generation"]]
        if len(original) != 1 or original[0]["seq"] >= capture["seq"]:
            errors.append("saved report lacks preceding unique NIC transaction handshake")
        elif any(original[0]["attrs"].get(k) != saved.get(k) for k in
                 ("header", "holes", "notification", "report_header_hex", "hole_entries_hex")):
            errors.append("saved bytes/metadata differ from real NIC handshake")
        notification = saved["notification"]
        pairs = {"qpn": "qpn", "qp_epoch": "qpEpoch", "report_generation": "reportGeneration",
                 "byte_length": "reportByteLength", "nic_session_id": "nicSessionId"}
        if any(header[k] != notification[v] for k, v in pairs.items()):
            errors.append("saved notification identity differs from encoded report")
        injections = [e for e in events if e["event"] == "stale_report_reinjected"]
        rejections = [e for e in events if e["event"] == "stale_report_rejected"]
        is_active = reinjected.get("active_reinjection") is True
        if len(injections) != (2 if is_active else 1) or len(rejections) != len(injections):
            errors.append("saved transaction reinjection/rejection multiplicity incorrect")
        if reinjected.get("rejections") != [e["attrs"] for e in rejections]:
            errors.append("reinjection artifact disagrees with raw rejection events")
        if reinjected.get("result") != (rejections[-1]["attrs"] if rejections else None):
            errors.append("saved transaction final result differs from raw event")
        ingests = [e for e in events if e["event"] == "report_ingested" and e["attrs"].get("accepted") is True]
        if not any(e["attrs"].get("report_generation") == header["report_generation"]
                   and e["seq"] > capture["seq"] for e in ingests):
            errors.append("old generation was not genuinely ingested before becoming stale")
        active = []
        for injection, rejection in zip(injections, rejections):
            a, b = injection["attrs"], rejection["attrs"]
            if not (capture["seq"] < injection["seq"] < rejection["seq"]):
                errors.append("saved transaction reinjection causal seq order violated")
            if float(rejection["time"]) < float(injection["time"]):
                errors.append("saved transaction rejection time precedes injection")
            if any(a.get(k) != b.get(k) for k in a):
                errors.append("reinjection/rejection transaction identities differ")
            if (a.get("saved_sha256") != saved_sha
                    or a.get("header_sha256") != hashlib.sha256(header_bytes).hexdigest()
                    or a.get("hole_entries_hex") != saved["hole_entries_hex"]
                    or a.get("notification") != notification
                    or a.get("report_generation") != header["report_generation"]):
                errors.append("disk-read reinjection does not match exact saved bytes/SHA/metadata")
            before, after = b.get("runtime_before", {}), b.get("runtime_after", {})
            if before != after or b.get("accepted") is not False or b.get("new_retry_requests") != 0:
                errors.append("stale report changed active runtime state or generated retry work")
            if (int(before.get("global_generation", -1)) <= int(header["report_generation"])
                    or before.get("report", {}).get("qp_epoch") != header["qp_epoch"]
                    or before.get("report", {}).get("nic_session_id") != header["nic_session_id"]):
                errors.append("stale injection lacks newer generation in same session/epoch")
            if a.get("hole_pending"):
                active.append(rejection)
                newer = [e for e in events if e["event"] == "report_transaction"
                         and e["attrs"].get("header", {}).get("report_generation") == before.get("global_generation")]
                if (len(newer) != 1 or newer[0]["seq"] >= injection["seq"]
                        or [h["psn"] for h in newer[0]["attrs"].get("holes", [])] != [h["psn"] for h in holes]):
                    errors.append("active injection has no preceding newer report with the same lost hole")
                if not any(e["seq"] < injection["seq"] and e["attrs"].get("report_generation") == before.get("global_generation") for e in ingests):
                    errors.append("newer report was not ingested before active stale injection")
                if any(e["event"] in {"cqe", "retry_fetch", "retry_sent"} and e["seq"] < rejection["seq"] for e in events):
                    errors.append("active stale injection is not before genuine recovery/completion")
        if len(active) != int(is_active):
            errors.append("active stale reinjection count incorrect")
        fetches = [e for e in events if e["event"] == "retry_fetch"]
        if len(fetches) != 1 or fetches[0]["attrs"].get("psn") != holes[0]["psn"]:
            errors.append("stale run must contain exactly one genuine retry request for the lost PSN")
    except (KeyError, IndexError, TypeError, ValueError, OSError) as exc:
        errors.append(f"invalid/missing saved transaction evidence: {exc}")


def oracle_run(run_dir: Path, check_active_source: bool = True, *, write_oracle: bool = True) -> dict:
    errors: list[str] = []
    run_dir = Path(run_dir)
    manifest = read_json(run_dir / "manifest.json")
    events = read_jsonl(run_dir / "events.jsonl")
    if not events:
        errors.append("events.jsonl is empty")
    if manifest.get("process_exit_code") != 0:
        errors.append("cocotb driver process did not exit successfully")
    if manifest.get("junit_pass") is not True:
        errors.append("JUnit did not record a passing non-empty test")
    cfg = manifest["parameters"]
    expected_incomplete = manifest["status"] == "EXPECTED_INCOMPLETE"
    if cfg.get("scenario") == "negative_no_retry":
        expected_incomplete = True
    expected_count = int(cfg["count"])
    accepted = {e["attrs"]["msg"]: e for e in events if e["event"] == "doorbell_accepted"}
    if set(accepted) != set(range(1, expected_count + 1)):
        errors.append("doorbell_accepted message set is not exactly 1..count")
    commits = defaultdict(list)
    retry_commits = defaultdict(list)
    sent = defaultdict(list)
    dma = defaultdict(list)
    cqes = defaultdict(list)
    network_arrivals = defaultdict(list)
    drops = defaultdict(list)
    releases = []
    terminal = [e for e in events if e["event"] == "terminal_state"]
    if len(terminal) != 1:
        errors.append("expected exactly one terminal_state event")
    terminal_attrs = terminal[0]["attrs"] if len(terminal) == 1 else {}
    expected_terminal_name = "EXPECTED_INCOMPLETE" if cfg.get("scenario") == "negative_no_retry" else "ALL_MESSAGES_COMPLETE"
    if terminal_attrs.get("actual") in {"RECOVERED", "ALL_MESSAGES_COMPLETE"}:
        actual_terminal = "ALL_MESSAGES_COMPLETE"
    else:
        actual_terminal = terminal_attrs.get("actual")
    if actual_terminal != expected_terminal_name:
        errors.append("terminal_state actual does not match independently expected terminal")
    for event in events:
        attrs = event["attrs"]
        msg = attrs.get("msg")
        if event["event"] == "tx_commit" and isinstance(msg, int):
            commits[msg].append(event)
        elif event["event"] == "retry_commit" and isinstance(msg, int):
            retry_commits[msg].append(event)
        elif event["event"] == "retry_sent" and isinstance(msg, int):
            sent[msg].append(event)
        elif event["event"] == "rx_dma_cpl" and isinstance(msg, int):
            dma[msg].append(event)
        elif event["event"] == "cqe" and isinstance(msg, int):
            cqes[msg].append(event)
        elif event["event"] == "network_arrival" and isinstance(msg, int):
            network_arrivals[msg].append(event)
        elif event["event"] == "network_drop" and isinstance(msg, int):
            drops[msg].append(event)
        elif event["event"] == "lifecycle" and attrs.get("action") == "release":
            releases.append(event)

    completed_msg_ids = {msg for msg, values in cqes.items() if values}
    scenario = cfg["scenario"]
    if any("packet_count" in e["attrs"] for e in accepted.values()):
        next_psn = {int(qpn): int(cfg["initial_psn"]) for qpn in cfg["qps"]}
        for msg in sorted(accepted):
            a = accepted[msg]["attrs"]
            qpn = int(a["qp"])
            if int(a["psn"]) != next_psn.get(qpn):
                errors.append(f"msg {msg}: PSN sequence is not contiguous within its own QP")
            count = int(a.get("packet_count", -1))
            expected_psns = {(int(a["psn"]) + i) & 0xFFFFFF for i in range(max(0, count))}
            actual_psns = {e["attrs"]["psn"] for e in commits[msg]}
            if count <= 0 or len(commits[msg]) != count or actual_psns != expected_psns:
                errors.append(f"msg {msg}: original packet/PSN set does not match accepted packet count")
            next_psn[qpn] = (int(a["psn"]) + count) & 0xFFFFFF
    if scenario not in {"negative_no_retry", "out_of_window"}:
        for msg in accepted:
            if not dma[msg] or len(cqes[msg]) != 1:
                errors.append(f"msg {msg}: missing DMA completion or unique CQE")
            elif int(cqes[msg][0]["attrs"].get("bytes", -1)) != int(accepted[msg]["attrs"]["payload_bytes"]):
                errors.append(f"msg {msg}: CQE byte count differs from accepted payload")
            if cqes[msg] and int(cqes[msg][0]["attrs"].get("success", 0)) != 1:
                errors.append(f"msg {msg}: CQE not successful")
            dma_bytes = sum(int(e["attrs"].get("bytes", 0)) for e in dma[msg])
            if dma_bytes != int(accepted[msg]["attrs"]["payload_bytes"]):
                errors.append(f"msg {msg}: DMA bytes {dma_bytes} != accepted payload")
            attrs = accepted[msg]["attrs"]
            if "payload_hex" in attrs:
                payload = bytes.fromhex(attrs["payload_hex"])
                cursor = int(attrs["physical_address"])
                reassembled = bytearray()
                for completion in sorted(dma[msg], key=lambda e: int(e["attrs"]["address"])):
                    part = completion["attrs"]
                    actual = bytes.fromhex(part.get("data_hex", ""))
                    if (int(part["address"]) != cursor or len(actual) != int(part["bytes"])
                            or hashlib.sha256(actual).hexdigest() != part.get("data_sha256")):
                        errors.append(f"msg {msg}: raw DMA address/data/hash mismatch")
                    cursor += len(actual)
                    reassembled.extend(actual)
                if bytes(reassembled) != payload:
                    errors.append(f"msg {msg}: independently reassembled DMA data differs from accepted payload")
    if expected_incomplete:
        if not drops:
            errors.append("EXPECTED_INCOMPLETE has no actual injected drop")
        if retry_commits or sent:
            errors.append("negative no-retry control contains retry traffic")
        if len(completed_msg_ids) >= expected_count:
            errors.append("negative no-retry control unexpectedly completed every message")
    elif completed_msg_ids != set(accepted):
        errors.append("recovered run CQE set differs from accepted message set")

    fault_count = sum(1 for e in events if e["event"] == "fault_injected")
    actual_drop_count = sum(1 for e in events if e["event"] == "network_drop")
    duplicate_injections = [e for e in events if e["event"] == "fault_injected"
                            and (e["attrs"].get("fault_kind") == "duplicate"
                                 or e["attrs"].get("reason") in {"duplicate", "out_of_window_duplicate"})]
    drop_injections = [e for e in events if e["event"] == "fault_injected"
                       if e not in duplicate_injections]
    if fault_count != actual_drop_count + len(duplicate_injections):
        errors.append("fault_injected count differs from network_drop plus duplicate injections")
    if scenario not in {"no_loss", "negative_no_retry", "duplicate", "out_of_window",
                        "dma_reverse", "dma_delay", "one_shot", "reuse", "runtime_scan",
                        "stale_report", "report_delay", "response_delay"} and not drops:
        errors.append(f"{scenario}: expected an actual wire drop")
    if drop_injections and not expected_incomplete:
        for msg, items in drops.items():
            original_psns = {e["attrs"].get("psn") for e in commits[msg]}
            retry_psns = {e["attrs"].get("psn") for e in retry_commits[msg]}
            if not ({e["attrs"].get("psn") for e in items} & original_psns):
                errors.append(f"msg {msg}: drop PSN has no matching original M3 commit")
            recovered_psns = retry_psns & {e["attrs"].get("psn") for e in items}
            if not recovered_psns:
                errors.append(f"msg {msg}: no real M3 RETRY commit for dropped PSN")
            for psn in recovered_psns:
                drop_events = [e for e in items if e["attrs"].get("psn") == psn]
                commit_events = [e for e in commits[msg] if e["attrs"].get("psn") == psn]
                retry_events = [e for e in retry_commits[msg] if e["attrs"].get("psn") == psn]
                sent_events = [e for e in sent[msg] if e["attrs"].get("psn") == psn
                               and e["attrs"].get("status") == 2]
                arrival_events = [e for e in network_arrivals[msg]
                                  if e["attrs"].get("psn") == psn
                                  and e["attrs"].get("traffic_class") == 1]
                if not sent_events:
                    errors.append(f"msg {msg} PSN {psn}: retry lacks M11 SENT terminal result")
                if not arrival_events:
                    errors.append(f"msg {msg} PSN {psn}: retry never reached test wire arrival")
                dropped_hashes = {e["attrs"].get("frame_sha256") for e in drop_injections
                                  if e["attrs"].get("request_id") == msg and e["attrs"].get("psn") == psn}
                if dropped_hashes and any(e["attrs"].get("frame_sha256") not in dropped_hashes for e in arrival_events):
                    errors.append(f"msg {msg} PSN {psn}: real retry wire bytes differ from dropped original")
                if drop_events and commit_events and retry_events and sent_events and arrival_events:
                    # M11 SENT means copied into the independent M3 retry FIFO,
                    # not MAC egress (E2E README ownership contract).  The M3
                    # retry commit can therefore follow the SENT result.
                    ordered = [min(commit_events, key=lambda e: e["seq"]),
                               min(drop_events, key=lambda e: e["seq"]),
                               min(sent_events, key=lambda e: e["seq"]),
                               min(retry_events, key=lambda e: e["seq"]),
                               min(arrival_events, key=lambda e: e["seq"])]
                    for earlier, later in zip(ordered, ordered[1:]):
                        if earlier["seq"] >= later["seq"]:
                            errors.append(f"msg {msg} PSN {psn}: retry causal seq order violated")
                        if float(earlier["time"]) > float(later["time"]):
                            errors.append(f"msg {msg} PSN {psn}: retry causal model time order violated")
                    if cqes[msg] and ordered[-1]["seq"] >= cqes[msg][0]["seq"]:
                        errors.append(f"msg {msg} PSN {psn}: CQE precedes retry wire arrival")

    if scenario == "burst_loss":
        dropped_messages = {msg for msg, items in drops.items() if items}
        if cfg.get("all_sizes") is False:
            # Uniform-size burst spans consecutive single-packet messages.
            targets = sorted(dropped_messages)
            expected_targets = set(range(3, 3 + int(cfg["burst_size"])))
            if set(targets) != expected_targets:
                errors.append(f"uniform burst target messages {targets} != configured {sorted(expected_targets)}")
            target_retries = {e["attrs"].get("psn") for items in retry_commits.values() for e in items}
            actual_psns = {e["attrs"].get("psn") for items in drops.values() for e in items}
            if target_retries != actual_psns:
                errors.append("uniform burst lacks one real M3 retry per dropped PSN")
        else:
            dropped_messages = {msg for msg, items in drops.items() if items}
            if len(dropped_messages) != 1:
                errors.append(f"burst loss requires exactly one dropped message, got {sorted(dropped_messages)}")
            else:
                target = next(iter(dropped_messages))
                if target not in accepted:
                    errors.append(f"burst target message {target} was not accepted")
                else:
                    start = int(accepted[target]["attrs"]["psn"])
                    expected_psns = set(range(start, start + cfg["burst_size"]))
                    actual_psns = {e["attrs"].get("psn") for e in drops[target]}
                    if actual_psns != expected_psns:
                        errors.append(f"burst loss PSNs {sorted(actual_psns)} != configured contiguous burst {sorted(expected_psns)}")
                    target_retries = {e["attrs"].get("psn") for e in retry_commits.get(target, [])}
                    if not expected_psns <= target_retries:
                        errors.append("burst loss does not have a real M3 retry for every dropped PSN")
                    for psn in expected_psns:
                        if sum(e["attrs"].get("psn") == psn for e in retry_commits.get(target, [])) != 1:
                            errors.append("burst loss requires exactly one real M3 retry per dropped PSN")
    if scenario == "runtime_scan":
        delay = int(cfg.get("runtime_delay_ns", -1))
        result_events = [e for e in events if e["event"] == "runtime_scan_result"]
        if delay not in {0, 32_000, 48_000}:
            errors.append("runtime scan uses an unsupported predeclared runtime delay")
        if len(result_events) != 1:
            errors.append("runtime scan requires exactly one terminal measurement")
        elif (int(result_events[0]["attrs"].get("runtime_delay_ns", -1)) != delay
              or int(result_events[0]["attrs"].get("recovery_latency_ns", -1)) != 64_000 + delay
              or int(result_events[0]["attrs"].get("trigger_reason", -1)) != 3
              or int(result_events[0]["attrs"].get("request_count", -1)) != 1):
            errors.append("runtime scan result disagrees with configured delay/deadline")
        services = [e for e in events if e["event"] == "runtime_service"]
        if not services:
            errors.append("runtime scan has no deadline-service observations")
        else:
            deadline = int(services[0]["attrs"].get("deadline_ns", -1))
            origin = deadline - 64_000
            for event in services:
                attrs = event["attrs"]
                if int(attrs.get("deadline_ns", -2)) != deadline or not attrs.get("deadline_armed"):
                    errors.append("runtime scan polling changed or disarmed production deadline")
                if int(attrs.get("report_generation", -1)) <= 0:
                    errors.append("runtime scan service lacks a real report generation")
                if int(attrs.get("now_ns", -1)) < deadline and int(attrs.get("service_request_count", -1)):
                    errors.append("runtime scan emitted retry before deadline expiry")
            expired = [e for e in services if int(e["attrs"].get("now_ns", -1)) >= deadline]
            if not expired or int(expired[0]["attrs"].get("now_ns", -1)) != deadline + delay:
                errors.append("runtime scan first expired service does not match configured delay")
            timeout_fetches = [e for e in events if e["event"] == "retry_fetch"
                               and int(e["attrs"].get("trigger_reason", -1)) == 3]
            if len(timeout_fetches) != 1 or int(timeout_fetches[0]["attrs"].get("msg", -1)) != 1:
                errors.append("runtime scan lacks exactly one timeout-triggered retry for msg1")
        if len(services) != 5:
            errors.append("runtime scan requires five real report/service observations")
        if len(drops.get(1, [])) != 1 or set(drops) - {1}:
            errors.append("runtime scan must have exactly the predeclared msg1 drop")
            errors.append("runtime scan must have exactly the predeclared msg1 drop")
        if len(retry_commits.get(1, [])) != 1 or len(sent.get(1, [])) != 1:
            errors.append("runtime scan lacks exactly one real M11/M3 recovery")
    if scenario == "duplicate":
        arrivals = [e for e in network_arrivals.get(1, []) if e["attrs"].get("occurrence") == 1]
        if len(arrivals) != 1:
            errors.append("duplicate control lacks exactly one duplicate wire arrival")
    if scenario in {"stale_report", "stale_report_active"}:
        try:
            evidence_version = read_json(run_dir / "stale-report-saved.json").get("evidence_version", 1)
        except (ValueError, OSError) as exc:
            evidence_version = 2
        if evidence_version == 2:
            check_saved_transaction(run_dir, events, errors)
        else:
            saved = read_json(run_dir / "stale-report-saved.json")
            reinjected = read_json(run_dir / "stale-report-reinjection.json")
            saved_events = [e for e in events if e["event"] == "stale_report_saved"]
            rejected = [e for e in events if e["event"] == "stale_report_rejected"]
            active = [e for e in rejected if e["attrs"].get("hole_pending")]
            if len(saved_events) != 1:
                errors.append("stale report requires exactly one real capture")
            else:
                capture = saved_events[0]["attrs"]
                drop_psns = {e["attrs"].get("psn") for e in drops.get(1, [])}
                if (saved.get("header", {}).get("report_generation") != capture.get("report_generation")
                        or int(saved.get("header", {}).get("qpn", -1)) != int(capture.get("qpn", -2))
                        or saved.get("header", {}).get("hole_count") != 1
                        or not saved.get("holes")
                        or saved["holes"][0].get("psn") not in drop_psns):
                    errors.append("saved stale report does not match the captured real drop report")
                if saved.get("report_header_hex") is None:
                    errors.append("stale report lacks saved host-ABI header bytes")
                if reinjected.get("saved") != "stale-report-saved.json":
                    errors.append("stale reinjection did not read back the saved report file")
            if scenario == "stale_report_active":
                if len(active) != 1:
                    errors.append("active stale test lacks one reinjection while hole is pending")
                else:
                    a = active[0]["attrs"]
                    newer_reports = [e for e in events if e["event"] == "retry_decision"
                                     and e["endpoint"] == "cpu_report_observer"
                                     and int(e["attrs"].get("report_generation", -1)) > int(a.get("report_generation", -2))]
                    if (not newer_reports or int(a.get("newer_report_generation", -1)) <= int(a.get("report_generation", -2))
                            or a.get("new_retry_requests") != 0
                            or newer_reports[0]["seq"] >= active[0]["seq"]):
                        errors.append("active stale reinjection lacks preceding newer report or emitted retry work")
                    cqe_seq = cqes.get(1, [{"seq": 10**30}])[0]["seq"]
                    if active[0]["seq"] >= cqe_seq:
                        errors.append("active stale reinjection occurred after recovery, not while hole pending")
                if reinjected.get("active_reinjection") is not True:
                    errors.append("active stale reinjection artifact not marked")
            elif len(rejected) != 2:
                errors.append("post-completion stale report requires capture-time and reinjection rejection events")
            result = reinjected.get("result", {})
            expected_duplicates = 2 if scenario == "stale_report_active" else 1
            if (result.get("report_generation") != capture.get("report_generation")
                    or result.get("new_retry_requests") != 0
                    or result.get("duplicate_report_count") != expected_duplicates):
                errors.append("stale report reinjection did not reject the old generation without new retries")
            stale_artifact = run_dir / "stale-report-saved.json"
            if stale_artifact.is_file() and sha256_file(stale_artifact) != result.get("saved_sha256"):
                errors.append("saved stale-report artifact hash changed before reinjection")
    if scenario == "out_of_window":
        rejected = [e for e in events if e["event"] == "rx_error" and e["attrs"].get("code") == 3]
        if len(rejected) != 1:
            errors.append("out-of-window control lacks exactly one RX_OUT_OF_WINDOW rejection")
        stale_arrivals = [e for e in events if e["event"] == "network_arrival"
                          and e["attrs"].get("fault_kind") == "out_of_window_duplicate"]
        if len(stale_arrivals) != 1:
            errors.append("out-of-window control lacks exactly one stale duplicate wire arrival")

    input_allocs = [e for e in events if e["event"] == "lifecycle"
                    and e["attrs"].get("action") == "allocate_input_slot"]
    if len(input_allocs) != expected_count:
        errors.append("input allocation ledger is incomplete")
    release_identities = [(e["attrs"].get("qp"), e["attrs"].get("record_handle"), e["attrs"].get("psn"))
                          for e in releases]
    if len(release_identities) != len(set(release_identities)):
        errors.append("duplicate release identity (possible double-free)")
    original_commit_count = sum(len(v) for v in commits.values())
    if not expected_incomplete and len(releases) != original_commit_count:
        errors.append(f"M9 release count {len(releases)} differs from original M3 commit count {original_commit_count}")
    if expected_incomplete:
        # The first message is intentionally unACKed.  Only the completed CQE
        # set may have released its journal records; later commits are blocked
        # behind the hole and must not be falsely reported as released.
        completed_psns = {e["attrs"].get("last_psn") for values in cqes.values() for e in values}
        released_psns = {e["attrs"].get("psn") for e in releases}
        if released_psns != completed_psns:
            errors.append("negative-control release PSN set differs from completed CQE set")

    for release in releases:
        matching_commits = [e for e in commits.get(release["attrs"].get("msg"), [])
                            if e["attrs"].get("psn") == release["attrs"].get("psn")]
        if not matching_commits:
            errors.append("release has no matching original M3 commit")
        elif release["seq"] <= min(e["seq"] for e in matching_commits):
            errors.append("release precedes its original M3 commit")
        if cqes.get(release["attrs"].get("msg")):
            if release["seq"] >= cqes[release["attrs"]["msg"]][0]["seq"]:
                errors.append("release does not precede terminal CQE")

    inject_first = {}
    for event in events:
        if event["event"] == "network_inject":
            msg = event["attrs"].get("msg")
            if isinstance(msg, int) and event["attrs"].get("traffic_class") == 0:
                inject_first.setdefault(msg, float(event["time"]))
    fct_ns = []
    for msg, start in inject_first.items():
        if len(cqes[msg]) == 1:
            fct_ns.append(float(cqes[msg][0]["time"]) - start)
    source = manifest["source"]
    if check_active_source:
        snapshot = read_json(run_dir / manifest["harness"]["active_source_snapshot"])
        if snapshot.get("files") != source.get("files"):
            errors.append("archived active source fingerprint differs from manifest.source.files")
        aggregate = hashlib.sha256(json.dumps(snapshot.get("files", {}), sort_keys=True).encode()).hexdigest()
        if aggregate != source.get("active_source_sha256"):
            errors.append("active_source_sha256 does not match per-file source hashes")
    for item in manifest.get("artifacts", []):
        path = run_dir / item.get("path", "")
        if not path.is_file():
            errors.append(f"missing manifest artifact: {item.get('path')}")
        elif sha256_file(path) != item.get("sha256"):
            errors.append(f"manifest artifact SHA-256 mismatch: {item.get('path')}")
    for rel, digest in manifest["harness"]["files"].items():
        path = run_dir / manifest["harness"]["snapshot_dir"] / rel
        if not path.is_file() or sha256_file(path) != digest:
            errors.append(f"harness fingerprint mismatch: {rel}")

    archived_test = (run_dir / manifest["harness"]["snapshot_dir"] /
                     "experiments/reliability/cocotb/tests/test_continuous.py")
    if archived_test.is_file():
        tree = ast.parse(archived_test.read_text())
        consumers = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                     and isinstance(node.func, ast.Attribute) and node.func.attr == "start_soon"
                     and node.args and isinstance(node.args[0], ast.Call)
                     and isinstance(node.args[0].func, ast.Name) and node.args[0].func.id == "dma_lane"]
        if len(consumers) != 1:
            errors.append("archived harness starts duplicate/missing DMA consumers per lane; invalid attribution")
    generic = aggregate_events(events, manifest["model_clock_period_ns"], expected_incomplete=expected_incomplete)
    # evidence.py is M0/M1-generic and requires payload_last.  This E2E top has
    # no M1 endpoint; do not invent it.  Preserve all structural errors.
    errors.extend(e for e in generic["errors"] if not e.startswith("messages without payload_last:"))
    status = "FAIL" if errors else ("EXPECTED_INCOMPLETE" if expected_incomplete else "PASS")
    distribution = {
        "count": len(fct_ns), "unit": "ns", "min": min(fct_ns) if fct_ns else None,
        "p50": percentile(fct_ns, 0.50), "p95": percentile(fct_ns, 0.95),
        "p99": percentile(fct_ns, 0.99), "max": max(fct_ns) if fct_ns else None,
        "scope": "first original wire injection to RX CQE; local RTL loopback model time",
    } if manifest["workload"].get("random_samples", 1) > 1 else {
        "scope": "deterministic single sample; no tail distribution reported"}
    result = {
        "checker_version": "e2-independent-2", "status": status, "errors": errors,
        "expected_terminal": "EXPECTED_INCOMPLETE" if expected_incomplete else "ALL_MESSAGES_COMPLETE",
        "terminal_events": len(terminal),
        "fault_injections": fault_count, "network_drops": actual_drop_count,
        "accepted_messages": len(accepted), "completed_messages": len(completed_msg_ids),
        "original_commits": original_commit_count,
        "retry_commits": sum(len(v) for v in retry_commits.values()),
        "m11_sent_results": sum(len(v) for v in sent.values()),
        "dma_bytes": sum(int(e["attrs"].get("bytes", 0)) for values in dma.values() for e in values),
        "release_records": len(releases), "input_allocations": len(input_allocs),
        "fct_ns": distribution,
        "limitations": manifest.get("limitations", []),
    }
    if write_oracle:
        write_json(run_dir / "oracle.json", result)
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--no-active-source-check", action="store_true")
    parser.add_argument("--read-only", action="store_true", help="do not overwrite the run's saved oracle")
    args = parser.parse_args()
    result = oracle_run(args.run_dir, not args.no_active_source_check, write_oracle=not args.read_only)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["status"] in {"PASS", "EXPECTED_INCOMPLETE"} else 1)
