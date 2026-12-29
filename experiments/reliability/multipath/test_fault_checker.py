"""Independent fault-contract tests for the experiment-local routed64 fork."""
from __future__ import annotations

import copy
import csv
import json
import tempfile
import unittest
from pathlib import Path

from test_checker import Routed64CheckerTests, make_frame, make_link_stats, expected_links, payload_hash, EVENT_FIELDS, PATHS


class Routed64FaultTests(Routed64CheckerTests):
    def setUp(self):
        super().setUp()
        self.fault_contract = {}

    def check_fault(self, contract):
        self.fault_contract = dict(contract)
        self.save()
        from checker import check_case
        return check_case(self.prefix, self.frames_path, self.routes_path, copies=1,
                          fault_contract=self.fault_contract)

    def align_fault_fixture_timestamps(self, skew_ns=0):
        self.fault_contract = {"path_skew_ns": skew_ns, "_planned_timestamps": True}
        self.build_skewed_fixture(skew_ns)

    def make_fault(self, packet=0, reason="single_packet"):
        self.report["links"] = copy.deepcopy(self.link_stats)
        self.report["routed_packets"] = [1] * PATHS
        self.report["sent"] = 64
        self.report["received"] = sum(row[0] == "receive" for row in self.events)
        self.report["dropped"] = sum(row[0] == "drop" for row in self.events)
        self.report["mark_events"] = sum(link["marked"] for link in self.link_stats)
        self.report["received_ce"] = sum(int(row[6]) == 3 for row in self.events if row[0] == "receive")
        original = self.frame_rows[packet]
        frame = bytes.fromhex(original[4])
        send = next(row for row in self.events if row[0] == "send" and int(row[1]) == packet)
        self.events = [row for row in self.events if int(row[1]) != packet or row[0] == "send"]
        for link in expected_links(int(original[3])):
            self.link_stats[link]["enqueued"] -= 1
            self.link_stats[link]["dequeued"] -= 1
        self.events.append(["fault_drop", str(packet), send[2], "0", reason,
                            send[5], send[6], send[7]])
        self.events.sort(key=lambda row: int(row[2]))
        self.report["received"] -= 1
        self.report["links"] = copy.deepcopy(self.link_stats)
        self.report["fault_drops"] = 1
        self.report["injected_fault_drops"] = 1
        self.report["loss_packet"] = packet if reason == "single_packet" else -1
        self.report["loss_burst_start"] = packet if reason == "burst" else -1
        self.report["loss_burst_count"] = 1 if reason == "burst" else 0

    def test_single_packet_fault_matches_contract(self):
        self.align_fault_fixture_timestamps()
        self.make_fault(7)
        metrics = self.check_fault({"loss_packet": 7})
        self.assertEqual(metrics["totals"]["fault_dropped_packets"], 1)
        self.assertEqual(metrics["faults"]["injected_outcomes"][0]["id"], 7)
        self.assertEqual(metrics["aggregate_queue"]["total_dropped"], 0)

    def test_burst_fault_matches_contract(self):
        self.align_fault_fixture_timestamps()
        for packet in range(8, 12):
            self.make_fault(packet, "burst")
        self.report.update(received=60, fault_drops=4, injected_fault_drops=4,
                           loss_packet=-1, loss_burst_start=8, loss_burst_count=4)
        metrics = self.check_fault({"loss_burst_start": 8, "loss_burst_count": 4})
        self.assertEqual(metrics["totals"]["fault_dropped_packets"], 4)

    def test_missing_fault_drop_rejected(self):
        self.align_fault_fixture_timestamps()
        self.make_fault(3)
        self.mutate("fault_drop", 3, remove=True)
        with self.assertRaisesRegex(RuntimeError, "injected fault IDs/reasons"):
            self.check_fault({"loss_packet": 3})

    def test_extra_fault_drop_rejected(self):
        self.align_fault_fixture_timestamps()
        self.make_fault(3)
        self.make_fault(4)
        self.report.update(received=62, fault_drops=2, injected_fault_drops=2)
        with self.assertRaisesRegex(RuntimeError, "injected fault IDs/reasons"):
            self.check_fault({"loss_packet": 3})

    def test_wrong_fault_reason_rejected(self):
        self.align_fault_fixture_timestamps()
        self.make_fault(3)
        self.mutate("fault_drop", 3, 4, "burst")
        with self.assertRaisesRegex(RuntimeError, "injected fault IDs/reasons"):
            self.check_fault({"loss_packet": 3})

    def test_fault_and_red_drop_are_distinct(self):
        self.build_skewed_fixture(0)
        # Start from a summary-free checker result for raw fault/RED separation;
        # this test targets accounting, while dedicated mutation tests cover the
        # exact summary schema.
        congest = 20
        route = expected_links(congest)
        start = next(int(row[2]) for row in self.events if row[0] == "send" and int(row[1]) == congest)
        self.events = [row for row in self.events if int(row[1]) != congest]
        self._event("send", congest, start, detail=payload_hash(bytes.fromhex(self.frame_rows[congest][4])[34:]),
                    ttl=64, ecn=2, dst=int.from_bytes(bytes.fromhex(self.frame_rows[congest][4])[30:34], "big"))
        first, second = route[:2]
        self._queue("q_enqueue", congest, start + 10, first)
        self._event("hop", congest, start + 10, first)
        self._queue("q_dequeue", congest, start + 10, first)
        self._queue("q_enqueue", congest, start + 11, second)
        self._event("drop", congest, start + 11, second)
        self.link_stats[first]["peak_queue_packets"] = 1
        self.link_stats[second]["peak_queue_packets"] = 1
        self.link_stats[second]["dropped"] = 1
        self.events.sort(key=lambda row: int(row[2]))
        self.make_fault(3)
        self.report.update(received=62, dropped=1, fault_drops=1, injected_fault_drops=1,
                           loss_packet=3, loss_burst_start=-1, loss_burst_count=0)
        from checker import check_case
        self.prefix.with_suffix(".json").unlink(missing_ok=True)
        self.save()
        self.prefix.with_suffix(".json").unlink()
        metrics = check_case(self.prefix, self.frames_path, self.routes_path, copies=1,
                             fault_contract={"loss_packet": 3})
        self.assertEqual(metrics["totals"]["dropped_packets"], 1)
        self.assertEqual(metrics["totals"]["fault_dropped_packets"], 1)
        self.assertEqual(metrics["aggregate_queue"]["total_dropped"], 1)

    def build_skewed_fixture(self, skew_ns=1):
        self.events = []
        self.link_stats = make_link_stats()
        start_time = min(int(row[1]) for row in self.frame_rows)
        for packet, original in enumerate(self.frame_rows):
            path = int(original[3])
            frame = bytes.fromhex(original[4])
            digest = payload_hash(frame[34:])
            destination = int.from_bytes(frame[30:34], "big")
            start = 1000000 + int(original[1]) - start_time + (path % 8) * skew_ns * 1000
            self._event("send", packet, start, detail=digest, ttl=frame[22], ecn=frame[15] & 3, dst=destination)
            for hop, link in enumerate(expected_links(path)):
                stamp = start + 10 + hop
                self._queue("q_enqueue", packet, stamp, link)
                self._event("hop", packet, stamp, link)
                self._queue("q_dequeue", packet, stamp, link)
                self.link_stats[link]["peak_queue_packets"] = 1
            self._event("receive", packet, start + 20, detail=digest, ttl=frame[22] - 3,
                        ecn=frame[15] & 3, dst=destination)
        for link in range(PATHS * 3):
            pass
        for link in range(81):
            if self.link_stats[link]["peak_queue_packets"]:
                self._event("occupancy", 0, 9000000 + link, link,
                            detail=self.link_stats[link]["peak_queue_packets"])
        self.events.sort(key=lambda row: int(row[2]))
        self.report["links"] = copy.deepcopy(self.link_stats)
        self.report["routed_packets"] = [1] * PATHS
        self.report["sent"] = 64
        self.report["received"] = sum(row[0] == "receive" for row in self.events)
        self.report["dropped"] = sum(row[0] == "drop" for row in self.events)
        self.report["mark_events"] = sum(link["marked"] for link in self.link_stats)
        self.report["received_ce"] = sum(int(row[6]) == 3 for row in self.events if row[0] == "receive")

    def test_planned_skew_timestamps_and_observed_reorder(self):
        self.build_skewed_fixture(1)
        metrics = self.check_fault({"path_skew_ns": 1})
        self.assertGreater(metrics["planned_send_order"]["send_time_inversion_pairs"], 0)
        self.assertGreater(metrics["delivery_order"]["inversion_pairs"], 0)

    def test_wrong_skew_timestamp_rejected(self):
        self.build_skewed_fixture(1)
        send = next(row for row in self.events if row[0] == "send" and int(row[1]) == 7)
        send[2] = str(int(send[2]) + 1)
        self.events.sort(key=lambda row: int(row[2]))
        with self.assertRaisesRegex(RuntimeError, "send timestamp"):
            self.check_fault({"path_skew_ns": 1})

    def test_zero_skew_control(self):
        self.build_skewed_fixture(0)
        metrics = self.check_fault({"path_skew_ns": 0})
        self.assertEqual(metrics["planned_send_order"]["send_time_inversion_pairs"], 0)


if __name__ == "__main__":
    unittest.main()
