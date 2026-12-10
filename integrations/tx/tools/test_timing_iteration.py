"""Fast TX export, provenance, and fail-closed STA checks."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import export_quartus
import timing_iteration


class RegressionChecks(unittest.TestCase):
    def test_xml_requires_exact_passing_count(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text('<testsuites><testsuite><testcase name="one"/></testsuite></testsuites>')
            self.assertEqual(timing_iteration.verify_xml(path, 1), {"tests": 1, "passed": 1})
            with self.assertRaises(RuntimeError):
                timing_iteration.verify_xml(path, 2)
            for tag in ("skipped", "failure", "error"):
                path.write_text(f'<testsuites><testsuite><testcase><{tag}/></testcase></testsuite></testsuites>')
                with self.assertRaises(RuntimeError):
                    timing_iteration.verify_xml(path, 1)

    def test_fingerprint_covers_complete_tx(self):
        hashes = timing_iteration.sources()
        self.assertIn("integrations/tx/src/TxTop.bsv", hashes)
        for number in range(4):
            module = timing_iteration.module_dirs()[number].relative_to(timing_iteration.ROOT)
            self.assertTrue(any(name.startswith(str(module) + "/src/") for name in hashes))
        self.assertFalse(any("build" in Path(name).parts for name in hashes))

    def test_every_pipe_has_a_real_registered_fifo(self):
        import re
        text = (timing_iteration.MODULE / "src/TxTop.bsv").read_text()
        ports = re.findall(r"interface Pipe(In|Out)#\([^;]+\) (\w+);", text)
        self.assertGreater(len(ports), 25)
        for direction, name in ports:
            self.assertIn(f"boundary_{name} <- mkSizedFIFOF(2)", text)
            self.assertIn(f"interface {name} = toPipe{direction}(boundary_{name});", text)

    def test_target_rounds_down_without_clock_relaxation(self):
        self.assertEqual(timing_iteration.revision_name(450), "tx_core_450mhz")
        self.assertEqual(timing_iteration.clock_period_ns(450), 2.222)
        self.assertEqual(timing_iteration.timing_sdc(400).replace("2.500", "2.222"), timing_iteration.timing_sdc(450))
        for target in (float("nan"), float("inf"), 0, 1001):
            with self.assertRaises(ValueError):
                timing_iteration.revision_name(target)


class ExportChecks(unittest.TestCase):
    def export_fixture(self, directory, extra=()):
        base = Path(directory)
        source = base / "source"
        source.mkdir()
        names = ["mkTxTop.v", "mkTxMvp.v", "mkDmaEngine.v", "mkPacketAssemblyEngine.v", "mkDmaPhaseAIntegration.v", "RegFile.v", "BRAM2.v", *extra]
        for name in names:
            (source / name).write_text(f"// fixture {name}\n")
        (source / "mkTxTop.v").write_text('module mkTxTop(CLK,RST_N,value,EN_start,RDY_start);\ninput CLK;\ninput RST_N;\ninput [7:0] value;\ninput EN_start;\noutput RDY_start;\nendmodule\n')
        helpers = {"collect_sources": lambda *args: sorted(source.glob("*.v")), "executable_path": lambda _: base / "bin/bsc"}
        with patch.object(export_quartus.runpy, "run_path", return_value=helpers):
            manifest = export_quartus.export("bsc", base, source, base / "bundle")
        return base, source, manifest

    def test_export_preserves_protocol_and_all_rtl(self):
        with tempfile.TemporaryDirectory() as directory:
            base, source, manifest = self.export_fixture(directory)
            wrapper = (base / "bundle/rtl/tx_core_benchmark.v").read_text()
            self.assertIn("boundary_RST_N <= RST_N;", wrapper)
            for name in ("value", "EN_start", "RDY_start"):
                self.assertIn(f".{name}({name})", wrapper)
                self.assertNotIn(f"boundary_{name}", wrapper)
            self.assertFalse(manifest["internal_paths_excluded"])
            self.assertIn("RegFile.v", manifest["rtl"])
            self.assertEqual(manifest["export_profile"], "tx-generic-bram2-v1")
            self.assertEqual((source / "BRAM2.v").read_bytes(), (base / "bundle/rtl/BRAM2.v").read_bytes())
            self.assertEqual((source / "mkTxTop.v").read_bytes(), (base / "bundle/rtl/mkTxTop.v").read_bytes())

    def test_testbench_dependencies_and_overwrite_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "Unexpected synthesis dependency"):
                self.export_fixture(directory, ("mkTestBad.v",))
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "Refusing to replace"):
                export_quartus.export("bsc", Path(directory), Path(directory), Path(directory))


class TimingChecks(unittest.TestCase):
    def fixture(self, directory):
        root = Path(directory)
        reports = root / "timing_reports"
        reports.mkdir()
        (root / "tx_core_450mhz.sdc").write_text(timing_iteration.timing_sdc(450))
        rows = ["corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto"]
        for corner in (1, 2):
            for group in ("all_internal", "core_internal"):
                for kind in ("setup", "hold", "recovery", "removal"):
                    rows.append(f"{corner}\tfixture\t{group}\t{kind}\t0.010\ta\tb")
            (reports / f"corner_{corner}_fmax.rpt").write_text("; 452.00 MHz ; 452.00 MHz ; tx_clk ;\n")
            (reports / f"corner_{corner}_min_pulse_width.rpt").write_text("Found 20 results (0 violated). Worst case slack is 0.900")
        (reports / "summary.tsv").write_text("\n".join(rows) + "\n")
        (reports / "registers.tsv").write_text("group\tregisters\nall_internal\t2001\ncore_internal\t2000\nm0\t300\nm1\t300\nm2\t300\nm3\t300\nboundary\t500\n")
        (reports / "check_timing.rpt").write_text("".join(f"; {name} ; 0 ;\n" for name in ("no_clock", "no_input_delay", "no_output_delay", "unsupported_latches")))
        (reports / "unconstrained_paths.rpt").write_text("; TX domain ; 0 ; 0 ;\n")
        output = root / "output_files"
        output.mkdir()
        (output / "tx_core_450mhz.fit.summary").write_text("Fitter Status : Successful\n")
        (output / "tx_core_450mhz.tq.drc.signoff.rpt").write_text("; CDC-50006 - Bus ; High ; 0 ; 0 ; sync ;\n; CDC-50007 - Constraints ; High ; 0 ; 0 ; sync ;\n; FLP-10501 - Pins ; Medium ; 1 ; 0 ; pin ;\n")
        (output / "tx_core_450mhz.sta.rpt").write_text("; Design Closure Summary ; Pass ;\n; Timing Closure ; Pass ;\n; Design Assistant Summary ; Medium Severity Violations ;\n")
        for stage in ("partitioned", "synthesized"):
            (output / f"tx_core_450mhz.drc.{stage}.rpt").write_text("; RES-10204 - Reset release ; High ; 1 ; 0 ; system ;\n")
        return root, reports

    def test_frequency_and_soft_margin_are_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = self.fixture(directory)
            result = timing_iteration.inspect_reports(root, 450, 0.3)
            self.assertTrue(result["passed"])
            self.assertFalse(result["setup_margin_goal_met"])
            self.assertAlmostEqual(result["setup_margin_shortfall_ns"], 0.29)

    def test_negative_hold_low_fmax_unconstrained_and_high_drc_fail(self):
        for failure in ("hold", "fmax", "ucp", "drc", "closure"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root, reports = self.fixture(directory)
                if failure == "hold":
                    p = reports / "summary.tsv"
                    p.write_text(p.read_text().replace("hold\t0.010", "hold\t-0.010"))
                elif failure == "fmax":
                    p = reports / "corner_2_fmax.rpt"
                    p.write_text(p.read_text().replace("452.00", "449.00"))
                elif failure == "ucp":
                    (reports / "unconstrained_paths.rpt").write_text("; TX domain ; 1 ; 0 ;\n")
                elif failure == "drc":
                    p = root / "output_files/tx_core_450mhz.tq.drc.signoff.rpt"
                    p.write_text(p.read_text().replace("High ; 0 ; 0", "High ; 1 ; 0", 1))
                else:
                    p = root / "output_files/tx_core_450mhz.sta.rpt"
                    p.write_text(p.read_text().replace("Pass", "Fail", 1))
                self.assertFalse(timing_iteration.inspect_reports(root, 450)["passed"])

    def test_internal_exceptions_missing_modules_and_nonfinite_rejected(self):
        for failure in ("exception", "module", "nan", "missing"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root, reports = self.fixture(directory)
                if failure == "exception":
                    with (root / "tx_core_450mhz.sdc").open("a") as stream:
                        stream.write("set_false_path -from [all_registers]\n")
                elif failure == "module":
                    p = reports / "registers.tsv"
                    p.write_text(p.read_text().replace("m2\t300", "m2\t0"))
                elif failure == "nan":
                    p = reports / "summary.tsv"
                    p.write_text(p.read_text().replace("0.010", "nan", 1))
                else:
                    p = reports / "summary.tsv"
                    p.write_text(p.read_text().replace("1\tfixture\tcore_internal\tsetup\t0.010\ta\tb\n", ""))
                with self.assertRaises(RuntimeError):
                    timing_iteration.inspect_reports(root, 450)


if __name__ == "__main__":
    unittest.main()
