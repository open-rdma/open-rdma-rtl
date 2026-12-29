"""Conservative acceptance inventory grouping, including E2-MP evidence."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "acceptance_inventory.py"
SPEC = importlib.util.spec_from_file_location("acceptance_inventory", MODULE)
INVENTORY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INVENTORY)


class AcceptanceInventoryTests(unittest.TestCase):
    def test_multipath_runs_are_not_lost_or_counted_twice(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results" / "experiments"
            results.mkdir(parents=True)
            (results / "index.json").write_text(json.dumps({"runs": [
                {"experiment_id": "E2", "run_dir": "E2/local/run", "status": "PASS"},
                {"experiment_id": "E2", "run_dir": "E2-MP/network/run", "status": "PASS"},
                {"experiment_id": "E1", "run_dir": "E1/superseded/run",
                 "status": "FAIL", "superseded": True},
            ]}))
            output = results / "acceptance-inventory.json"
            import sys
            previous = sys.argv
            try:
                sys.argv = [str(MODULE), "--root", str(root), "--json", str(output)]
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(INVENTORY.main(), 0)
            finally:
                sys.argv = previous
            inventory = json.loads(output.read_text())
            self.assertFalse(inventory["complete"])
            self.assertEqual(inventory["packages"]["E2"]["validated_runs"], 1)
            self.assertEqual(inventory["packages"]["E2-MP"]["validated_runs"], 1)
            self.assertEqual(inventory["packages"]["E1"]["validated_runs"], 0)
            self.assertEqual(inventory["packages"]["E1"]["superseded_runs"], 1)
            self.assertTrue(all(package["acceptance"] == "REVIEW_REQUIRED"
                                for package in inventory["packages"].values()))


if __name__ == "__main__":
    unittest.main()
