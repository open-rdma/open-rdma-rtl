"""Strict checks for the standalone timing verdict and generated harness."""
from pathlib import Path
import tempfile
import unittest

from export_rtl import ports, wrapper
from timing_iteration import fitter_period, inspect_reports, reset_sequence_requirements, verify_xml


class FitterMarginTests(unittest.TestCase):
    def test_conservative_picosecond_rounding(self):
        self.assertEqual(fitter_period(450, 0), 2.222)
        self.assertEqual(fitter_period(450, 0.25), 1.972)
        self.assertEqual(fitter_period(450, 0.2501), 1.971)
        self.assertEqual(fitter_period(400, 0.15), 2.35)

    def test_invalid_margin_rejected(self):
        for margin in (-0.1, float("nan"), float("inf"), 2.222, 2.2219):
            with self.subTest(margin=margin), self.assertRaises(ValueError):
                fitter_period(450, margin)


class ResetRequirementTests(unittest.TestCase):
    def test_extract_additional_cycles(self):
        report = "; Reset Sequence Requirement ;\n+----+\n; Clock Name ; Number of additional cycles ;\n; retx_clk ; 3 ;\n+----+\nNote: reset\n\n; Other ; 100 ;\n"
        self.assertEqual(reset_sequence_requirements(report), {"retx_clk": 3})

    def test_missing_requirement_rejected(self):
        with self.assertRaises(RuntimeError):
            reset_sequence_requirements("No reset report")


class HarnessTests(unittest.TestCase):
    def test_registered_boundary_and_reset(self):
        items = ports("input CLK;\ninput RST_N;\ninput [7 : 0] data;\noutput ready;\n")
        text = wrapper(items)
        self.assertIn("boundary_data <= data;", text)
        self.assertIn("ready <= boundary_ready;", text)
        self.assertIn(".RST_N(reset_n_q)", text)
        self.assertIn(".CLK(CLK)", text)

    def test_missing_reset_rejected(self):
        with self.assertRaises(RuntimeError):
            ports("input CLK;\noutput ready;\n")


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.reports = self.project / "timing_reports"
        self.reports.mkdir()
        (self.project / "output_files").mkdir()
        (self.project / "retx_core.sdc").write_text(
            "create_clock -name retx_clk -period 2.222222222 [get_ports CLK]\n"
            "set_false_path -from $virtual_inputs\nset_false_path -to [all_outputs]\n")
        (self.project / "output_files/retx_core.fit.summary").write_text("Fitter Status : Successful\n")
        self.write_rows()
        (self.reports / "corner_1_min_pulse_width.rpt").write_text(
            "Found 20 results (0 violated).\nWorst case slack is 0.5\n")
        (self.reports / "corner_1_fmax.rpt").write_text("; 460.00 MHz ; 460.00 MHz ; retx_clk ; ;\n")
        (self.reports / "check_timing.rpt").write_text("".join(
            f"; {name} ; 0 ;\n" for name in ("no_clock", "no_input_delay", "no_output_delay", "unsupported_latches")))
        (self.reports / "unconstrained_paths.rpt").write_text("; register to register ; 0 ; 0 ;\n")

    def write_rows(self, negative=None, missing=None):
        lines = ["corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto\n"]
        for group in ("all_internal", "core_internal"):
            for kind in ("setup", "hold", "recovery", "removal"):
                if kind == missing:
                    continue
                slack = "-0.01" if kind == negative else "0.02"
                lines.append(f"1\tslow\t{group}\t{kind}\t{slack}\ta\tb\n")
        (self.reports / "summary.tsv").write_text("".join(lines))

    def test_pass(self):
        self.assertTrue(inspect_reports(self.project, 450)["timing_passed"])

    def test_every_negative_check_fails(self):
        for kind in ("setup", "hold", "recovery", "removal"):
            with self.subTest(kind=kind):
                self.write_rows(negative=kind)
                self.assertFalse(inspect_reports(self.project, 450)["timing_passed"])

    def test_missing_corner_check_is_flow_failure(self):
        self.write_rows(missing="hold")
        with self.assertRaises(RuntimeError):
            inspect_reports(self.project, 450)

    def test_fmax_failure(self):
        (self.reports / "corner_1_fmax.rpt").write_text("; 449.99 MHz ; 449.99 MHz ; retx_clk ; ;\n")
        self.assertFalse(inspect_reports(self.project, 450)["timing_passed"])

    def test_internal_exception_rejected(self):
        with (self.project / "retx_core.sdc").open("a") as stream:
            stream.write("set_false_path -from [get_registers *]\n")
        with self.assertRaises(RuntimeError):
            inspect_reports(self.project, 450)

    def test_unconstrained_failure(self):
        (self.reports / "unconstrained_paths.rpt").write_text("; register to register ; 1 ; 0 ;\n")
        self.assertFalse(inspect_reports(self.project, 450)["timing_passed"])

    def test_skipped_regression_rejected(self):
        xml = self.project / "results.xml"
        xml.write_text("<testsuite><testcase><skipped/></testcase></testsuite>")
        with self.assertRaises(RuntimeError):
            verify_xml(xml)


if __name__ == "__main__":
    unittest.main()
