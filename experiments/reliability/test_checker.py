"""Unit and negative-control tests for the independent E2 checker.

These mutate only temporary copies of real evidence.  The checker must reject
missing endpoints, changed payload/CQE bytes, fake closure, duplicate release,
and a wrong source fingerprint.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "cocotb"))

from checker import oracle_run
from event_sink import _json_value
from openrdma_flow_tb.common import Bit48
from openrdma_flow_tb.evidence import read_json, read_jsonl, sha256_file, write_json, write_jsonl


class EventSerializationTest(unittest.TestCase):
    def test_bit48_is_fixed_width_hex(self):
        self.assertEqual(_json_value(Bit48(0x020000000001)), "020000000001")
        self.assertEqual(_json_value(Bit48(1)), "000000000001")

    def test_dma_global_sequence_is_canonical_identity(self):
        from openrdma_flow_tb.evidence import aggregate_events
        events = [{
            "seq": index, "event": "rx_dma_req", "time_unit": "cycle",
            "time": index, "endpoint": "rx_dma_request2",
            "attrs": {"msg": 3, "qp": 7, "index": index, "global_seq": index},
        } for index in range(6)]
        result = aggregate_events(events, expected_incomplete=True)
        self.assertFalse(any("duplicate event identity" in error for error in result["errors"]), result["errors"])

    def test_packet_index_is_canonical_identity(self):
        from openrdma_flow_tb.evidence import aggregate_events
        events = []
        for packet_index in range(5):
            events.append({
                "seq": packet_index, "event": "tx_commit", "time_unit": "cycle",
                "time": packet_index, "endpoint": "m3_commit",
                "attrs": {"msg": 3, "qp": 7, "index": packet_index,
                          "packet_index": packet_index, "psn": 258 + packet_index},
            })
        result = aggregate_events(events, expected_incomplete=True)
        self.assertFalse(any("duplicate event identity" in error for error in result["errors"]), result["errors"])
        self.assertEqual([e["attrs"]["index"] for e in events], list(range(5)))


class StaleReportCheckerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2]
        cls.active = root / "results/experiments/E2/20261224-stale-report-active-pending-r4"
        cls.post = root / "results/experiments/E2/20261224-stale-report-real-save-reinject-r12"
        if not (cls.active / "oracle.json").is_file() or not (cls.post / "oracle.json").is_file():
            raise unittest.SkipTest("requires stale report evidence runs")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.temp.name) / "run"
        shutil.copytree(self.active, self.run_dir)

    def tearDown(self):
        self.temp.cleanup()

    def mutate_json(self, name, fn):
        path = self.run_dir / name
        value = read_json(path)
        fn(value)
        write_json(path, value)

    def mutate_events(self, fn):
        path = self.run_dir / "events.jsonl"
        events = read_jsonl(path)
        fn(events)
        write_jsonl(path, events)

    def assert_rejected(self, text):
        result = oracle_run(self.run_dir)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any(text in error for error in result["errors"]), result["errors"])

    def test_historical_duplicate_consumer_stale_run_rejected(self):
        self.assert_rejected("duplicate/missing DMA consumers")

    def test_saved_bytes_corruption_rejected(self):
        self.mutate_json("stale-report-saved.json", lambda value: value.__setitem__("report_header_hex", "00" * 52))
        self.assert_rejected("saved stale-report artifact hash")

    def test_saved_generation_corruption_rejected(self):
        self.mutate_json("stale-report-saved.json", lambda value: value["header"].__setitem__("report_generation", 99))
        self.assert_rejected("does not match")

    def test_saved_hash_corruption_rejected(self):
        self.mutate_json("stale-report-reinjection.json", lambda value: value["result"].__setitem__("saved_sha256", "0" * 64))
        self.assert_rejected("artifact hash")

    def test_active_order_corruption_rejected(self):
        def mutate(events):
            active = next(e for e in events if e["event"] == "stale_report_rejected" and e["attrs"].get("hole_pending"))
            active["seq"] = max(e["seq"] for e in events) + 1
        self.mutate_events(mutate)
        self.assert_rejected("after recovery")

    def test_false_new_retry_rejected(self):
        self.mutate_json("stale-report-reinjection.json", lambda value: value["result"].__setitem__("new_retry_requests", 1))
        self.assert_rejected("without new retries")


class CheckerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2]
        candidates = sorted((root / "results/experiments/E2").glob("*/oracle.json"))
        cls.good = None
        recovered = None
        for candidate in candidates:
            result = read_json(candidate)
            if result.get("status") == "PASS":
                cls.good = cls.good or candidate.parent
                manifest = read_json(candidate.parent / "manifest.json")
                if manifest.get("case_id") == "single_loss":
                    recovered = candidate.parent
                    break
        cls.recovered = recovered
        if cls.good is None:
            raise unittest.SkipTest("requires one PASS E2 evidence run")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.temp.name) / "run"
        source = self.recovered or self.good
        shutil.copytree(source, self.run_dir)

    def tearDown(self):
        self.temp.cleanup()

    def mutate_jsonl(self, fn):
        path = self.run_dir / "events.jsonl"
        events = read_jsonl(path)
        fn(events)
        write_jsonl(path, events)

    def assert_rejected(self, text):
        result = oracle_run(self.run_dir)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any(text in error for error in result["errors"]), result["errors"])

    def test_good_evidence_passes(self):
        self.assertEqual(oracle_run(self.run_dir)["status"], "PASS")

    def test_missing_cqe_rejected(self):
        def mutate(events):
            index = next(i for i, e in enumerate(events) if e["event"] == "cqe")
            events.pop(index)
        self.mutate_jsonl(mutate)
        self.assert_rejected("CQE")
        failed = read_json(self.run_dir / "oracle.json")
        self.assertEqual(failed["completed_messages"], failed["accepted_messages"] - 1)

    def test_changed_cqe_bytes_rejected(self):
        def mutate(events):
            event = next(e for e in events if e["event"] == "cqe")
            event["attrs"]["bytes"] += 1
        self.mutate_jsonl(mutate)
        self.assert_rejected("CQE byte count")

    def test_fake_closed_loop_without_retry_rejected(self):
        if self.recovered is None:
            self.skipTest("requires a recovered loss run")
        def mutate(events):
            events[:] = [e for e in events if e["event"] not in {"retry_commit", "retry_sent"}]
        self.mutate_jsonl(mutate)
        self.assert_rejected("no real M3 RETRY")

    def test_duplicate_release_rejected(self):
        def mutate(events):
            event = copy.deepcopy(next(e for e in events
                                       if e["event"] == "lifecycle" and e["attrs"].get("action") == "release"))
            event["seq"] = max(e["seq"] for e in events) + 1
            events.append(event)
        self.mutate_jsonl(mutate)
        self.assert_rejected("duplicate release")

    def test_wrong_source_fingerprint_rejected(self):
        path = self.run_dir / "manifest.json"
        manifest = read_json(path)
        manifest["source"]["active_source_sha256"] = "0" * 64
        write_json(path, manifest)
        self.assert_rejected("active_source_sha256")

    def test_fake_terminal_without_cqe_rejected(self):
        def mutate(events):
            index = next(i for i, e in enumerate(events) if e["event"] == "cqe")
            events.pop(index)
        self.mutate_jsonl(mutate)
        self.assert_rejected("CQE")

    def test_reordered_retry_closure_rejected(self):
        if self.recovered is None:
            self.skipTest("requires a recovered loss run")
        def mutate(events):
            retry = next(e for e in events if e["event"] == "retry_commit")
            drop = next(e for e in events if e["event"] == "network_drop")
            retry["seq"], drop["seq"] = drop["seq"], retry["seq"]
        self.mutate_jsonl(mutate)
        self.assert_rejected("causal")

    def test_missing_events_rejected(self):
        (self.run_dir / "events.jsonl").unlink()
        with self.assertRaises(FileNotFoundError):
            oracle_run(self.run_dir)

    def _burst_fixture(self):
        source = Path(__file__).resolve().parents[2] / "results/experiments/E2/20261223-burst-loss-4-r2"
        if not source.is_dir():
            self.skipTest("requires historical one-drop burst run")
        shutil.rmtree(self.run_dir)
        shutil.copytree(source, self.run_dir)

    def test_historical_burst_without_dynamic_target_rejected_not_crashed(self):
        self._burst_fixture()
        result = oracle_run(self.run_dir)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("configured contiguous burst" in error for error in result["errors"]), result["errors"])

    def test_burst_multiple_dropped_messages_rejected(self):
        self._burst_fixture()
        def mutate(events):
            drop = copy.deepcopy(next(e for e in events if e["event"] == "network_drop"))
            drop["seq"] = max(e["seq"] for e in events) + 1
            drop["attrs"]["msg"] = 2
            drop["attrs"]["psn"] = 257
            events.append(drop)
        self.mutate_jsonl(mutate)
        self.assert_rejected("exactly one dropped message")


if __name__ == "__main__":
    unittest.main()
