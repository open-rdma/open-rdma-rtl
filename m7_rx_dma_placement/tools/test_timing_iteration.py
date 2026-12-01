"""Fail-closed checks for the M7 timing-result parser (no Quartus license needed)."""
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("timing_iteration", Path(__file__).with_name("timing_iteration.py"))
flow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flow)


class TimingParserTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.reports = self.project / "timing_reports"
        self.reports.mkdir()
        (self.project / "m7_400mhz.sdc").write_text((flow.MODULE / "quartus/m7_400mhz.sdc").read_text())
        (self.project / "m7_quartus.qsf").write_text(
            'set_global_assignment -name FAMILY "Agilex 7"\n'
            'set_global_assignment -name DEVICE AGIB027R29A1E2VC\n'
            'set_global_assignment -name SDC_FILE m7_400mhz.sdc\n')
        (self.project / "output_files").mkdir()
        (self.project / "output_files/m7_quartus.fit.summary").write_text("Fitter Status : Successful\n")
        (self.reports / "clocks.rpt").write_text("; CLK ; Base ; 2.500 ; 400.0 MHz ;\n")
        checks = ("no_clock", "multiple_clock", "no_input_delay", "no_output_delay",
                  "partial_input_delay", "partial_output_delay", "loops", "unsupported_latches")
        (self.reports / "check_timing.rpt").write_text("".join(f"; {name} ; 0 ;\n" for name in checks))
        (self.reports / "unconstrained_paths.rpt").write_text("".join(
            f"; {name} ; 0 ; 0 ;\n" for name in ("Illegal Clocks", "Unconstrained Clocks",
                                                "Unconstrained Input Ports", "Unconstrained Output Ports",
                                                "Paths from Unconstrained Input Ports (Pairs-Only)",
                                                "Paths to Unconstrained Output Ports (Pairs-Only)")))
        (self.reports / "corner_1_fmax.rpt").write_text("; 450.00 MHz ; 440.00 MHz ; CLK ; ;\n")
        (self.reports / "corner_1_min_pulse_width.rpt").write_text(
            "Found 20 results (0 violated).\nWorst case slack is 0.500\n")
        with (self.reports / "summary.tsv").open("w") as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(("corner", "condition", "group", "check", "slack_ns", "from", "to"))
            for group in ("all_paths", "core_internal"):
                for kind in ("setup", "hold", "recovery", "removal"):
                    writer.writerow((1, "slow", group, kind,
                                     "0.100" if kind in {"setup", "hold"} else "N/A", "a", "b"))

    def inspect(self):
        return flow.inspect_reports(self.project, "Agilex 7", "AGIB027R29A1E2VC")

    def test_valid_result(self):
        result = self.inspect()
        self.assertTrue(result["passed"])
        self.assertEqual(result["min_fmax_mhz"], 440)
        json.dumps(result)

    def test_negative_slack_fails(self):
        path = self.reports / "summary.tsv"
        path.write_text(path.read_text().replace("0.100", "-0.100", 1))
        self.assertFalse(self.inspect()["passed"])

    def test_low_restricted_fmax_fails(self):
        (self.reports / "corner_1_fmax.rpt").write_text("; 450.00 MHz ; 399.00 MHz ; CLK ; ;\n")
        self.assertFalse(self.inspect()["passed"])

    def test_unconstrained_fails(self):
        path = self.reports / "unconstrained_paths.rpt"
        path.write_text(path.read_text().replace("; 0 ; 0 ;", "; 1 ; 0 ;", 1))
        self.assertFalse(self.inspect()["passed"])

    def test_missing_checks_rejected(self):
        (self.reports / "check_timing.rpt").write_text("; no_clock ; 0 ;\n")
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_exceptions_rejected(self):
        path = self.project / "m7_400mhz.sdc"
        path.write_text(path.read_text() + "set_false_path -from [all_inputs]\n")
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_wrong_period_rejected(self):
        (self.reports / "clocks.rpt").write_text("; CLK ; Base ; 3.000 ; 333.3 MHz ;\n")
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_semicolon_exception_rejected(self):
        path = self.project / "m7_400mhz.sdc"
        path.write_text(path.read_text().replace("derive_clock_uncertainty",
                        "derive_clock_uncertainty; set_false_path -from [all_registers]"))
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_incomplete_ucp_rejected(self):
        path = self.reports / "unconstrained_paths.rpt"
        path.write_text("\n".join(path.read_text().splitlines()[:4]))
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_core_mode(self):
        (self.project / "m7_core_400mhz.sdc").write_text(
            (flow.MODULE / "quartus/m7_core_400mhz.sdc").read_text())
        qsf = (self.project / "m7_quartus.qsf").read_text()
        (self.project / "m7_core_400mhz.qsf").write_text(qsf.replace(
            "m7_400mhz.sdc", "m7_core_400mhz.sdc")
            + "set_instance_assignment -name VIRTUAL_PIN ON -to *\n"
            + "set_instance_assignment -name VIRTUAL_PIN OFF -to CLK\n")
        (self.project / "output_files/m7_core_400mhz.fit.summary").write_text("Fitter Status : Successful\n")
        self.assertTrue(flow.inspect_reports(self.project, "Agilex 7", "AGIB027R29A1E2VC", "core")["passed"])

    def test_extra_sdc_rejected(self):
        path = self.project / "m7_quartus.qsf"
        path.write_text(path.read_text() + "set_global_assignment -name SDC_FILE hidden.sdc\n")
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_pulse_width_failure(self):
        (self.reports / "corner_1_min_pulse_width.rpt").write_text(
            "Found 20 results (1 violated).\nWorst case slack is -0.010\n")
        self.assertFalse(self.inspect()["passed"])

    def test_nan_slack_rejected(self):
        path = self.reports / "summary.tsv"
        path.write_text(path.read_text().replace("0.100", "nan", 1))
        with self.assertRaises(RuntimeError):
            self.inspect()


if __name__ == "__main__":
    unittest.main()
