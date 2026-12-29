"""Regression tests for the evidence index's synthetic-control classification."""
from __future__ import annotations

import importlib.util
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "experiment.py"
SPEC = importlib.util.spec_from_file_location("experiment_index", MODULE)
EXPERIMENT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXPERIMENT)


class EvidenceIndexTests(unittest.TestCase):
    def test_synthetic_negative_control_has_no_rtl_evidence_level(self):
        with tempfile.TemporaryDirectory() as temporary:
            results = Path(temporary)
            run = results / "E1" / "negative-controls" / "bad-connection"
            run.mkdir(parents=True)
            manifest = {
                "experiment_id": "E1", "run_id": "bad-connection",
                "case_id": "bad-connection", "status": "RUNNING",
                "evidence_class": "synthetic-negative-control",
                "source": {}, "harness": {},
            }
            (run / "manifest.json").write_text(json.dumps(manifest))
            (run / "validation.json").write_text(json.dumps({
                "status": "FAIL", "errors": ["missing events.jsonl"], "oracle": {},
            }))
            index = EXPERIMENT.index_runs(results)
            row = index["runs"][0]
            self.assertIsNone(row["evidence_level"])
            self.assertEqual(row["evidence_class"], "synthetic-negative-control")
            self.assertEqual(row["status"], "FAIL")

    def test_hash_checked_supersession_replaces_recorded_status(self):
        with tempfile.TemporaryDirectory() as temporary:
            results = Path(temporary)
            run = results / "E2" / "historical-burst"
            run.mkdir(parents=True)
            manifest = {"experiment_id": "E2", "run_id": "historical-burst",
                        "case_id": "burst_loss", "source": {}, "harness": {}}
            (run / "manifest.json").write_text(json.dumps(manifest))
            (run / "events.jsonl").write_text('{"event":"network_drop"}\n')
            (run / "validation.json").write_text(json.dumps({
                "status": "PASS", "errors": [], "oracle": {},
            }))
            hashes = {name: hashlib.sha256((run / name).read_bytes()).hexdigest()
                      for name in ("events.jsonl", "manifest.json", "validation.json")}
            (run / "revalidation-burst-scope.json").write_text(json.dumps({
                "supersedes_legacy_pass": True,
                "fresh_checker_status": "FAIL",
                "original_evidence_sha256": hashes,
            }))
            row = EXPERIMENT.index_runs(results)["runs"][0]
            self.assertEqual(row["recorded_status"], "PASS")
            self.assertEqual(row["status"], "FAIL")
            self.assertTrue(row["superseded"])
            self.assertEqual(row["supersession_record"],
                             "E2/historical-burst/revalidation-burst-scope.json")
            self.assertIsNone(row["supersession_error"])

            (run / "events.jsonl").write_text('{"event":"changed"}\n')
            row = EXPERIMENT.index_runs(results)["runs"][0]
            self.assertEqual(row["status"], "FAIL")
            self.assertTrue(row["superseded"])
            self.assertIn("revalidation evidence hash mismatch", row["supersession_error"])


if __name__ == "__main__":
    unittest.main()
