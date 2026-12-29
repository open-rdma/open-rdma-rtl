"""Negative controls for the E1 independent domain checker.

Each control mutates raw evidence, never a summary, and must be rejected.
"""
from __future__ import annotations

import copy
import hashlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared/python"))
sys.path.insert(0, str(ROOT / "experiments/submission"))
sys.path.insert(0, str(ROOT / "experiments/submission/tools"))

from e1 import current_harness_hash, domain_check, normalized_workload
from model_wqe import SimConfig, simulate
from openrdma_flow_tb.evidence import aggregate_events, read_json, sha256_file
from openrdma_flow_tb.provenance import source_state


class E1NegativeControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = source_state(ROOT)
        cls.config = SimConfig(messages=2, payload_size=1024, qps=1,
                               dma_outstanding=2, dma_latency=0,
                               completion_order="in_order", stall="none")
        cls.workload = normalized_workload(cls.config)
        cls.result = simulate("B0", cls.workload)
        cls.harness = {"files": {}, "sha256": current_harness_hash({})}

    def check(self, events):
        return domain_check(events, self.workload, "B0", self.source, self.harness)

    def test_clean_evidence_passes(self):
        self.assertEqual(self.check(self.result.events)["status"], "PASS")
        self.assertEqual(aggregate_events(self.result.events)["status"], "PASS")

    def test_dropped_doorbell_is_rejected(self):
        events = copy.deepcopy(self.result.events)
        events.pop(next(i for i, e in enumerate(events) if e["event"] == "doorbell_accepted"))
        self.assertEqual(self.check(events)["status"], "FAIL")

    def test_dropped_dma_event_is_rejected(self):
        events = copy.deepcopy(self.result.events)
        events.pop(next(i for i, e in enumerate(events) if e["event"] == "dma_req_first"))
        self.assertEqual(self.check(events)["status"], "FAIL")

    def test_modified_payload_bytes_are_rejected(self):
        events = copy.deepcopy(self.result.events)
        event = next(e for e in events if e["event"] == "payload_last")
        event["attrs"]["bytes"] += 1
        self.assertEqual(self.check(events)["status"], "FAIL")

    def test_modified_payload_fingerprint_is_rejected(self):
        events = copy.deepcopy(self.result.events)
        event = next(e for e in events if e["event"] == "payload_last")
        event["attrs"]["payload_sha256"] = "0" * 64
        self.assertEqual(self.check(events)["status"], "FAIL")

    def test_wrong_request_fingerprint_is_rejected(self):
        events = copy.deepcopy(self.result.events)
        event = next(e for e in events if e["event"] == "request_accepted")
        event["attrs"]["semantic_request_sha256"] = "f" * 64
        self.assertEqual(self.check(events)["status"], "FAIL")

    def test_wrong_source_fingerprint_is_rejected(self):
        bad = copy.deepcopy(self.source)
        bad["source_sha256"] = "0" * 64
        self.assertEqual(domain_check(self.result.events, self.workload, "B0", bad, self.harness)["status"], "FAIL")

    def test_historical_source_is_not_compared_to_current_tree(self):
        historical = copy.deepcopy(self.source)
        historical["source_sha256"] = current_harness_hash({})
        historical["files"] = {}
        historical_harness = {"files": {}, "sha256": current_harness_hash({})}
        self.assertEqual(domain_check(self.result.events, self.workload, "B0",
            historical, historical_harness)["status"], "PASS")
        self.assertEqual(domain_check(self.result.events, self.workload, "B0",
            historical, historical_harness, require_current_source=True)["status"], "FAIL")

    def test_multi_chunk_dma_last_markers_are_checked(self):
        cfg = SimConfig(messages=1, payload_size=16384, qps=1, dma_outstanding=4,
                        dma_latency=0, completion_order="in_order", stall="none")
        workload = normalized_workload(cfg)
        result = simulate("B0", workload)
        source = {"source_sha256": current_harness_hash({}), "files": {}}
        harness = {"files": {}, "sha256": current_harness_hash({})}
        self.assertEqual(domain_check(result.events, workload, "B0", source, harness)["status"], "PASS")
        events = copy.deepcopy(result.events)
        events = [e for e in events if e["event"] != "dma_req_last"]
        self.assertEqual(domain_check(events, workload, "B0", source, harness)["status"], "FAIL")

    def test_changed_current_harness_does_not_invalidate_frozen_history(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = root / "current"
            current.mkdir()
            path = current / "harness.py"
            path.write_text("x = 1\n")
            files = {str(path): sha256_file(path)}
            harness = {"files": files, "sha256": current_harness_hash(files)}
            path.write_text("x = 2\n")  # legitimate later instrumentation
            historical = domain_check(self.result.events, self.workload, "B0", self.source, harness)
            self.assertEqual(historical["status"], "PASS")
            self.assertFalse(historical["harness_verification"]["byte_level_reproduction"])
            self.assertFalse(historical["harness_verification"]["current_tree_compared"])
            strict = domain_check(self.result.events, self.workload, "B0", self.source, harness,
                                  require_current_harness=True)
            self.assertEqual(strict["status"], "FAIL")
            self.assertIn("current harness fingerprint differs", " ".join(strict["errors"]))

    def test_archived_harness_snapshot_is_verified(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "harness.py"
            path.write_text("x = 1\n")
            files = {str(path): sha256_file(path)}
            harness = {"files": files, "sha256": current_harness_hash(files)}
            path.write_text("x = 2\n")
            result = domain_check(self.result.events, self.workload, "B0", self.source, harness,
                                  harness_snapshot_root=root)
            self.assertEqual(result["status"], "FAIL")
            path.write_text("x = 1\n")
            result = domain_check(self.result.events, self.workload, "B0", self.source, harness,
                                  harness_snapshot_root=root)
            self.assertEqual(result["status"], "PASS")
            self.assertTrue(result["harness_verification"]["byte_level_reproduction"])

    def test_b2_runner_refuses_nonempty_output(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "evidence.txt"
            marker.write_text("preserve me")
            result = subprocess.run([sys.executable, str(ROOT/"experiments/submission/tools/run_b2.py"),
                "--config", "unused.json", "--out", directory], text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Refusing to overwrite", result.stdout)
            self.assertEqual(marker.read_text(), "preserve me")

    def test_saved_bad_connection_control_failed_closed(self):
        control = ROOT / "results/experiments/E1/negative-controls/bad-connection"
        result = read_json(control / "negative-control-result.json")
        self.assertEqual(result["expected"], "FAIL")
        self.assertEqual(result["validator_status"], "FAIL")
        self.assertNotEqual(result["validator_exit_code"], 0)
        self.assertTrue(result["passed_negative_control"])
        self.assertTrue(any("missing events.jsonl" in error for error in result["errors"]))

    def test_shared_oracle_rejects_modified_payload(self):
        events = copy.deepcopy(self.result.events)
        event = next(e for e in events if e["event"] == "payload_last")
        event["attrs"]["bytes"] += 8
        self.assertEqual(aggregate_events(events)["status"], "FAIL")

    def test_validate_run_is_idempotent(self):
        import tempfile
        from openrdma_flow_tb.evidence import validate_run
        from e1 import finalize_run
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "idempotence"
            run.mkdir()
            from openrdma_flow_tb.evidence import write_jsonl
            write_jsonl(run / "events.jsonl", self.result.events)
            summary = finalize_run(run, "B0", self.config, self.workload,
                copy.deepcopy(self.result.events), self.source, self.harness,
                self.check(self.result.events), aggregate_events(self.result.events),
                "PASS", self.result.summary)
            self.assertEqual(summary["status"], "PASS")
            self.assertEqual(validate_run(run)["status"], "PASS")
            self.assertEqual(validate_run(run)["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
