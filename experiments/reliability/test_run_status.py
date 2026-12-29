"""Regression tests for E2 run status and schema compatibility."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openrdma_flow_tb.evidence import read_json

ROOT = Path(__file__).resolve().parents[2]


class RunStatusTest(unittest.TestCase):
    def test_schema_accepts_failed_and_rejects_legacy_fail(self):
        schema = read_json(ROOT / "experiment-design/schema/run_manifest.schema.json")
        allowed = schema["properties"]["status"]["enum"]
        self.assertIn("FAILED", allowed)
        self.assertNotIn("FAIL", allowed)

    def test_runner_maps_oracle_fail_to_manifest_failed(self):
        # Keep this mapping in one tiny pure function so the runner test does
        # not need to invoke a simulator.
        from run_case import manifest_status
        self.assertEqual(manifest_status("FAIL"), "FAILED")
        self.assertEqual(manifest_status("PASS"), "PASS")
        self.assertEqual(manifest_status("EXPECTED_INCOMPLETE"), "EXPECTED_INCOMPLETE")

    def test_existing_legacy_fail_records_are_preserved(self):
        legacy = ROOT / "results/experiments/E2/20261223-negative-no-retry-4-r4/validation.json"
        if legacy.is_file():
            self.assertEqual(read_json(legacy)["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
