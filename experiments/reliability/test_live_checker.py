#!/usr/bin/env python3
"""Negative controls for the saved live-evidence checker."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_live_saved import validate

ROOT = Path(__file__).resolve().parents[2]
GOOD = ROOT / "results/experiments/E2/live-gpu-20261223"


class SavedLiveCheckerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.package = Path(self.temp.name) / "live"
        shutil.copytree(GOOD, self.package)

    def tearDown(self):
        self.temp.cleanup()

    def test_good_package_passes(self):
        self.assertEqual(validate(self.package)["status"], "PASS")

    def test_missing_artifact_rejected(self):
        (self.package / "loss_recovered/result.json").unlink()
        result = validate(self.package)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("missing required artifact" in error for error in result["errors"]))

    def test_modified_count_rejected(self):
        path = self.package / "loss_recovered/result.json"
        value = json.loads(path.read_text())
        value["cqes"] = 5
        path.write_text(json.dumps(value))
        result = validate(self.package)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("counts differ" in error for error in result["errors"]))

    def test_modified_hash_rejected(self):
        path = self.package / "harness-snapshot/ns3/cocotb/gpu_validation.py"
        path.write_text(path.read_text() + "\n# mutation\n")
        result = validate(self.package)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("hash mismatch" in error for error in result["errors"]))


if __name__ == "__main__":
    unittest.main()
