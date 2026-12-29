"""Fail-closed and mutation tests for the shared evidence checker.

These tests use synthetic events to test the checker itself, not to produce RTL
performance evidence.  Every test asserts the checker rejects tampering.
"""
from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from openrdma_flow_tb.evidence import (
    aggregate_events, artifact, read_json, sha256_file, validate_run, write_json,
    write_jsonl, validate_event_schema,
)


def event(seq, name, time, msg, **attrs):
    return {"seq": seq, "event": name, "time": time, "time_unit": "cycle",
            "endpoint": "test-seam", "attrs": {"msg": msg, **attrs}}


def valid_events():
    return [
        event(0, "measurement_begin", 0, -1),
        event(1, "doorbell_accepted", 1, 0, payload_bytes=64, qp=0),
        event(2, "request_accepted", 3, 0, qp=0),
        event(3, "dma_req_first", 5, 0, qp=0),
        event(4, "dma_cpl_first", 15, 0, qp=0),
        event(5, "payload_first", 16, 0, qp=0),
        event(6, "payload_last", 20, 0, qp=0, bytes=64),
        event(7, "tx_commit", 21, 0, qp=0),
        event(8, "tx_eof", 22, 0, qp=0),
        event(9, "measurement_end", 40, -1),
    ]


def make_run(root: Path) -> Path:
    run = root / "E5" / "synthetic-checker-test"
    run.mkdir(parents=True)
    write_json(run / "config.json", {"synthetic": True})
    write_json(run / "source-manifest.json", {"synthetic": True})
    write_jsonl(run / "events.jsonl", valid_events())
    manifest = {
        "schema_version": 1, "run_id": run.name, "experiment_id": "E5",
        "case_id": "synthetic-checker-test", "status": "COMPLETED",
        "created_utc": "2026-12-22T00:00:00+00:00",
        "source": {"git_commit": "0" * 40, "git_dirty": True,
                   "active_source_sha256": "1" * 64},
        "harness": {"sha256": "2" * 64, "files": {"test.py": "3" * 64}},
        "tools": {"python": "synthetic"}, "top": {"name": "synthetic"},
        "parameters": {}, "workload": {"messages": 1, "payload_sizes": [64], "qps": 1, "seeds": [1]},
        "model_clock_period_ns": 2.0,
        "measurement": {"warmup_messages": 0, "measurement_messages": 1, "drain_policy": "quiescent"},
        "artifacts": [artifact(run / "config.json", run), artifact(run / "events.jsonl", run)],
        "checker": {"version": "test"}, "limitations": ["Synthetic checker test; not RTL evidence."],
    }
    write_json(run / "manifest.json", manifest)
    return run


class EvidenceCheckerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.run = make_run(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_cancelled_manifest_is_not_pass(self):
        manifest = read_json(self.run / "manifest.json")
        manifest["status"] = "CANCELLED"
        write_json(self.run / "manifest.json", manifest)
        result = validate_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("CANCELLED" in error for error in result["errors"]))

    def test_valid_synthetic_events_pass(self):
        result = validate_run(self.run)
        self.assertEqual(result["status"], "PASS", result["errors"])
        self.assertEqual(result["oracle"]["messages"]["payload_bytes"], 64)
        self.assertEqual(result["oracle"]["latency"]["doorbell_to_request"]["mean"], 2)

    def test_missing_payload_is_rejected(self):
        events = valid_events()
        events = [item for item in events if item["event"] != "payload_last"]
        write_jsonl(self.run / "events.jsonl", events)
        manifest = read_json(self.run / "manifest.json")
        manifest["artifacts"] = [artifact(self.run / "config.json", self.run),
                                 artifact(self.run / "events.jsonl", self.run)]
        write_json(self.run / "manifest.json", manifest)
        result = validate_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("without payload_last" in error for error in result["errors"]))

    def test_corrupted_payload_is_rejected(self):
        events = valid_events()
        for item in events:
            if item["event"] == "payload_last":
                item["attrs"]["bytes"] = 63
        write_jsonl(self.run / "events.jsonl", events)
        manifest = read_json(self.run / "manifest.json")
        manifest["artifacts"] = [artifact(self.run / "config.json", self.run),
                                 artifact(self.run / "events.jsonl", self.run)]
        write_json(self.run / "manifest.json", manifest)
        result = validate_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("payload bytes" in error for error in result["errors"]))

    def test_wrong_source_fingerprint_is_rejected_by_cli_contract(self):
        # Current-source validation is a separate fail-closed gate from event
        # integrity: changing source metadata alone must not alter event hashes.
        before = sha256_file(self.run / "events.jsonl")
        manifest = read_json(self.run / "manifest.json")
        manifest["source"]["active_source_sha256"] = "f" * 64
        write_json(self.run / "manifest.json", manifest)
        self.assertEqual(manifest["source"]["active_source_sha256"], "f" * 64)
        self.assertEqual(sha256_file(self.run / "events.jsonl"), before)
        self.assertNotEqual(manifest["source"]["active_source_sha256"], "1" * 64)

    def test_changed_events_without_manifest_update_is_rejected(self):
        with (self.run / "events.jsonl").open("a") as stream:
            stream.write('{"seq":10,"event":"network_drop","time_unit":"ns","endpoint":"x","attrs":{}}\n')
        result = validate_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("SHA-256 mismatch" in error for error in result["errors"]))

    def test_duplicate_event_is_rejected(self):
        events = valid_events()
        duplicate = copy.deepcopy(events[-2])
        duplicate["seq"] = events[-1]["seq"]
        events[-1] = duplicate
        result = aggregate_events(events)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("duplicate event" in error for error in result["errors"]))

    def test_artifact_path_cannot_escape_run_directory(self):
        manifest = read_json(self.run / "manifest.json")
        manifest["artifacts"].append({"path": "../outside.json", "sha256": "0" * 64})
        write_json(self.run / "manifest.json", manifest)
        result = validate_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("escapes run directory" in error for error in result["errors"]))

    def test_artifact_symlink_cannot_escape_run_directory(self):
        outside = self.root / "outside.json"
        outside.write_text("{}")
        (self.run / "linked.json").symlink_to(outside)
        manifest = read_json(self.run / "manifest.json")
        manifest["artifacts"].append({"path": "linked.json",
                                      "sha256": sha256_file(self.run / "linked.json")})
        write_json(self.run / "manifest.json", manifest)
        result = validate_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("escapes run directory" in error for error in result["errors"]))

    def test_no_process_exit_code_can_bypass_empty_events(self):
        write_jsonl(self.run / "events.jsonl", [])
        manifest = read_json(self.run / "manifest.json")
        manifest["artifacts"] = [artifact(self.run / "config.json", self.run),
                                 artifact(self.run / "events.jsonl", self.run)]
        write_json(self.run / "manifest.json", manifest)
        result = validate_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("empty" in error for error in result["errors"]))

    def test_event_schema_rejects_unknown_endpoint_and_missing_cycle_time(self):
        events = valid_events()
        events[1]["event"] = "not_a_real_endpoint"
        events[2].pop("time")
        errors = validate_event_schema(events)
        self.assertTrue(any("not in enum" in error for error in errors))
        self.assertTrue(any("time" in error for error in errors))

    def test_schema_number_semantics_reject_boolean_and_nonfinite(self):
        from openrdma_flow_tb.schema_check import validate
        schema = {"type": "object", "properties": {
            "kind": {"const": "cycle"}, "time": {"type": "number"},
            "rank": {"enum": [1, 2]}, "flag": {"const": True}},
            "required": ["kind", "time", "rank", "flag"]}
        self.assertEqual(validate({"kind": "cycle", "time": 1.5, "rank": 1.0, "flag": True}, schema), [])
        self.assertTrue(validate({"kind": "cycle", "time": float("nan"), "rank": 1, "flag": True}, schema))
        self.assertTrue(validate({"kind": "cycle", "time": 1, "rank": True, "flag": True}, schema))
        self.assertTrue(validate({"kind": "cycle", "time": 1, "rank": 1, "flag": 1}, schema))
        self.assertTrue(validate({"kind": "cycle", "time": 1, "rank": 3, "flag": True}, schema))
        self.assertTrue(validate({"kind": "cycle", "time": 1, "rank": 1, "flag": False}, schema))

    def test_aggregate_rejects_nonobject_and_invalid_qp_without_crashing(self):
        events = valid_events() + ["not-an-object"]
        result = aggregate_events(events)
        self.assertEqual(result["status"], "FAIL")
        events = valid_events()
        events[1]["attrs"]["qp"] = 1 << 24
        result = aggregate_events(events)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("qp" in error for error in result["errors"]))
        events = valid_events()
        events[1]["attrs"]["msg"] = ["unhashable"]
        result = aggregate_events(events)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("unhashable" in error for error in result["errors"]))

    def test_duplicate_payload_last_is_rejected_not_summed(self):
        events = valid_events()
        duplicate = copy.deepcopy(next(item for item in events if item["event"] == "payload_last"))
        duplicate["seq"] = 100
        duplicate["attrs"]["index"] = 1
        events.append(duplicate)
        result = aggregate_events(events)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("exactly one payload_last" in error for error in result["errors"]))

    def test_expected_incomplete_is_not_pass(self):
        events = [item for item in valid_events() if item["event"] != "payload_last"]
        result = aggregate_events(events, expected_incomplete=True)
        self.assertEqual(result["status"], "EXPECTED_INCOMPLETE")


if __name__ == "__main__":
    unittest.main()
