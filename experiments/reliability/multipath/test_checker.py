"""Mutation and metric tests for the independent routed64 checker."""
from __future__ import annotations

import copy
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

from checker import (  # noqa: E402
    EVENT_FIELDS, LINKS, PATHS, check_case, expected_links, jain_fairness,
    link_name, payload_hash,
)


def make_frame(path: int, *, ttl: int = 64, ecn: int = 2, size: int = 64) -> bytearray:
    """Small deterministic Ethernet/IPv4/UDP fixture (payload = size - 34)."""
    frame = bytearray(size)
    frame[0:6] = bytes.fromhex("001122334455")
    frame[6:12] = bytes.fromhex("66778899aabb")
    frame[12:14] = b"\x08\x00"
    frame[14] = 0x45
    frame[15] = ecn
    frame[16:18] = (size - 14).to_bytes(2, "big")
    frame[18:20] = b"\x12\x34"  # IPv4 identification
    frame[20:22] = b"\x00\x00"  # no fragmentation
    frame[8] = 64
    frame[9] = 17
    frame[22] = ttl
    frame[23] = 17
    frame[26:30] = (0x0A000001 + path).to_bytes(4, "big")
    frame[30:34] = (0x0A640001 + path).to_bytes(4, "big")
    frame[34:] = bytes((path + index) & 0xFF for index in range(size - 34))
    # Valid source IPv4 checksum is part of the input contract.
    total = sum(int.from_bytes(frame[index:index + 2], "big")
                for index in range(14, 34, 2))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    frame[24:26] = ((~total) & 0xFFFF).to_bytes(2, "big")
    return frame


def link_metadata(link: int) -> dict:
    level = 0 if link == 0 else (1 if link < 9 else (2 if link < 73 else 3))
    i = link - 1 if 1 <= link < 9 else ((link - 9) // 8 if 9 <= link < 73 else 0)
    j = (link - 9) % 8 if 9 <= link < 73 else (link - 73 if link >= 73 else 0)
    return {"index": link, "level": level, "i": i, "j": j}


def make_link_stats() -> list[dict]:
    return [dict(**link_metadata(link), name=link_name(link), enqueued=0, dequeued=0,
                 dropped=0, marked=0, peak_queue_packets=0)
            for link in range(LINKS)]


class Routed64CheckerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.prefix = self.root / "case"
        self.frames_path = self.root / "frames.tsv"
        self.routes_path = self.root / "routes.tsv"
        self.routes = {0x0A640001 + path: path for path in range(PATHS)}
        self.routes_path.write_text(
            "destination_ipv4_uint\tpath_index\n" +
            "".join(f"{destination}\t{path}\n" for destination, path in self.routes.items())
        )
        self.frame_rows = []
        for path in range(PATHS):
            frame = make_frame(path, size=64 + (path % 3) * 7, ecn=path % 3)
            self.frame_rows.append([str(path), str(path * 1000), "0", str(path), frame.hex()])
        self.frames_path.write_text(
            "id\ttime_ps\tchannel\texpected_path\tframe_hex\n" +
            "".join("\t".join(row) + "\n" for row in self.frame_rows)
        )
        self.events: list[list[str]] = []
        self.link_stats = make_link_stats()
        self.report = None
        self.expected = None
        self._build_consistent_trace(copies=1)

    def _event(self, kind, packet, time_ps, link=-1, detail="-", ttl=-1, ecn=-1, dst=0):
        self.events.append([kind, str(packet), str(time_ps), str(link), str(detail),
                            str(ttl), str(ecn), str(dst)])

    def _queue(self, kind, packet, time_ps, link):
        self._event(kind, packet, time_ps, link)
        stat = self.link_stats[link]
        if kind == "q_enqueue":
            stat["enqueued"] += 1
        elif kind == "q_dequeue":
            stat["dequeued"] += 1
        elif kind == "q_mark":
            stat["marked"] += 1
        # q_drop never changes the authoritative terminal-drop fixture counter.

    def _build_consistent_trace(self, *, copies, synthetic_ect=False, congest_packets=(),
                                reorder=()):
        self.events = []
        self.link_stats = make_link_stats()
        congest_packets = set(congest_packets)
        reorder = set(reorder)
        for packet in range(PATHS * copies):
            original = self.frame_rows[packet % PATHS]
            path = int(original[3])
            frame = bytes.fromhex(original[4])
            digest = payload_hash(frame[34:])
            destination = int.from_bytes(frame[30:34], "big")
            initial_ecn = 2 if synthetic_ect else frame[15] & 3
            start = 1000 + packet * 100
            self._event("send", packet, start, detail=digest, ttl=frame[22],
                        ecn=initial_ecn, dst=destination)
            marks_before_drop = False
            delivered = packet not in congest_packets
            if delivered or packet in reorder:
                route = expected_links(path)
                for hop, link in enumerate(route):
                    stamp = start + 10 + hop
                    self._queue("q_enqueue", packet, stamp, link)
                    self._event("hop", packet, stamp, link)
                    self._queue("q_dequeue", packet, stamp, link)
                    self.link_stats[link]["peak_queue_packets"] = 1
                # Positive synthetic control: one unique packet/link mark.  A
                # dropped marked packet is valid and does not produce CE at RX.
                if synthetic_ect and packet % 11 == 0:
                    link = route[0]
                    self._queue("q_mark", packet, start + 9, link)
                    marks_before_drop = True
                if delivered:
                    receive_time = start + 20
                    if packet in reorder:
                        # Swap two adjacent receive times and re-sort raw rows.
                        receive_time += 30
                    self._event("receive", packet, receive_time, detail=digest,
                                ttl=frame[22] - 3, ecn=3 if marks_before_drop else initial_ecn,
                                dst=destination)
            else:
                first, second = expected_links(path)[:2]
                # Drop at the level-1 link after the leaf->A hop.  Legacy/current
                # traces may emit terminal drop only.  Optional q_drop is accepted
                # and tested separately for consistency.
                self._queue("q_enqueue", packet, start + 10, first)
                self._event("hop", packet, start + 10, first)
                self._queue("q_dequeue", packet, start + 10, first)
                self.link_stats[first]["peak_queue_packets"] = 1
                self._queue("q_enqueue", packet, start + 11, second)
                self._event("drop", packet, start + 11, second)
                self.link_stats[second]["peak_queue_packets"] = 1
                self.link_stats[second]["dropped"] += 1
        for link in range(LINKS):
            if self.link_stats[link]["peak_queue_packets"]:
                self._event("occupancy", 0, 9000 + link, link,
                            detail=self.link_stats[link]["peak_queue_packets"])
        self.events.sort(key=lambda row: int(row[2]))
        receives = [int(row[1]) for row in self.events if row[0] == "receive"]
        drops = [int(row[1]) for row in self.events if row[0] == "drop"]
        ce = sum(int(row[6]) == 3 for row in self.events if row[0] == "receive")
        self.report = {
            "status": "PASS", "scope": "network_only_two_level_64_logical_path_IPv4_routing",
            "rtl_receiver": False, "rtl_congestion_feedback_connected": False,
            "synthetic_ect": synthetic_ect, "trace_copies": copies,
            "sent": PATHS * copies, "received": len(receives), "dropped": len(drops),
            "mark_events": sum(link["marked"] for link in self.link_stats),
            "received_ce": ce, "links": copy.deepcopy(self.link_stats),
            "routed_packets": [copies] * PATHS,
        }
        self.expected = None

    def save(self):
        self.prefix.with_suffix(".json").write_text(json.dumps(self.report))
        with Path(str(self.prefix) + "-events.tsv").open("w", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(EVENT_FIELDS)
            writer.writerows(self.events)

    def check(self, *, copies=1, use_file=True, expected=None):
        self.save()
        if expected is not None:
            use_file = False
        return check_case(self.prefix, self.frames_path, self.routes_path, copies=copies,
                          expected=None if use_file else (self.report if expected is None else expected))

    def mutate(self, kind, packet=0, field=None, value=None, *, remove=False, duplicate=False):
        index = next(index for index, row in enumerate(self.events)
                     if row[0] == kind and int(row[1]) == packet)
        if remove:
            self.events.pop(index)
        elif duplicate:
            self.events.append(copy.deepcopy(self.events[index]))
            self.events.sort(key=lambda row: int(row[2]))
        else:
            self.events[index][field] = value

    def assert_rejected(self, pattern, **kwargs):
        with self.assertRaisesRegex(RuntimeError, pattern):
            self.check(**kwargs)

    def test_consistent_trace_metrics_and_fairness(self):
        metrics = self.check()
        self.assertEqual(metrics["totals"]["sent"], 64)
        self.assertEqual(metrics["totals"]["delivered_packets"], 64)
        self.assertEqual(metrics["totals"]["dropped_packets"], 0)
        self.assertEqual(metrics["aggregate_queue"]["total_enqueued"], 64 * 3)
        self.assertEqual(metrics["aggregate_queue"]["total_dequeued"], 64 * 3)
        self.assertEqual(metrics["delivery_order"]["inversion_pairs"], 0)
        for metric in ("sent_packets", "delivered_packets", "sent_wire_bytes", "delivered_wire_bytes"):
            item = metrics["fairness"][metric]
            self.assertEqual(item["values"], [path[metric] for path in metrics["paths"]])
            values = item["values"]
            expected_fairness = 1.0 if sum(values) == 0 else sum(values) ** 2 / (64 * sum(value ** 2 for value in values))
            self.assertAlmostEqual(item["jain"], expected_fairness)
            self.assertIn("(sum_p x_p)^2 / (64 * sum_p x_p^2)", item["formula"])
        # Check exact byte convention: Ethernet 14 and IPv4 20 are excluded as specified.
        frame = bytes.fromhex(self.frame_rows[0][4])
        self.assertEqual(metrics["paths"][0]["sent_wire_bytes"], len(frame) - 14)
        self.assertEqual(metrics["paths"][0]["sent_payload_bytes"], len(frame) - 14 - 20)
        self.assertTrue(metrics["summary_cross_checked"])

    def test_repeated_trace_mapping_and_send_conservation(self):
        self._build_consistent_trace(copies=3)
        metrics = self.check(copies=3)
        self.assertEqual(metrics["totals"]["sent"], 192)
        self.assertEqual(metrics["totals"]["delivered_packets"], 192)
        self.assertTrue(all(path["sent_packets"] == 3 for path in metrics["paths"]))
        self.assertTrue(all(path["delivered_packets"] == 3 for path in metrics["paths"]))

    def test_missing_send_rejected(self):
        self.mutate("send", 0, remove=True)
        self.assert_rejected("missing or extra send")

    def test_duplicate_send_rejected(self):
        self.mutate("send", 0, duplicate=True)
        self.assert_rejected("duplicate send")

    def test_missing_terminal_rejected(self):
        self.mutate("receive", 0, remove=True)
        self.assert_rejected("conservation")

    def test_unknown_id_rejected(self):
        self.mutate("receive", 0, 1, "64")
        self.assert_rejected("unknown packet ID")

    def test_wrong_hop_rejected(self):
        self.mutate("hop", 0, 3, "2")
        self.assert_rejected("wrong route/hop prefix")

    def test_missing_hop_rejected(self):
        self.mutate("hop", 0, remove=True)
        self.assert_rejected("wrong route/hop prefix")

    def test_duplicate_hop_rejected(self):
        self.mutate("hop", 0, duplicate=True)
        self.assert_rejected("wrong route/hop prefix")

    def test_drop_wrong_route_prefix_rejected(self):
        self._build_consistent_trace(copies=1, congest_packets=(0,))
        self.mutate("drop", 0, 3, "10")
        self.assert_rejected("next expected link")

    def test_dropped_packet_wrong_hop_rejected(self):
        self._build_consistent_trace(copies=1, congest_packets=(0,))
        self.mutate("hop", 0, 3, "9")
        self.assert_rejected("wrong route/hop prefix")

    def test_payload_mutation_rejected(self):
        self.mutate("receive", 0, 4, "123")
        self.assert_rejected("payload FNV")

    def test_send_payload_mutation_rejected(self):
        self.mutate("send", 0, 4, "123")
        self.assert_rejected("send payload FNV")

    def test_ttl_mutation_rejected(self):
        self.mutate("receive", 0, 5, "60")
        self.assert_rejected("TTL delta")

    def test_destination_mutation_rejected(self):
        self.mutate("receive", 0, 7, str(0x0A640002))
        self.assert_rejected("destination/path")

    def test_duplicate_delivery_rejected(self):
        self.mutate("receive", 0, duplicate=True)
        self.assert_rejected("duplicate receive")

    def test_wrong_summary_rejected(self):
        self.report["received"] = 65
        self.assert_rejected("summary received mismatch")

    def test_wrong_routed_packet_summary_rejected(self):
        self.report["routed_packets"][0] = 2
        self.assert_rejected("summary routed_packets mismatch")

    def test_link_metadata_and_boundaries(self):
        metrics = self.check()
        links = metrics["links"]
        self.assertEqual((links[0]["level"], links[0]["i"], links[0]["j"]), (0, 0, 0))
        self.assertEqual((links[1]["level"], links[1]["i"], links[1]["j"]), (1, 0, 0))
        self.assertEqual((links[8]["level"], links[8]["i"], links[8]["j"]), (1, 7, 0))
        self.assertEqual((links[9]["level"], links[9]["i"], links[9]["j"]), (2, 0, 0))
        self.assertEqual((links[16]["level"], links[16]["i"], links[16]["j"]), (2, 0, 7))
        self.assertEqual((links[17]["level"], links[17]["i"], links[17]["j"]), (2, 1, 0))
        self.assertEqual((links[72]["level"], links[72]["i"], links[72]["j"]), (2, 7, 7))
        self.assertEqual((links[73]["level"], links[73]["i"], links[73]["j"]), (3, 0, 0))
        self.assertEqual((links[80]["level"], links[80]["i"], links[80]["j"]), (3, 0, 7))

    def test_link_metadata_mismatch_rejected(self):
        self.report["links"][9]["j"] = 1
        self.assert_rejected("summary links mismatch")

    def test_wrong_queue_summary_rejected(self):
        self.report["links"][1]["dequeued"] += 1
        self.assert_rejected("summary links mismatch")

    def test_optional_q_drop_one_to_one_consistency(self):
        self._build_consistent_trace(copies=2, congest_packets=(0, 1))
        for packet in (0, 1):
            drop = next(row for row in self.events if row[0] == "drop" and int(row[1]) == packet)
            self._queue("q_drop", packet, int(drop[2]), int(drop[3]))
        self.events.sort(key=lambda row: int(row[2]))
        metrics = self.check(copies=2)
        self.assertEqual(metrics["totals"]["dropped_packets"], 2)
        self.assertEqual(metrics["aggregate_queue"]["total_dropped"], 2)

    def test_optional_q_drop_unmatched_rejected(self):
        self._build_consistent_trace(copies=1, congest_packets=(0,))
        self._event("q_drop", 1, 1011, 9)
        self.events.sort(key=lambda row: int(row[2]))
        self.assert_rejected("no matching terminal drop")

    def test_optional_q_drop_missing_when_present_rejected(self):
        self._build_consistent_trace(copies=2, congest_packets=(0, 1))
        drop = next(row for row in self.events if row[0] == "drop" and row[1] == "0")
        self._queue("q_drop", 0, int(drop[2]), int(drop[3]))
        self.events.sort(key=lambda row: int(row[2]))
        self.assert_rejected("not one-to-one", copies=2)

    def test_terminal_drop_mandatory_rejected(self):
        self._build_consistent_trace(copies=1, congest_packets=(0,))
        self.mutate("drop", 0, remove=True)
        self.assert_rejected("conservation")

    def test_zero_hop_link_zero_drop_without_q_drop_accepted(self):
        self._build_consistent_trace(copies=1)
        self.events = [row for row in self.events
                       if not (int(row[1]) == 0 and row[0] in {"hop", "q_enqueue", "q_dequeue"})]
        self.link_stats = make_link_stats()
        for row in self.events:
            link = int(row[3])
            if row[0] == "q_enqueue":
                self.link_stats[link]["enqueued"] += 1
            elif row[0] == "q_dequeue":
                self.link_stats[link]["dequeued"] += 1
            elif row[0] == "occupancy":
                self.link_stats[link]["peak_queue_packets"] = max(
                    self.link_stats[link]["peak_queue_packets"], int(row[4]))
        self.link_stats[0]["dropped"] += 1
        self.report["links"] = copy.deepcopy(self.link_stats)
        self.report["received"] -= 1
        self.report["dropped"] += 1
        self.mutate("receive", 0, remove=True)
        self._event("drop", 0, 1001, 0)
        self.events.sort(key=lambda row: int(row[2]))
        metrics = self.check()
        self.assertEqual(metrics["totals"]["dropped_packets"], 1)
        self.assertEqual(metrics["links"][0]["dropped"], 1)

    def test_equal_time_zero_hop_drop_before_send_accepted(self):
        self._build_consistent_trace(copies=1)
        self.events = [row for row in self.events
                       if not (int(row[1]) == 0 and row[0] in {"hop", "q_enqueue", "q_dequeue"})]
        self.link_stats = make_link_stats()
        for row in self.events:
            link = int(row[3])
            if row[0] == "q_enqueue":
                self.link_stats[link]["enqueued"] += 1
            elif row[0] == "q_dequeue":
                self.link_stats[link]["dequeued"] += 1
            elif row[0] == "occupancy":
                self.link_stats[link]["peak_queue_packets"] = max(
                    self.link_stats[link]["peak_queue_packets"], int(row[4]))
        self.link_stats[0]["dropped"] += 1
        self.report["links"] = copy.deepcopy(self.link_stats)
        self.report["received"] -= 1
        self.report["dropped"] += 1
        self.mutate("receive", 0, remove=True)
        self._event("drop", 0, 1000, 0)
        self.events.sort(key=lambda row: (int(row[2]), 0 if row[0] == "drop" else 1))
        metrics = self.check()
        self.assertEqual(metrics["totals"]["dropped_packets"], 1)

    def test_future_send_rejected_for_zero_hop_drop(self):
        self._build_consistent_trace(copies=1)
        self.events = [row for row in self.events
                       if not (int(row[1]) == 0 and row[0] in {"hop", "q_enqueue", "q_dequeue"})]
        self.link_stats = make_link_stats()
        for row in self.events:
            link = int(row[3])
            if row[0] == "q_enqueue":
                self.link_stats[link]["enqueued"] += 1
            elif row[0] == "q_dequeue":
                self.link_stats[link]["dequeued"] += 1
            elif row[0] == "occupancy":
                self.link_stats[link]["peak_queue_packets"] = max(
                    self.link_stats[link]["peak_queue_packets"], int(row[4]))
        self.link_stats[0]["dropped"] += 1
        self.report["links"] = copy.deepcopy(self.link_stats)
        self.report["received"] -= 1
        self.report["dropped"] += 1
        self.mutate("receive", 0, remove=True)
        self._event("drop", 0, 1000, 0)
        self.mutate("send", 0, 2, "1001")
        self.events.sort(key=lambda row: int(row[2]))
        self.assert_rejected("zero-hop drop precedes send")

    def test_duplicate_queue_event_rejected(self):
        self.mutate("q_enqueue", 0, duplicate=True)
        self.assert_rejected("duplicate q_enqueue")

    def test_queue_enqueue_dequeue_and_peak_cross_check(self):
        metrics = self.check()
        link = metrics["links"][1]
        self.assertEqual(link["enqueued"], 8)
        self.assertEqual(link["dequeued"], 8)
        self.assertEqual(link["peak_queue_packets"], 1)
        self.assertEqual(metrics["aggregate_queue"]["peak_queue_packets"], 1)

    def test_wrong_mark_summary_rejected(self):
        self._build_consistent_trace(copies=1, synthetic_ect=True)
        self.report["mark_events"] += 1
        self.assert_rejected("summary mark_events mismatch")

    def test_synthetic_ect_unexplained_ce_rejected(self):
        self._build_consistent_trace(copies=1, synthetic_ect=True)
        self.mutate("receive", 1, 6, "3")
        self.assert_rejected("CE iff uniquely packet/link marked")
    def test_duplicate_mark_rejected(self):
        self._build_consistent_trace(copies=1, synthetic_ect=True)
        self.mutate("q_mark", 0, duplicate=True)
        self.assert_rejected("duplicate q_mark")

    def test_synthetic_ect_mark_produces_ce_and_fairness_denominator(self):
        self._build_consistent_trace(copies=1, synthetic_ect=True)
        metrics = self.check()
        self.assertEqual(metrics["received_ce"], 6)
        self.assertEqual(metrics["marks"], 6)
        self.assertEqual(metrics["received_ce"], sum(
            row[0] == "receive" and row[6] == "3" for row in self.events))

    def test_congested_drop_and_byte_conservation(self):
        self._build_consistent_trace(copies=2, congest_packets=(0, 1, 65))
        metrics = self.check(copies=2)
        self.assertEqual(metrics["totals"]["dropped_packets"], 3)
        self.assertEqual(metrics["aggregate_queue"]["total_dropped"], 3)
        self.assertEqual(metrics["totals"]["sent_wire_bytes"],
                         metrics["totals"]["delivered_wire_bytes"] + metrics["totals"]["dropped_wire_bytes"])
        self.assertEqual(metrics["totals"]["sent_payload_bytes"],
                         metrics["totals"]["delivered_payload_bytes"] + metrics["totals"]["dropped_payload_bytes"])
        self.assertEqual(metrics["fairness"]["sent_packets"]["values"], [2] * PATHS)
        delivered = [path["delivered_packets"] for path in metrics["paths"]]
        self.assertEqual(delivered[0], 1)
        self.assertEqual(delivered[1], 0)  # path 1 was dropped in both copies
        self.assertEqual(delivered[2:], [2] * 62)

    def test_fairness_wrong_expected_rejected(self):
        valid = self.check()
        wrong = copy.deepcopy(valid["fairness"])
        wrong["sent_packets"]["jain"] = 0.5
        expected = {**self.report, "fairness": wrong}
        with self.assertRaisesRegex(RuntimeError, "expected fairness/metric mismatch"):
            check_case(self.prefix, self.frames_path, self.routes_path, copies=1,
                       expected=expected)

    def test_reorder_metric_relative_to_send_order(self):
        self._build_consistent_trace(copies=1)
        # Packet 1 normally receives at 1120; delay packet 0 to 1125.
        index = next(index for index, row in enumerate(self.events)
                     if row[0] == "receive" and row[1] == "0")
        self.events[index][2] = "1125"
        self.events.sort(key=lambda row: int(row[2]))
        metrics = self.check()
        order = metrics["delivery_order"]
        self.assertEqual(order["inversion_pairs"], 1)
        self.assertEqual(order["pair_count"], 64 * 63 // 2)
        self.assertAlmostEqual(order["reorder_fraction"], 1 / (64 * 63 // 2))

    def test_events_not_chronological_rejected(self):
        self.events[0][2] = "999999"
        self.assert_rejected("not chronological")

    def test_jain_fairness_formula(self):
        self.assertEqual(jain_fairness([0] * PATHS), 1.0)
        values = [1] * 32 + [0] * 32
        self.assertAlmostEqual(jain_fairness(values), (32 ** 2) / (64 * 32))

    def test_same_timestamp_send_row_order_is_not_an_invariant(self):
        self._build_consistent_trace(copies=1)
        send_rows = [row for row in self.events if row[0] == "send"]
        other_rows = [row for row in self.events if row[0] != "send"]
        # Put all sends at one timestamp, with a scheduler-like nonnumeric order.
        for row in send_rows:
            row[2] = "1000"
        send_rows.sort(key=lambda row: (int(row[1]) % 8, int(row[1])))
        self.events = other_rows + send_rows
        self.events.sort(key=lambda row: int(row[2]))
        metrics = self.check()
        self.assertEqual(metrics["totals"]["sent"], 64)
        self.assertEqual(metrics["totals"]["delivered_packets"], 64)
        self.assertIn("ascending repeated trace packet ID", metrics["delivery_order"]["reference"])

    def test_ethernet_byte_nine_does_not_override_ipv4_udp_protocol(self):
        row = self.frame_rows[0]
        frame = bytearray.fromhex(row[4])
        frame[9] = 99  # Ethernet source/padding-adjacent byte, not IPv4 protocol.
        frame[23] = 17
        frame[24:26] = b"\x00\x00"
        total = sum(int.from_bytes(frame[index:index + 2], "big")
                    for index in range(14, 34, 2))
        while total >> 16:
            total = (total & 0xFFFF) + (total >> 16)
        frame[24:26] = ((~total) & 0xFFFF).to_bytes(2, "big")
        row[4] = frame.hex()
        metrics = self.check()
        self.assertEqual(metrics["totals"]["delivered_packets"], 64)

    def test_non_udp_ipv4_protocol_rejected(self):
        row = self.frame_rows[0]
        frame = bytearray.fromhex(row[4])
        frame[23] = 6  # IPv4 TCP, not UDP; Ethernet source byte 9 is unrelated.
        frame[24:26] = b"\x00\x00"
        total = sum(int.from_bytes(frame[index:index + 2], "big")
                    for index in range(14, 34, 2))
        while total >> 16:
            total = (total & 0xFFFF) + (total >> 16)
        frame[24:26] = ((~total) & 0xFFFF).to_bytes(2, "big")
        row[4] = frame.hex()
        self.frames_path.write_text(
            "id\ttime_ps\tchannel\texpected_path\tframe_hex\n" +
            "".join("\t".join(item) + "\n" for item in self.frame_rows)
        )
        self.assert_rejected("expected Ethernet/IPv4/UDP|IPv4 protocol is not UDP")

    def test_checker_does_not_import_runner(self):
        import checker
        self.assertFalse(any(name.endswith("routed64_runner") for name in sys.modules))


if __name__ == "__main__":
    unittest.main()
