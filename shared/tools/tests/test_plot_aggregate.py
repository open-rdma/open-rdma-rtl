"""Tests for aggregate-only figure generation (synthetic renderer inputs)."""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "plot_aggregate.py"
SPEC = importlib.util.spec_from_file_location("plot_aggregate", MODULE)
PLOT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PLOT)


class PlotTests(unittest.TestCase):
    def test_line_figure_embeds_source_hash_and_refuses_missing_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "aggregate.csv"
            source.write_text("variant,x,y\nA,0,1\nA,1,2\n")
            rows, digest = PLOT.read_rows(source)
            svg = PLOT.line_chart(rows, "x", "y", "variant", "Test", "x", "y", source.name, digest)
            root = ET.fromstring(svg)
            self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
            self.assertIn(digest[:16], svg)
            self.assertIn("Test", svg)
            with self.assertRaises(ValueError):
                PLOT.line_chart(rows, "x", "missing", "variant", "Test", "x", "y", source.name, digest)

    def test_more_than_four_series_is_rejected_not_rainbowed(self):
        rows = [{"variant": f"V{i}", "x": 0, "y": i} for i in range(5)]
        with self.assertRaisesRegex(ValueError, "exceeds four"):
            PLOT.line_chart(rows, "x", "y", "variant", "Test", "x", "y", "synthetic", "0" * 64)

    def test_bar_figure_handles_negative_and_zero_values(self):
        rows = [{"case": "a", "value": -1}, {"case": "b", "value": 0}, {"case": "c", "value": 2}]
        svg = PLOT.bar_chart(rows, "case", "value", "Test", "case", "value", "synthetic", "0" * 64)
        ET.fromstring(svg)
        self.assertIn("direct labels", svg)
        self.assertIn("<path", svg)


if __name__ == "__main__":
    unittest.main()
