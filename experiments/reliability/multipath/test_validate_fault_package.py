"""Negative tests for the independent E2-MP fault-package validator."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import validate_fault_package as vfp


class FakeFaultPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.run = Path(self.temp.name)
        (self.run / "export").mkdir()
        (self.run / "cases").mkdir()
        self.manifest = {
            "status": "PASS", "evidence_level": "network-only", "experiment_id": "E2",
            "case_id": "E2-MP-faults", "sustained_rtl_goodput_claimed": False,
            "rtl_receiver_connected": False,
            "artifacts": [], "harness": {"files": {}},
            "scoped_provenance_gate": {"status": "PASS", "production_source_sha256_current": "x"},
        }
        self.config = {"case_id": "E2-MP-faults", "network_scope": "network_only",
                       "parameters": {"no_fault": {}, "single_loss": {"lossPacket": 7},
                                      "burst_loss": {"lossBurstStart": 8, "lossBurstCount": 4},
                                      "path_skew": {"pathSkewNs": 200}},
                       "limitations": []}
        self.export = {"frame_count": 64, "scoped_source": {}}
        (self.run / "manifest.json").write_text(json.dumps(self.manifest))
        (self.run / "config.json").write_text(json.dumps(self.config))
        (self.run / "export/evidence.json").write_text(json.dumps(self.export))

    def add_artifact(self, name, data):
        path = self.run / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
        import hashlib
        self.manifest["artifacts"].append({"path": name, "sha256": hashlib.sha256(data.encode()).hexdigest(),
                                           "bytes": path.stat().st_size})
        (self.run / "manifest.json").write_text(json.dumps(self.manifest))

    def gate(self, expected, root):
        return {"status": "PASS", "production_source_sha256_current": "x"}

    def test_missing_artifact_rejected(self):
        self.manifest["artifacts"] = [{"path": "missing.tsv", "sha256": "0" * 64, "bytes": 1}]
        (self.run / "manifest.json").write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(RuntimeError, "missing artifact"):
            vfp.validate_fault_package(self.run)

    def test_artifact_hash_mismatch_rejected(self):
        self.add_artifact("extra.txt", "original")
        (self.run / "extra.txt").write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "artifact hash mismatch"):
            vfp.validate_fault_package(self.run)

    def test_saved_validation_mismatch_rejected(self):
        recomputed = {"a": {"report": {}, "independent_metrics": {}, "contract": {},
                            "control": "no_fault", "seed_run": 1}}
        saved = {"status": "PASS", "case_count": 12, "cases": {"a": {"report": {"sent": 1}}}}
        with self.assertRaisesRegex(RuntimeError, "exactly 12"):
            vfp.cross_check_saved_validation(saved, recomputed)

    def test_false_rtl_claim_rejected(self):
        self.manifest["rtl_receiver_connected"] = True
        (self.run / "manifest.json").write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(RuntimeError, "false RTL claim"):
            vfp.validate_fault_package(self.run)


if __name__ == "__main__":
    unittest.main()
