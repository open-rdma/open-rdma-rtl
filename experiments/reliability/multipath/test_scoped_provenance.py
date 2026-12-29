"""Mutation tests for E2-MP scoped provenance policy."""
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

import scoped_provenance as sp


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def state(files):
    prod = {k: v for k, v in files.items() if k.startswith(sp.PRODUCTION_ROOTS)}
    return {"production_source_sha256": hashlib.sha256(json.dumps(prod, sort_keys=True).encode()).hexdigest(),
            "files": prod, "global_source_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
            "global_files": files}


class ScopedProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.files = {"shared/a.py": digest("a"), "integrations/tx/src/A.bsv": digest("A"),
                      "experiments/submission/test_e1.py": digest("e1")}
        self.expected = state(self.files)

    def check(self, current):
        with patch.object(sp, "source_state", return_value={"files": current,
                "source_sha256": hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()}):
            return sp.require_scoped_match(self.expected, "/unused")

    def test_identical_passes(self):
        self.assertEqual(self.check(self.files)["status"], "PASS")

    def test_unrelated_experiment_change_recorded(self):
        current = dict(self.files)
        current["experiments/submission/test_e1.py"] = digest("changed")
        result = self.check(current)
        self.assertEqual(result["allowed_global_differences"], ["experiments/submission/test_e1.py"])

    def test_production_change_rejected(self):
        current = dict(self.files)
        current["shared/a.py"] = digest("changed")
        with self.assertRaisesRegex(RuntimeError, "dependency changed"):
            self.check(current)

    def test_non_experiment_change_rejected(self):
        current = dict(self.files)
        current["experiment-design/schema/events.schema.json"] = digest("changed")
        with self.assertRaisesRegex(RuntimeError, "outside unrelated"):
            self.check(current)

    def test_recorded_extension_allows_only_inventory_tools(self):
        expected = state({"shared/a.py": digest("a"), "shared/tools/acceptance_inventory.py": digest("old")})
        current = {"shared/a.py": digest("a"), "shared/tools/acceptance_inventory.py": digest("new"),
                   "shared/tools/tests/test_acceptance_inventory.py": digest("newtest")}
        with patch.object(sp, "source_state", return_value={"files": current,
                "source_sha256": hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()}):
            result = sp.require_recorded_extension_match(expected, "/unused")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(len(result["changed_production_dependencies"]), 2)

    def test_recorded_extension_rejects_other_dependency(self):
        expected = state({"shared/a.py": digest("a"), "shared/tools/acceptance_inventory.py": digest("old")})
        current = {"shared/a.py": digest("changed"), "shared/tools/acceptance_inventory.py": digest("new")}
        with patch.object(sp, "source_state", return_value={"files": current,
                "source_sha256": hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()}):
            with self.assertRaisesRegex(RuntimeError, "outside recorded allowance"):
                sp.require_recorded_extension_match(expected, "/unused")

    def test_successor_gate_allows_exact_index_tools(self):
        expected = state({"shared/a.py": digest("a"), "shared/tools/experiment.py": digest("old")})
        current = {"shared/a.py": digest("a"), "shared/tools/experiment.py": digest("new"),
                   "shared/tools/tests/test_experiment_index.py": digest("newtest"),
                   "shared/tools/acceptance_inventory.py": digest("inventory")}
        with patch.object(sp, "source_state", return_value={"files": current,
                "source_sha256": hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()}):
            result = sp.require_recorded_successor_match(expected, "/unused")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(len(result["changed_production_dependencies"]), 3)

    def test_successor_gate_rejects_actual_dependency(self):
        expected = state({"shared/a.py": digest("a"), "shared/tools/experiment.py": digest("old")})
        current = {"shared/a.py": digest("changed"), "shared/tools/experiment.py": digest("new")}
        with patch.object(sp, "source_state", return_value={"files": current,
                "source_sha256": hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()}):
            with self.assertRaisesRegex(RuntimeError, "outside recorded allowance"):
                sp.require_recorded_successor_match(expected, "/unused")

    def test_removed_production_file_rejected(self):
        current = dict(self.files)
        del current["integrations/tx/src/A.bsv"]
        with self.assertRaisesRegex(RuntimeError, "dependency changed"):
            self.check(current)


if __name__ == "__main__":
    unittest.main()
