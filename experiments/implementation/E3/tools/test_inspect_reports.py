import unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from inspect_reports import parse_fit, parse_synthesis, parse_corners


class InspectorTests(unittest.TestCase):
    def test_fit_and_synthesis_namespaces(self):
        summary = """Fitter Status : Successful
Logic utilization (in ALMs) : 1,234 / 912,800
Total dedicated logic registers : 5,678
Total block memory bits : 98,304
Total RAM Blocks : 12
Total DSP Blocks : 0
Total PLLs : 0
"""
        report = "; dut|ram ; M20K ; Simple Dual Port ;\nInferred altsyncram megafunction from the following design logic: x\n"
        got = parse_fit(summary, report)
        self.assertEqual(got["fitter_alms"], 1234)
        self.assertEqual(got["fitter_block_memory_bits"], 98304)
        self.assertEqual(got["fitter_m20k"], 12)
        self.assertEqual(got["ram_inference_status"], "INFERRED")
        self.assertNotIn("synthesis_estimate_raw", got)

    def test_synthesis_estimate_is_separate(self):
        summary = """Synthesis Status : Successful
Logic utilization estimate (in ALMs) : 999 / 912,800
Total dedicated logic registers : 111
Estimated DSP Blocks Post-Merging : 0
"""
        got = parse_synthesis(summary)
        self.assertEqual(got["syn_alm_estimation"], 999)
        self.assertEqual(got["syn_register_estimation"], 111)
        self.assertFalse(any(key.startswith("fitter_") for key in got))

    def test_missing_corner_reports_fail_closed(self):
        got = parse_corners(Path("/nonexistent/e3-reports"), "rev")
        self.assertFalse(got["passed"])
        self.assertIsNone(got["lowest_fmax_mhz"])

    def test_negative_slack_is_retained(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "summary.tsv").write_text(
                "corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto\n"
                "1\tSlow\tall_internal\tsetup\t-0.010\ta\tb\n"
                "1\tSlow\tall_internal\thold\t0.000\ta\tb\n")
            (p / "corner_1_min_pulse_width.rpt").write_text("Found 1 results (0 violated). Worst case slack is 0.100\n")
            (p / "corner_1_fmax.rpt").write_text("; 399.000 MHz ; 399.000 MHz ; rev ;\n")
            (p / "path_set_tns.tsv").write_text(
                "corner\tcondition\tgroup\tcheck\trequested_max_paths\treported_paths\tunique_endpoints\tnegative_endpoints\ttns_ns\tcoverage\n"
                "1\tSlow\tall_internal\tsetup\t100000\t2\t2\t1\t0.010000000\tEXHAUSTIVE_REQUESTED_PATH_SET\n"
                "1\tSlow\tall_internal\thold\t100000\t2\t2\t0\t0.000000000\tEXHAUSTIVE_REQUESTED_PATH_SET\n")
            got = parse_corners(p, "rev")
            self.assertFalse(got["passed"])
            self.assertEqual(got["worst_setup_slack_ns"], -0.01)
            self.assertEqual(got["corners"][0]["path_set_tns"]["setup"]["tns_ns"], 0.01)
            self.assertEqual(got["corners"][0]["path_set_tns"]["setup"]["unique_endpoints"], 2)
            self.assertEqual(got["corners"][0]["path_set_tns"]["setup"]["coverage"], "EXHAUSTIVE_REQUESTED_PATH_SET")
            self.assertTrue(any("negative setup" in x for x in got["problems"]))
            self.assertTrue(any("below 400" in x for x in got["problems"]))

    def test_truncated_tns_is_not_full_design(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "summary.tsv").write_text(
                "corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto\n"
                "1\tSlow\tall_internal\tsetup\t-1.000\ta\tb\n"
                "1\tSlow\tall_internal\thold\t0.000\ta\tb\n")
            (p / "corner_1_min_pulse_width.rpt").write_text("Found 1 results (0 violated). Worst case slack is 0.100\n")
            (p / "corner_1_fmax.rpt").write_text("; 401 MHz ; 401 MHz ; rev ;\n")
            (p / "path_set_tns.tsv").write_text(
                "corner\tcondition\tgroup\tcheck\trequested_max_paths\treported_paths\tunique_endpoints\tnegative_endpoints\ttns_ns\tcoverage\n"
                "1\tSlow\tall_internal\tsetup\t2\t2\t2\t2\t3.000000000\tTRUNCATED_PATH_SET_NOT_FULL_DESIGN\n"
                "1\tSlow\tall_internal\thold\t2\t2\t2\t0\t0.000000000\tTRUNCATED_PATH_SET_NOT_FULL_DESIGN\n")
            got = parse_corners(p, "rev")
            self.assertEqual(got["worst_path_set_setup_tns_ns"], 3.0)
            self.assertEqual(got["corners"][0]["path_set_tns"]["setup"]["coverage"], "TRUNCATED_PATH_SET_NOT_FULL_DESIGN")
            self.assertNotIn("full_design_tns_ns", got)

if __name__ == "__main__": unittest.main()
