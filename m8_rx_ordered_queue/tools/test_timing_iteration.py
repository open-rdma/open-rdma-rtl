"""Fail-closed tests for the machine timing verdict, independent of Quartus."""
import csv
from pathlib import Path
import shutil
import tempfile
import unittest

import timing_iteration as timing


class TimingVerdictTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.reports = self.project / "reports"
        self.reports.mkdir()
        for name in ("m8_400mhz.sdc", "m8_core_400mhz.sdc"):
            shutil.copy2(timing.MODULE / "quartus" / name, self.project / name)
        output = self.project / "output_files"
        output.mkdir()
        (output / "m8.fit.summary").write_text(
            "Fitter Status : Successful\nDevice : AGIB027R29A1E2VC\n")
        (self.project / "m8.qsf").write_text(
            "set_global_assignment -name TOP_LEVEL_ENTITY mkRxOrderedQueueSynth\n")
        (self.reports / "clocks.rpt").write_text(
            "; m8_clk ; Base ; 2.500 ; 400.0 MHz ;\n")
        self.rows = []
        for group in ("all_internal", "core_internal"):
            for kind in ("setup", "hold", "recovery", "removal"):
                self.rows.append(dict(corner=1, condition="test", group=group,
                                      check=kind, slack_ns="0.100" if kind in
                                      {"setup", "hold"} else "N/A", **{"from": "a", "to": "b"}))
        self.write_rows()
        (self.reports / "corner_1_min_pulse_width.rpt").write_text(
            "Found 20 results (0 violated).\nWorst case slack is 0.500\n")
        (self.reports / "corner_1_check_timing.rpt").write_text("".join(
            f"; {name} ; 0 ;\n" for name in
            ("no_clock", "no_input_delay", "no_output_delay", "unsupported_latches")))
        (self.reports / "corner_1_unconstrained.rpt").write_text(
            "; Clock ; 0 ; 0 ;\n")
        (self.reports / "corner_1_fmax.rpt").write_text(
            "; 425.00 MHz ; 425.00 MHz ; m8_clk ; ;\n")

    def write_rows(self):
        with (self.reports / "summary.tsv").open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=(
                "corner", "condition", "group", "check", "slack_ns", "from", "to"), delimiter="\t")
            writer.writeheader()
            writer.writerows(self.rows)

    def inspect(self):
        return timing.inspect_reports(self.project, "AGIB027R29A1E2VC")

    def test_valid(self):
        self.assertTrue(self.inspect()["passed"])

    def test_negative_hold(self):
        self.rows[1]["slack_ns"] = "-0.001"
        self.write_rows()
        self.assertFalse(self.inspect()["passed"])

    def test_missing_setup(self):
        self.rows[0]["slack_ns"] = "N/A"
        self.write_rows()
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_fmax_below_target(self):
        (self.reports / "corner_1_fmax.rpt").write_text(
            "; 425.00 MHz ; 399.99 MHz ; m8_clk ; ;\n")
        self.assertFalse(self.inspect()["passed"])

    def test_wrong_clock_period(self):
        (self.reports / "clocks.rpt").write_text("; m8_clk ; Base ; 3.000 ;\n")
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_pulse_width_violation(self):
        (self.reports / "corner_1_min_pulse_width.rpt").write_text(
            "Found 20 results (1 violated).\nWorst case slack is -0.001\n")
        self.assertFalse(self.inspect()["passed"])

    def test_unconstrained_path(self):
        (self.reports / "corner_1_unconstrained.rpt").write_text("; Clock ; 1 ; 0 ;\n")
        self.assertFalse(self.inspect()["passed"])

    def test_constraint_issue(self):
        path = self.reports / "corner_1_check_timing.rpt"
        path.write_text(path.read_text().replace("no_clock ; 0", "no_clock ; 1"))
        self.assertFalse(self.inspect()["passed"])

    def test_changed_sdc(self):
        with (self.project / "m8_core_400mhz.sdc").open("a") as stream:
            stream.write("set_false_path -from [all_registers]\n")
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_empty_xml_rejected(self):
        path = self.project / "empty.xml"
        path.write_text("<testsuites/>")
        with self.assertRaises(RuntimeError):
            timing.verify_xml(path, 2)

    def test_failed_or_skipped_xml_rejected(self):
        path = self.project / "test.xml"
        for tag in ("failure", "error", "skipped"):
            path.write_text(f"<testsuite><testcase><{tag}/></testcase></testsuite>")
            with self.assertRaises(RuntimeError):
                timing.verify_xml(path, 1)


if __name__ == "__main__":
    unittest.main()
