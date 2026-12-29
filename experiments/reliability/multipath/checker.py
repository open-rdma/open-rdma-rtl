#!/usr/bin/env python3
"""Independent checker for E2-MP routed64 TSV evidence.

This module deliberately imports neither ns-3, routed64_runner, nor any other
experiment harness.  It reads the exported frames/routes, raw event TSV, and
(optionally) the harness JSON only to cross-check reported counters.  All
metrics returned here are recomputed from the raw TSV and original frame bytes.

Byte convention: Ethernet(14) + IPv4(20) + UDP/MRC/payload.  Thus wire_bytes
is IPv4 total length and payload_bytes excludes the 20-byte IPv4 header.
Network-scope only: these checks do not demonstrate RTL RX or closed-loop ECN.
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

EVENT_FIELDS = ["kind", "id", "time_ps", "link", "detail", "ttl", "ecn", "dst"]
LINKS = 81
PATHS = 64
MASK64 = (1 << 64) - 1
FAIRNESS_FORMULA = (
    "J(x_0..x_63) = (sum_p x_p)^2 / (64 * sum_p x_p^2); "
    "J=1 for all-zero input (no traffic), otherwise computed directly"
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _integer(value: object, context: str) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"{context}: expected an integer, got {value!r}") from exc


def payload_hash(data: bytes) -> str:
    """Unsigned 64-bit FNV-1a, returned as a decimal string."""
    value = 14695981039346656037
    for byte in data:
        value = ((value ^ byte) * 1099511628211) & MASK64
    return str(value)


def checksum(data: bytes, offset: int = 14) -> int:
    """IPv4 header checksum; zero means the header checksum is valid."""
    total = sum(int.from_bytes(data[i:i + 2], "big")
                for i in range(offset, offset + 20, 2))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def link_name(link: int) -> str:
    _require(0 <= link < LINKS, f"invalid link index {link}")
    if link == 0:
        return "source->leaf (SHARED)"
    if link < 9:
        return f"leaf->A[{link - 1}]"
    if link < 73:
        return f"A[{(link - 9) // 8}]->B[{(link - 9) % 8}]"
    return f"B[{link - 73}]->receiver (SHARED across i)"


def expected_links(path: int) -> list[int]:
    _require(0 <= path < PATHS, f"invalid path index {path}")
    return [1 + path // 8, 9 + path, 73 + path % 8]


def jain_fairness(values: list[int]) -> float:
    _require(len(values) == PATHS, "Jain fairness requires all 64 paths")
    _require(all(isinstance(value, int) and value >= 0 for value in values),
            "Jain fairness inputs must be non-negative integers")
    total = sum(values)
    squares = sum(value * value for value in values)
    if total == 0:
        return 1.0
    return total * total / (PATHS * squares)


def _rows(path: Path, *, header: str | None = None) -> list[list[str]]:
    try:
        lines = path.read_text().splitlines()
    except OSError as exc:
        raise RuntimeError(f"cannot read {path}: {exc}") from exc
    rows = [line.split() for line in lines if line.strip()]
    if rows and rows[0][0] == header:
        rows = rows[1:]
    return rows


def _read_inputs(frames_path: Path, routes_path: Path) -> tuple[list[dict], dict[int, int]]:
    route_rows = _rows(routes_path, header="destination_ipv4_uint")
    routes: dict[int, int] = {}
    for index, row in enumerate(route_rows, 2):
        _require(len(row) == 2, f"routes line {index}: expected destination and path")
        destination = _integer(row[0], f"routes line {index} destination")
        path = _integer(row[1], f"routes line {index} path")
        _require(0 <= destination <= 0xFFFFFFFF, f"routes line {index}: destination out of range")
        _require(destination not in routes, f"duplicate route destination {destination}")
        routes[destination] = path
    _require(len(routes) == PATHS, "routes must contain exactly 64 unique destinations")
    _require(set(routes.values()) == set(range(PATHS)), "routes must cover paths 0..63 exactly once")

    frames: list[dict] = []
    original_ids: set[int] = set()
    for index, row in enumerate(_rows(frames_path, header="id"), 2):
        _require(len(row) == 5, f"frames line {index}: expected five columns")
        original_id = _integer(row[0], f"frames line {index} id")
        _integer(row[1], f"frames line {index} time_ps")
        _integer(row[2], f"frames line {index} channel")
        path = _integer(row[3], f"frames line {index} expected_path")
        _require(original_id not in original_ids, f"duplicate original frame id {original_id}")
        original_ids.add(original_id)
        _require(0 <= path < PATHS, f"frame {original_id}: invalid path {path}")
        try:
            frame = bytes.fromhex(row[4])
        except ValueError as exc:
            raise RuntimeError(f"frame {original_id}: invalid frame hex") from exc
        _require(len(frame) >= 42, f"frame {original_id}: Ethernet/IPv4/UDP frame too short")
        _require(frame[12:14] == b"\x08\x00" and frame[14] == 0x45 and frame[23] == 17,
                f"frame {original_id}: expected Ethernet/IPv4/UDP")
        ip_length = int.from_bytes(frame[16:18], "big")
        _require(20 <= ip_length <= len(frame) - 14, f"frame {original_id}: invalid IPv4 total length")
        _require(ip_length == len(frame) - 14, f"frame {original_id}: IP length/frame length mismatch")
        _require(int.from_bytes(frame[20:22], "big") & 0x3FFF == 0,
                f"frame {original_id}: fragmented IPv4 frames are not supported")
        _require(frame[23] == 17, f"frame {original_id}: IPv4 protocol is not UDP")
        _require(checksum(frame) == 0, f"frame {original_id}: invalid source IPv4 checksum")
        destination = int.from_bytes(frame[30:34], "big")
        _require(routes.get(destination) == path,
                f"frame {original_id}: independent destination/path route mismatch")
        frames.append({
            "id": original_id, "time_ps": int(row[1]), "path": path, "frame": frame,
            "wire_bytes": ip_length, "payload_bytes": ip_length - 20,
            "ttl": frame[22], "ecn": frame[15] & 3, "dst": destination,
            "payload_hash": payload_hash(frame[34:14 + ip_length]),
        })
    _require(bool(frames), "frame file is empty")
    _require({frame["path"] for frame in frames} == set(range(PATHS)),
            "input frames must exercise all 64 paths")
    return frames, routes


def _read_events(frames_path: Path) -> list[dict]:
    _require(frames_path.is_file(), f"missing event TSV {frames_path}")
    with frames_path.open(newline="") as stream:
        reader = csv.reader(stream, delimiter="\t")
        try:
            header = next(reader)
        except StopIteration as exc:
            raise RuntimeError("event TSV is empty") from exc
        _require(header == EVENT_FIELDS, "unexpected event schema")
        events: list[dict] = []
        last_time = -1
        for line_number, row in enumerate(reader, 2):
            _require(len(row) == len(EVENT_FIELDS), f"events line {line_number}: wrong column count")
            event = dict(zip(EVENT_FIELDS, row))
            now = _integer(event["time_ps"], f"events line {line_number} time_ps")
            _require(now >= last_time, "events are not chronological")
            last_time = now
            event["id"] = _integer(event["id"], f"events line {line_number} id")
            event["time_ps"] = now
            event["link"] = _integer(event["link"], f"events line {line_number} link")
            if event["kind"] not in {"occupancy"}:
                event["ttl"] = _integer(event["ttl"], f"events line {line_number} ttl")
                event["ecn"] = _integer(event["ecn"], f"events line {line_number} ecn")
                event["dst"] = _integer(event["dst"], f"events line {line_number} dst")
            events.append(event)
    return events


def _fairness_metrics(paths: list[dict]) -> dict:
    metrics = {}
    for metric in ("sent_packets", "delivered_packets", "sent_wire_bytes", "delivered_wire_bytes"):
        values = [path[metric] for path in paths]
        metrics[metric] = {"values": values, "jain": jain_fairness(values),
                           "formula": FAIRNESS_FORMULA}
    return metrics


def _cross_check_summary(report: dict | None, prefix: Path, expected: dict,
                         synthetic_ect: bool, paths: list[dict], links: list[dict],
                         totals: dict, marked_count: int, received_ce: int,
                         copies: int | None = None) -> None:
    if report is None:
        expected_path = prefix.with_suffix(".json")
        _require(expected_path.is_file(), f"missing summary {expected_path}")
        try:
            report = json.loads(expected_path.read_text())
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"cannot read summary {expected_path}: {exc}") from exc
    _require(isinstance(report, dict), "summary must be a JSON object")
    if report.get("status") != "PASS":
        raise RuntimeError("summary status is not PASS")
    if "scope" in report:
        _require(report["scope"] == "network_only_two_level_64_logical_path_IPv4_routing",
                "summary has the wrong network-only scope")
    _require(report.get("rtl_receiver") is False, "summary falsely claims RTL receiver")
    _require(report.get("rtl_congestion_feedback_connected") is False,
            "summary falsely claims closed-loop congestion feedback")
    if "synthetic_ect" in report:
        _require(report["synthetic_ect"] is synthetic_ect, "summary synthetic_ect disagrees with expected")
    for key in ("sent", "received", "dropped", "mark_events", "received_ce", "routed_packets"):
        if key in expected:
            _require(report.get(key) == expected[key], f"summary {key} mismatch")
    for key in ("fault_drops", "injected_fault_drops"):
        if key in expected and (expected.get(key, 0) or key in report):
            _require(report.get(key) == expected[key], f"summary {key} mismatch")
    if "links" in expected:
        _require(report.get("links") == expected["links"], "summary links mismatch")
    _require(report.get("sent") == totals["sent"], "summary sent mismatch")
    _require(report.get("received") == totals["delivered_packets"], "summary received mismatch")
    _require(report.get("dropped") == totals["dropped_packets"], "summary dropped mismatch")
    if totals["fault_dropped_packets"] or "injected_fault_drops" in report:
        _require(report.get("fault_drops") == totals["fault_dropped_packets"] and
                 report.get("injected_fault_drops") == totals["fault_dropped_packets"],
                 "summary injected fault drop mismatch")
    if "fairness" in expected:
        # expected is the caller-supplied summary/contract.  Fairness may be a
        # compact {metric: value} mapping; never silently trust it.
        expected_fairness = expected["fairness"]
        computed_fairness = _fairness_metrics(paths)
        _require(isinstance(expected_fairness, dict), "summary fairness must be a dict")
        for metric in ("sent_packets", "delivered_packets", "sent_wire_bytes", "delivered_wire_bytes"):
            if metric in expected_fairness:
                claimed = expected_fairness[metric]
                claimed_value = claimed.get("jain") if isinstance(claimed, dict) else claimed
                _require(claimed_value == computed_fairness[metric]["jain"],
                         f"summary fairness/metric mismatch for {metric}")
    _require(_integer(report.get("trace_copies"), "summary trace_copies") ==
             _integer(expected.get("trace_copies"), "expected trace_copies"),
             "summary trace_copies mismatch")
    _require(report.get("mark_events") == marked_count, "summary mark_events mismatch")
    _require(report.get("received_ce") == received_ce, "summary received_ce mismatch")
    _require(report.get("routed_packets") == [path["sent_packets"] for path in paths],
            "summary routed_packets mismatch")
    summary_links = report.get("links")
    _require(isinstance(summary_links, list) and len(summary_links) == LINKS,
            "summary must contain all 81 links")
    _require(summary_links == links, "summary per-link queue statistics mismatch")


def check_case(prefix: Path, frames_path: Path, routes_path: Path, *, copies: int,
               expected: dict | None = None, fault_contract: dict | None = None) -> dict:
    """Validate one routed64 case and return independently recomputed metrics.

    ``prefix`` is the output basename (``case.json`` and ``case-events.tsv``)
    unless ``expected`` supplies the parsed summary.  The summary is optional
    for metric extraction, but when available it is cross-checked; this never
    supplies event-derived metrics.  Any inconsistency raises RuntimeError.
    """
    prefix = Path(prefix)
    frames_path = Path(frames_path)
    routes_path = Path(routes_path)
    _require(isinstance(copies, int) and copies > 0, "copies must be a positive integer")
    frames, _ = _read_inputs(frames_path, routes_path)
    events = _read_events(Path(str(prefix) + "-events.tsv"))
    if expected is None:
        expected = {}
    _require(isinstance(expected, dict), "expected must be a dict or None")
    synthetic_ect = expected.get("synthetic_ect", False)
    _require(isinstance(synthetic_ect, bool), "expected synthetic_ect must be boolean")
    if not expected and prefix.with_suffix(".json").is_file():
        # No explicit summary was supplied: use the on-disk summary solely to
        # learn the declared synthetic-ECT mode, then independently cross-check
        # all of its claims below.
        try:
            declared = json.loads(prefix.with_suffix(".json").read_text())
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"cannot read summary: {exc}") from exc
        _require(isinstance(declared, dict), "summary must be a JSON object")
        synthetic_ect = declared.get("synthetic_ect", False)
        _require(isinstance(synthetic_ect, bool), "summary synthetic_ect must be boolean")

    count = len(frames) * copies
    if fault_contract is None:
        declared_faults = bool(expected.get("injected_fault_drops", 0)) if expected else False
        if not declared_faults and prefix.with_suffix(".json").is_file():
            declared_faults = bool(json.loads(prefix.with_suffix(".json").read_text()).get("injected_fault_drops", 0))
        fault_contract = {} if declared_faults else None
    contract = fault_contract or {}
    loss_packet = contract.get("loss_packet", -1)
    burst_start = contract.get("loss_burst_start", -1)
    burst_count = contract.get("loss_burst_count", 0)
    path_skew_ps = contract.get("path_skew_ps", contract.get("path_skew_ns", 0) * 1000)
    _require(isinstance(loss_packet, int) and isinstance(burst_start, int) and
             isinstance(burst_count, int) and isinstance(path_skew_ps, int) and path_skew_ps >= 0,
             "invalid fault contract types")
    _require((burst_start < 0) == (burst_count == 0), "fault contract burst start/count mismatch")
    _require(burst_count >= 0, "negative fault burst count")
    expected_faults = {}
    if loss_packet >= 0:
        _require(0 <= loss_packet < count, "single fault ID outside trace")
        expected_faults[loss_packet] = "single_packet"
    if burst_start >= 0:
        _require(burst_start >= 0 and burst_start + burst_count <= count, "burst fault range outside trace")
        for key in range(burst_start, burst_start + burst_count):
            expected_faults[key] = "burst"
    _require(not (loss_packet >= 0 and burst_start >= 0), "single and burst faults are mutually exclusive")
    kinds = {"send", "hop", "receive", "drop", "q_enqueue", "q_dequeue", "q_mark", "q_drop", "occupancy"}
    if fault_contract is not None:
        kinds.add("fault_drop")
    by_kind: dict[str, dict[int, dict]] = {kind: {} for kind in kinds if kind != "occupancy"}
    hops: dict[int, list[dict]] = {}
    queue_seen: dict[str, set[tuple[int, int]]] = {
        kind: set() for kind in ("q_enqueue", "q_dequeue", "q_mark", "q_drop")}
    queue_counts = Counter()
    drop_counts = Counter()
    mark_counts = Counter()
    queue_peaks = [0] * LINKS
    send_order: list[int] = []
    marked_ids: set[int] = set()
    terminal: dict[int, dict] = {}

    for event in events:
        kind = event["kind"]
        _require(kind in kinds, f"unknown event kind {kind!r}")
        key, link = event["id"], event["link"]
        if kind == "occupancy":
            _require(key == 0 and 0 <= link < LINKS, "invalid occupancy event identity/link")
            value = _integer(event["detail"], "occupancy detail")
            _require(value >= 0, "negative occupancy")
            queue_peaks[link] = max(queue_peaks[link], value)
            continue
        _require(0 <= key < count, f"event references unknown packet ID {key}")
        _require(-1 <= link < LINKS, f"event {kind} has invalid link {link}")
        if kind == "hop":
            _require(link >= 0, "hop has no link")
            hops.setdefault(key, []).append(event)
            continue
        if kind.startswith("q_"):
            _require(link >= 0, f"{kind} has no link")
            identity = (key, link)
            _require(identity not in queue_seen[kind], f"duplicate {kind} event for packet {key} link {link}")
            queue_seen[kind].add(identity)
            if kind == "q_enqueue":
                queue_counts[("enqueued", link)] += 1
            elif kind == "q_dequeue":
                queue_counts[("dequeued", link)] += 1
            elif kind == "q_mark":
                queue_counts[("marked", link)] += 1
                mark_counts[link] += 1
                marked_ids.add(key)
            # q_drop is an optional queue-disc observation.  Terminal `drop`
            # below is authoritative and must never be double-counted with it.
            continue
        _require(key not in by_kind[kind], f"duplicate {kind} event for packet {key}")
        by_kind[kind][key] = event
        if kind == "send":
            send_order.append(key)
            _require(link == -1, "send event has a link")
        elif kind == "receive":
            _require(link == -1, "receive event has a link")
            _require(key not in terminal, f"packet {key} has multiple terminal events")
            terminal[key] = event
        elif kind == "drop":
            _require(link >= 0, "drop event has no link")
            _require(key not in terminal, f"packet {key} has multiple terminal events")
            terminal[key] = event
        elif kind == "fault_drop":
            _require(link == 0 and event["detail"] in {"single_packet", "burst"},
                     "invalid source fault_drop link/reason")
            _require(key not in terminal, f"packet {key} has multiple terminal events")
            terminal[key] = event

    sent, received = by_kind["send"], by_kind["receive"]
    drops = by_kind["drop"]
    faults = by_kind.get("fault_drop", {})
    _require({key: row["detail"] for key, row in faults.items()} == expected_faults,
            "injected fault IDs/reasons differ from contract")
    _require(set(sent) == set(range(count)), "missing or extra send events")
    _require(set(received).isdisjoint(drops) and set(received).isdisjoint(faults) and
             set(drops).isdisjoint(faults), "packet has conflicting terminal outcomes")
    _require(set(received) | set(drops) | set(faults) == set(sent),
            "packet conservation failure: missing or ambiguous terminal event")
    _require(all(row["link"] == 0 for row in faults.values()), "fault drop must be source injection")
    # Terminal drops are authoritative.  Legacy/current C++ traces may omit
    # q_drop entirely; if present, q_drop must match terminal drops one-to-one.
    terminal_drop_pairs = {(key, event["link"]) for key, event in drops.items()}
    _require(queue_seen["q_drop"] <= terminal_drop_pairs,
            "q_drop observation has no matching terminal drop")
    if queue_seen["q_drop"]:
        _require(queue_seen["q_drop"] == terminal_drop_pairs,
                "terminal drop and q_drop observations are not one-to-one")
    drop_counts = Counter(event["link"] for event in drops.values())

    links = []
    for link in range(LINKS):
        # Metadata mirrors routed64.cc's independent topology labels; counters
        # below are still recomputed solely from raw events.
        level = 0 if link == 0 else (1 if link < 9 else (2 if link < 73 else 3))
        i = link - 1 if 1 <= link < 9 else ((link - 9) // 8 if 9 <= link < 73 else 0)
        j = (link - 9) % 8 if 9 <= link < 73 else (link - 73 if link >= 73 else 0)
        links.append({
            "index": link, "level": level, "i": i, "j": j, "name": link_name(link),
            "enqueued": queue_counts[("enqueued", link)],
            "dequeued": queue_counts[("dequeued", link)],
            "dropped": drop_counts[link], "marked": mark_counts[link],
            "peak_queue_packets": queue_peaks[link],
        })

    paths = [{
        "path": path, "offered_packets": 0, "sent_packets": 0,
        "received_packets": 0, "delivered_packets": 0, "dropped_packets": 0,
        "sent_wire_bytes": 0, "delivered_wire_bytes": 0, "dropped_wire_bytes": 0,
        "sent_payload_bytes": 0, "delivered_payload_bytes": 0, "dropped_payload_bytes": 0,
        "marks": 0,
    } for path in range(PATHS)]
    received_ids_in_order: list[int] = []

    # Receives are listed in trace-ID order for convenient path accounting;
    # actual network delivery order comes from receive timestamps below.
    for key in range(count):
        _require("fairness" not in expected or isinstance(expected["fairness"], dict),
                 "expected fairness must be a dict")
        original = frames[key % len(frames)]
        send = sent[key]
        path = original["path"]
        counters = paths[path]
        counters["offered_packets"] += 1
        counters["sent_packets"] += 1
        counters["sent_wire_bytes"] += original["wire_bytes"]
        counters["sent_payload_bytes"] += original["payload_bytes"]
        initial_ecn = 2 if synthetic_ect else original["ecn"]
        _require(send["detail"] == original["payload_hash"],
                f"packet {key}: send payload FNV decimal mismatch")
        _require(send["ttl"] == original["ttl"], f"packet {key}: send TTL mismatch")
        _require(send["ecn"] == initial_ecn, f"packet {key}: send ECN mismatch")
        _require(send["dst"] == original["dst"], f"packet {key}: send destination/path mismatch")
        if "fairness" in expected:
            # expected is the caller-supplied summary/contract.  Fairness may be a
            # compact {metric: value} mapping; never silently trust it.
            expected_fairness = expected["fairness"]
            computed_fairness = _fairness_metrics(paths)
            _require(isinstance(expected_fairness, dict), "expected fairness must be a dict")
            for metric in ("sent_packets", "delivered_packets", "sent_wire_bytes", "delivered_wire_bytes"):
                if metric in expected_fairness:
                    claimed = expected_fairness[metric]
                    claimed_value = claimed.get("jain") if isinstance(claimed, dict) else claimed
                    _require(claimed_value == computed_fairness[metric]["jain"],
                             f"expected fairness/metric mismatch for {metric}")
        actual = hops.get(key, [])
        route = expected_links(path)
        _require([event["link"] for event in actual] == route[:len(actual)],
                f"packet {key}: wrong route/hop prefix")
        if key in faults:
            _require(not hops.get(key), f"packet {key}: source fault has forwarding hops")
            _require(faults[key]["time_ps"] == send["time_ps"],
                     f"packet {key}: fault_drop must share scheduled send timestamp")
            _require(faults[key]["ttl"] == send["ttl"] and faults[key]["ecn"] == send["ecn"] and
                     faults[key]["dst"] == send["dst"], f"packet {key}: fault identity mismatch")
            counters["fault_dropped_packets"] = counters.get("fault_dropped_packets", 0) + 1
            counters["fault_dropped_wire_bytes"] = counters.get("fault_dropped_wire_bytes", 0) + original["wire_bytes"]
            counters["fault_dropped_payload_bytes"] = counters.get("fault_dropped_payload_bytes", 0) + original["payload_bytes"]
            continue
        if key in received:
            _require(len(actual) == 3, f"packet {key}: delivery does not have exactly 3 hops")
            _require(all(event["time_ps"] > send["time_ps"] for event in actual),
                    f"packet {key}: hop precedes send")
            _require(all(actual[index]["time_ps"] < actual[index + 1]["time_ps"]
                        for index in range(2)), f"packet {key}: hop times are not strictly ordered")
            receive = received[key]
            _require(receive["time_ps"] > actual[-1]["time_ps"],
                    f"packet {key}: receive does not follow final hop")
            _require(receive["detail"] == original["payload_hash"],
                    f"packet {key}: receiver payload FNV decimal mismatch")
            _require(receive["ttl"] + 3 == original["ttl"],
                    f"packet {key}: receiver TTL delta is not three")
            _require(receive["dst"] == original["dst"],
                    f"packet {key}: receiver destination/path mismatch")
            expected_ecn = 3 if key in marked_ids else initial_ecn
            _require(receive["ecn"] == expected_ecn,
                    f"packet {key}: receiver ECN is not CE iff uniquely packet/link marked")
            counters["received_packets"] += 1
            counters["delivered_packets"] += 1
            counters["delivered_wire_bytes"] += original["wire_bytes"]
            counters["delivered_payload_bytes"] += original["payload_bytes"]
            received_ids_in_order.append(key)
        else:
            _require(len(actual) < 3, f"packet {key}: dropped packet completed the route")
            drop = drops[key]
            # ns-3 may trace a zero-hop access-link Drop callback before Send
            # returns, at the same simulator timestamp.  Once a hop exists,
            # forwarding progression remains strictly ordered and drop must
            # not precede the final hop (equal final-hop/drop time is valid).
            if actual:
                _require(drop["time_ps"] >= send["time_ps"], f"packet {key}: drop precedes send")
                _require(all(event["time_ps"] > send["time_ps"] for event in actual),
                        f"packet {key}: hop precedes send")
                _require(all(actual[index]["time_ps"] < actual[index + 1]["time_ps"]
                            for index in range(len(actual) - 1)),
                        f"packet {key}: hop times are not strictly ordered")
                _require(drop["time_ps"] >= actual[-1]["time_ps"],
                        f"packet {key}: drop precedes final hop")
            else:
                _require(drop["time_ps"] >= send["time_ps"],
                        f"packet {key}: zero-hop drop precedes send")
            next_link = route[len(actual)] if len(actual) < 3 else None
            _require(drop["link"] in ({0, next_link} if next_link is not None else set()),
                    f"packet {key}: terminal drop is not at the next expected link")
            counters["dropped_packets"] += 1
            counters["dropped_wire_bytes"] += original["wire_bytes"]
            counters["dropped_payload_bytes"] += original["payload_bytes"]

    # Baseline is ascending repeated trace ID, not scheduler-dependent send-row
    # order (equal-time sends may be emitted out of numeric order).  Delivery is
    # sorted by receive timestamp with ID as a deterministic tie-break.
    send_index = {key: index for index, key in enumerate(sorted(sent))}
    received_ids_in_order.sort(key=lambda key: (received[key]["time_ps"], key))
    # Count delivery inversions relative to ascending send ID in O(n log n)
    # with a Fenwick tree over send ranks.  The ordered ID list itself is the
    # explicit sequence; no quadratic pair enumeration is needed.
    delivery_ranks = [send_index[key] for key in received_ids_in_order]
    tree = [0] * (count + 1)
    inversions = 0
    seen = 0
    for rank in delivery_ranks:
        cursor = rank + 1
        prefix_le = 0
        while cursor:
            prefix_le += tree[cursor]
            cursor -= cursor & -cursor
        inversions += seen - prefix_le
        cursor = rank + 1
        while cursor < len(tree):
            tree[cursor] += 1
            cursor += cursor & -cursor
        seen += 1
    pairs = len(delivery_ranks) * (len(delivery_ranks) - 1) // 2
    reorder_fraction = inversions / pairs if pairs else 0.0
    adjacent_inversions = sum(delivery_ranks[index] > delivery_ranks[index + 1]
                              for index in range(len(delivery_ranks) - 1))
    received_ce = sum(received[key]["ecn"] == 3 for key in received)
    for path in paths:
        path["marks"] = sum(1 for key in range(count)
                            if frames[key % len(frames)]["path"] == path["path"]
                            and key in marked_ids)
    totals = {
        "sent": count,
        "received": len(received),
        "dropped": len(drops),
        "fault_dropped_packets": len(faults),
        "fault_dropped_wire_bytes": sum(path.get("fault_dropped_wire_bytes", 0) for path in paths),
        "fault_dropped_payload_bytes": sum(path.get("fault_dropped_payload_bytes", 0) for path in paths),
        "delivered_packets": len(received),
        "dropped_packets": len(drops),
        "sent_wire_bytes": sum(path["sent_wire_bytes"] for path in paths),
        "delivered_wire_bytes": sum(path["delivered_wire_bytes"] for path in paths),
        "dropped_wire_bytes": sum(path["dropped_wire_bytes"] for path in paths),
        "sent_payload_bytes": sum(path["sent_payload_bytes"] for path in paths),
        "delivered_payload_bytes": sum(path["delivered_payload_bytes"] for path in paths),
        "dropped_payload_bytes": sum(path["dropped_payload_bytes"] for path in paths),
    }
    _require(totals["sent"] == totals["received"] + totals["dropped"] + totals["fault_dropped_packets"],
             "packet conservation failure")
    _require(totals["sent_wire_bytes"] == totals["delivered_wire_bytes"] + totals["dropped_wire_bytes"] +
             totals["fault_dropped_wire_bytes"], "wire-byte conservation failure")
    _require(totals["sent_payload_bytes"] == totals["delivered_payload_bytes"] + totals["dropped_payload_bytes"] +
             totals["fault_dropped_payload_bytes"], "payload-byte conservation failure")
    aggregate_queue = {
        "total_enqueued": sum(link["enqueued"] for link in links),
        "total_dequeued": sum(link["dequeued"] for link in links),
        "peak_queue_packets": max(link["peak_queue_packets"] for link in links),
        "total_dropped": sum(link["dropped"] for link in links),
        "total_marked": sum(link["marked"] for link in links),
    }
    _require(aggregate_queue["total_dropped"] == len(drops), "aggregate queue drop mismatch")
    _require(aggregate_queue["total_marked"] == sum(mark_counts.values()), "aggregate queue mark mismatch")

    original_times = [frame["time_ps"] for frame in frames]
    if contract:
        start_time = min(original_times)
        period_ps = expected.get("period_ps", 2000000)
        _require(isinstance(period_ps, int) and period_ps > 0, "period_ps must be positive")
        for key, send in sent.items():
            original = frames[key % len(frames)]
            planned = 1000000 + original["time_ps"] - start_time + (key // len(frames)) * period_ps
            planned += (original["path"] % 8) * path_skew_ps
            _require(send["time_ps"] == planned,
                     f"packet {key}: send timestamp {send['time_ps']} != planned {planned}")
    else:
        period_ps = expected.get("period_ps", 2000000)
        _require(isinstance(period_ps, int) and period_ps > 0, "period_ps must be positive")
    injected_outcomes = [{"id": key, "reason": row["detail"], "time_ps": row["time_ps"],
                          "path": frames[key % len(frames)]["path"],
                          "wire_bytes": frames[key % len(frames)]["wire_bytes"]}
                         for key, row in sorted(faults.items())]
    send_time_inversions = 0
    send_time_pairs = 0
    ordered_sends = sorted(sent.values(), key=lambda row: (row["time_ps"], row["id"]))
    for index, left in enumerate(ordered_sends):
        for right in ordered_sends[index + 1:]:
            if right["time_ps"] == left["time_ps"]:
                continue
            send_time_pairs += 1
            send_time_inversions += left["id"] > right["id"]

    summary_expected = {
        "sent": count, "received": len(received), "dropped": len(drops),
        "fault_drops": len(faults), "injected_fault_drops": len(faults),
        "mark_events": sum(mark_counts.values()), "received_ce": received_ce,
        "routed_packets": [path["sent_packets"] for path in paths],
        "links": links, "trace_copies": copies,
    }
    if expected:
        _cross_check_summary(expected, prefix, summary_expected, synthetic_ect, paths, links,
                             totals, sum(mark_counts.values()), received_ce, copies)
        summary_cross_checked = True
    else:
        summary_path = prefix.with_suffix(".json")
        if summary_path.is_file():
            _cross_check_summary(None, prefix, summary_expected, synthetic_ect, paths, links,
                                 totals, sum(mark_counts.values()), received_ce, copies)
            summary_cross_checked = True
        else:
            # Metric extraction may be requested without the harness summary;
            # event conservation above still applies.  A caller requiring a
            # summary can pass expected={} explicitly.
            summary_cross_checked = False

    return {
        "status": "PASS",
        "scope": "network_only_two_level_64_logical_path_IPv4_routing",
        "synthetic_ect": synthetic_ect,
        "trace_copies": copies,
        "original_frame_count": len(frames),
        "totals": totals,
        "faults": {"contract": fault_contract, "injected_outcomes": injected_outcomes,
                   "injected_packets": len(faults),
                   "injected_wire_bytes": totals["fault_dropped_wire_bytes"],
                   "injected_payload_bytes": totals["fault_dropped_payload_bytes"],
                   "red_queue_drops_are_separate": True},
        "planned_send_order": {"skew_ns": contract.get("path_skew_ns", 0),
                               "formula": "t_ps = 1000000 + frame_time_ps - min_frame_time + copy*period_ps + (path%8)*skew_ns*1000",
                               "send_time_inversion_pairs": send_time_inversions,
                               "unequal_time_send_pairs": send_time_pairs,
                               "send_time_inversion_fraction": send_time_inversions / send_time_pairs if send_time_pairs else 0.0},
        "paths": paths,
        "fairness": _fairness_metrics(paths),
        "fairness_formula": FAIRNESS_FORMULA,
        "links": links,
        "aggregate_queue": aggregate_queue,
        "delivery_order": {
            "reference": "ascending repeated trace packet ID (deterministic baseline; raw send-row order may vary at equal timestamps)",
            "delivered_ids": received_ids_in_order,
            "inversion_pairs": inversions,
            "pair_count": pairs,
            "reorder_fraction": reorder_fraction,
            "reorder_formula": "inversion_pairs / (n * (n - 1) / 2); 0.0 when n < 2",
            "adjacent_inversions": adjacent_inversions,
            "example_pairs_truncated": False,
        },
        "marks": sum(mark_counts.values()),
        "received_ce": received_ce,
        "byte_accounting": {
            "wire_bytes": "IPv4 total_length = frame_len - 14 (Ethernet header excluded)",
            "payload_bytes": "IPv4 payload length = IPv4 total_length - 20",
        },
        "summary_cross_checked": summary_cross_checked,
    }
