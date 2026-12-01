"""Fail-closed tests for M6 timing verdicts; fixtures are synthetic, not FPGA evidence."""
import csv
from pathlib import Path
import tempfile
import unittest

from timing_iteration import inspect_reports, verify_xml


class TimingVerdictTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.output = self.project / "output_files"
        self.output.mkdir()
        (self.output / "m6_complete.tsv").write_text("corners\tperiod_ns\n2\t2.5\n")
        (self.project / "m6_core_400mhz.sdc").write_text(
            "set_false_path -from $virtual_inputs\nset_false_path -to [all_outputs]\n")
        (self.project / "m6_400mhz.sdc").write_text("set_false_path -from [get_ports RST_N]\n")
        (self.output / "m6_400mhz.fit.summary").write_text(
            "Fitter Status : Successful\nFamily : Agilex 7\nDevice : AGIB027R29A1E2VC\n")
        (self.output / "m6_400mhz.fit.rpt").write_text(
            "; Fitter RAM Summary ;\n+---+\n"
            "; Name ; Type ; Port A Depth ; Port A Width ; M20K blocks ;\n+---+\n"
            "; core_pendingPackets|RAM|auto_generated ; M20K ; 64 ; 217 ; 6.000 ;\n+---+\n")
        self.rows = [dict(corner=str(corner), condition=f"corner {corner}", group=group,
                          check=kind, slack_ns="0.100" if kind in {"setup", "hold"} else "N/A",
                          **{"from": "reg_a", "to": "reg_b"})
                     for corner in (1, 2) for group in ("all", "internal", "core_internal")
                     for kind in ("setup", "hold", "recovery", "removal")]
        self.write_rows()
        for corner in (1, 2):
            (self.output / f"m6_corner{corner}_fmax.rpt").write_text("; 450.00 MHz ; 450.00 MHz ; m6_clk ;\n")
            (self.output / f"m6_corner{corner}_min_pulse_width.rpt").write_text(
                "Found 20 results (0 violated).\nWorst case slack is 0.100\n")
        (self.output / "m6_check_timing.rpt").write_text("".join(
            f"; {check} ; 0 ;\n" for check in
            ("no_clock", "no_input_delay", "no_output_delay", "unsupported_latches")))
        (self.output / "m6_unconstrained.rpt").write_text("; Register to Register ; 0 ; 0 ;\n")

    def write_rows(self):
        with (self.output / "m6_summary.tsv").open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(self.rows[0]), delimiter="\t")
            writer.writeheader()
            writer.writerows(self.rows)

    def inspect(self):
        return inspect_reports(self.project, "AGIB027R29A1E2VC", "Agilex 7")

    def test_pass(self):
        self.assertTrue(self.inspect()["passed"])

    def test_wrong_pending_ram_depth_rejected(self):
        path = self.output / "m6_400mhz.fit.rpt"
        path.write_text(path.read_text().replace("; 64 ;", "; 32 ;"))
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_pending_memory_in_logic_rejected(self):
        path = self.output / "m6_400mhz.fit.rpt"
        path.write_text(path.read_text().replace("; M20K ;", "; Logic ;"))
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_core_scope(self):
        self.assertTrue(inspect_reports(self.project, "AGIB027R29A1E2VC", "Agilex 7", "core")["passed"])

    def test_entire_corner_missing_rejected(self):
        self.rows = [r for r in self.rows if r["corner"] == "1"]
        self.write_rows()
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_wrong_period_rejected(self):
        (self.output / "m6_complete.tsv").write_text("corners\tperiod_ns\n2\t3.0\n")
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_negative_hold_fails_despite_fast_fmax(self):
        self.rows[1]["slack_ns"] = "-0.001"
        self.write_rows()
        self.assertFalse(self.inspect()["passed"])

    def test_missing_check_rejected(self):
        self.rows.pop()
        self.write_rows()
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_missing_setup_paths_rejected(self):
        self.rows[0]["slack_ns"] = "N/A"
        self.write_rows()
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_low_restricted_fmax_fails(self):
        (self.output / "m6_corner2_fmax.rpt").write_text("; 450.00 MHz ; 399.99 MHz ; m6_clk ;\n")
        self.assertFalse(self.inspect()["passed"])

    def test_unconstrained_paths_fail(self):
        (self.output / "m6_unconstrained.rpt").write_text("; Register to Register ; 1 ; 0 ;\n")
        self.assertFalse(self.inspect()["passed"])

    def test_constraint_warning_fails(self):
        with (self.output / "m6_check_timing.rpt").open("a") as stream:
            stream.write("; generated_clocks ; 1 ;\n")
        self.assertFalse(self.inspect()["passed"])

    def test_pulse_width_violation_fails(self):
        (self.output / "m6_corner1_min_pulse_width.rpt").write_text(
            "Found 20 results (1 violated).\nWorst case slack is -0.001\n")
        self.assertFalse(self.inspect()["passed"])

    def test_extra_exception_rejected(self):
        with (self.project / "m6_400mhz.sdc").open("a") as stream:
            stream.write("set_false_path -from [all_registers]\n")
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_wrong_device_rejected(self):
        with self.assertRaises(RuntimeError):
            inspect_reports(self.project, "OTHER", "Agilex 7")

    def test_nan_slack_rejected(self):
        self.rows[0]["slack_ns"] = "nan"
        self.write_rows()
        with self.assertRaises(RuntimeError):
            self.inspect()

    def test_functional_xml_rejects_skipped_or_missing_tests(self):
        xml = self.project / "results.xml"
        xml.write_text("<testsuites><testsuite><testcase/></testsuite></testsuites>")
        self.assertEqual(verify_xml(xml, 1)["passed"], 1)
        with self.assertRaises(RuntimeError):
            verify_xml(xml, 2)
        xml.write_text("<testsuites><testsuite><testcase><skipped/></testcase></testsuite></testsuites>")
        with self.assertRaises(RuntimeError):
            verify_xml(xml, 1)


if __name__ == "__main__":
    unittest.main()
