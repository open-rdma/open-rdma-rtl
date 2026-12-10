"""Fast unit checks for RX export and fail-closed regression validation."""
import ast
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import export_quartus
import timing_iteration


class RegressionChecks(unittest.TestCase):
    def test_xml_requires_exact_count_and_no_skips(self):
        with tempfile.TemporaryDirectory() as directory:
            xml = Path(directory) / "result.xml"
            xml.write_text('<testsuites><testsuite><testcase name="one"/></testsuite></testsuites>')
            self.assertEqual(timing_iteration.verify_xml(xml, 1)["passed"], 1)
            with self.assertRaises(RuntimeError):
                timing_iteration.verify_xml(xml, 2)
            for child in ("failure", "error", "skipped"):
                xml.write_text(f'<testsuites><testsuite><testcase><{child}/></testcase></testsuite></testsuites>')
                with self.assertRaises(RuntimeError):
                    timing_iteration.verify_xml(xml, 1)

    def test_module_mapping_comes_from_shared_make(self):
        directories = timing_iteration.module_dirs()
        for index in range(1, 9):
            self.assertTrue(directories[index].is_dir())
        self.assertTrue((timing_iteration.ROOT / "shared/make/modules.mk").relative_to(timing_iteration.ROOT))

    def test_source_fingerprint_ignores_generated_builds(self):
        fingerprints = timing_iteration.sources()
        self.assertIn("integrations/rx/src/RxTop.bsv", fingerprints)
        self.assertIn("integrations/rx/tools/timing_iteration.py", fingerprints)
        self.assertIn("shared/make/modules.mk", fingerprints)
        self.assertFalse(any(path.startswith("shared/python/openrdma_flow_tb/retx/")
                             for path in fingerprints))
        self.assertFalse(any("build" in Path(path).parts for path in fingerprints))
        for index in range(4, 9):
            module = str(timing_iteration.module_dirs()[index].relative_to(timing_iteration.ROOT))
            self.assertTrue(any(path.startswith(module + "/src/") for path in fingerprints))
    def test_rx_scope_does_not_import_excluded_retx_helpers(self):
        root = timing_iteration.ROOT
        directories = [timing_iteration.MODULE / "cocotb"]
        directories.extend(timing_iteration.module_dirs()[n] / "cocotb" for n in (4, 7, 8))
        directories.extend(root / "shared/python/openrdma_flow_tb" / name
                           for name in ("rx", "tx", "cocotb_bsv", "sim"))
        files = [path for directory in directories for path in directory.rglob("*.py")]
        files.extend(root / relative for relative in (
            "shared/python/openrdma_flow_tb/__init__.py",
            "shared/python/openrdma_flow_tb/common.py", "shared/tools/preflight.py"))
        forbidden = "openrdma_flow_tb.retx"
        for path in files:
            for node in ast.walk(ast.parse(path.read_text())):
                names = []
                if isinstance(node, ast.Import):
                    names = [item.name for item in node.names]
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    names = [module, *(module + "." + item.name for item in node.names)]
                    self.assertFalse(node.level and (module == "retx" or module.startswith("retx.")), str(path))
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    names = [node.value]
                self.assertFalse(any(name == forbidden or name.startswith(forbidden + ".")
                                     for name in names), str(path))


class ExportChecks(unittest.TestCase):
    def export_fixture(self, directory, extra=(), fifo_logic=False, logic_fifo_profile="none"):
        root = Path(directory)
        source = root / "source"
        source.mkdir()
        (source / "mkRxTop.v").write_text(
            'module mkRxTop(CLK, RST_N, value, EN_start, RDY_start, result);\n'
            'input CLK;\ninput RST_N;\ninput [7 : 0] value;\n'
            'input EN_start;\noutput RDY_start;\noutput [7 : 0] result;\n'
            + ''.join(f'SizedFIFO #(.p1width(8), .p2depth(4)) buffer_lanes_{i}_{q}();\n'
                      for i in range(4) for q in ('inQ', 'releaseQ', 'wireQ'))
            + 'SizedFIFO #(.p1width(8), .p2depth(4)) window_inputQ_0();\nendmodule\n'
        )
        names = ["mkRxDmaLane.v", "BRAM1.v", "BRAM2.v", "RegFile.v", "SizedFIFO.v", *extra]
        # Keep the mocked BSC library inside this test's temporary directory.
        bsc = root / "bin/bsc"
        vendor = bsc.parent.parent / "lib/Verilog.Quartus/BRAM1.v"
        vendor.parent.mkdir(parents=True)
        vendor.write_text('module BRAM1; parameter clock_enable = ("BYPASS"); endmodule\n')
        for name in names:
            (source / name).write_text(f"// Fixture: {name}\n")
        (source / "SizedFIFO.v").write_text("module SizedFIFO();\n   reg [p1width - 1 : 0] arr[0: p2depth2];\nendmodule\n")
        (source / "mkRxDmaLane.v").write_text(
            "module mkRxDmaLane();\nSizedFIFO #(.p1width(83), .p2depth(4)) completionQ();\n"
            "SizedFIFO #(.p1width(289), .p2depth(4)) admittedQ();\nendmodule\n")
        paths = sorted(source.glob("*.v"))
        helpers = {"collect_sources": lambda *args: paths, "executable_path": lambda _: bsc}
        with patch.object(export_quartus.runpy, "run_path", return_value=helpers):
            manifest = export_quartus.export("bsc", root, source, root / "bundle", fifo_logic, logic_fifo_profile)
        return root, source, manifest

    def test_export_registers_all_dynamic_ports_and_keeps_regfile(self):
        with tempfile.TemporaryDirectory() as directory:
            root, source, manifest = self.export_fixture(directory)
            wrapper = (root / "bundle/rtl/rx_core_benchmark.v").read_text()
            for port in ("RST_N", "value", "EN_start"):
                self.assertIn(f"boundary_{port} <= {port};", wrapper)
                self.assertIn(f".{port}(boundary_{port})", wrapper)
            for port in ("RDY_start", "result"):
                self.assertIn(f"boundary_{port} <= dut_{port};", wrapper)
            self.assertIn(".CLK(CLK)", wrapper)
            self.assertNotIn("boundary_CLK", wrapper)
            self.assertIn("RegFile.v", manifest["rtl"])
            self.assertEqual((root / "bundle/rtl/mkRxTop.v").read_bytes(), (source / "mkRxTop.v").read_bytes())
            self.assertEqual(json.loads((root / "bundle/manifest.json").read_text())["input_bits"], 11)

    def test_fifo_logic_only_changes_private_mapping_attribute(self):
        with tempfile.TemporaryDirectory() as directory:
            root, source, manifest = self.export_fixture(directory, fifo_logic=True)
            original = (source / "SizedFIFO.v").read_text()
            exported = (root / "bundle/rtl/SizedFIFO.v").read_text()
            self.assertTrue(manifest["fifo_logic"])
            self.assertEqual(exported.replace('(* ramstyle = "logic" *) ', ""), original)
            self.assertEqual((root / "bundle/rtl/mkRxTop.v").read_bytes(), (source / "mkRxTop.v").read_bytes())
            self.assertNotIn("ramstyle", (source / "SizedFIFO.v").read_text())

    def test_selective_mapping_only_specializes_eight_m4_fifos(self):
        with tempfile.TemporaryDirectory() as directory:
            root, source, manifest = self.export_fixture(directory, logic_fifo_profile="m4-control")
            original = (source / "mkRxTop.v").read_text()
            mapped = (root / "bundle/rtl/mkRxTop.v").read_text()
            self.assertEqual(mapped.replace("SizedFIFOLogic", "SizedFIFO"), original)
            self.assertEqual(mapped.count("SizedFIFOLogic #"), 8)
            self.assertIn("SizedFIFO #(.p1width(8), .p2depth(4)) window_inputQ_0", mapped)
            self.assertEqual(len(manifest["logic_fifo_instances"]), 8)
            self.assertIn("SizedFIFOLogic.v", manifest["rtl"])
            generic = (source / "SizedFIFO.v").read_text()
            self.assertEqual((root / "bundle/rtl/SizedFIFO.v").read_text(), generic)
            variant = (root / "bundle/rtl/SizedFIFOLogic.v").read_text()
            restored = variant.replace("module SizedFIFOLogic(", "module SizedFIFO(")
            self.assertEqual(restored.replace('(* ramstyle = "logic" *) ', ""), generic)

    def test_ingress_profile_preserves_parameters_for_twelve_fifos(self):
        with tempfile.TemporaryDirectory() as directory:
            root, source, manifest = self.export_fixture(directory, logic_fifo_profile="m4-ingress")
            mapped = (root / "bundle/rtl/mkRxTop.v").read_text()
            self.assertEqual(mapped.replace("SizedFIFOLogic", "SizedFIFO"), (source / "mkRxTop.v").read_text())
            self.assertEqual(mapped.count("SizedFIFOLogic #"), 12)
            self.assertEqual(len(manifest["logic_fifo_instances"]), 12)
            self.assertTrue(all(any(name.endswith(role) for role in ("inQ", "releaseQ", "wireQ"))
                                for name in manifest["logic_fifo_instances"]))

    def test_rx_control_profile_only_adds_the_completion_fifo_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            root, source, manifest = self.export_fixture(directory, logic_fifo_profile="rx-control")
            self.assertEqual(len(manifest["logic_fifo_instances"]), 16)
            lane = (root / "bundle/rtl/mkRxDmaLane.v").read_text()
            self.assertEqual(lane.count("SizedFIFOLogic #"), 1)
            self.assertEqual(lane.replace("SizedFIFOLogic", "SizedFIFO"), (source / "mkRxDmaLane.v").read_text())
            self.assertIn("SizedFIFO #(.p1width(289), .p2depth(4)) admittedQ", lane)
            self.assertEqual(set(manifest["bsc_source_sha256"]), {"mkRxTop.v", "mkRxDmaLane.v"})

    def test_selective_mapping_rejects_missing_instances(self):
        with self.assertRaisesRegex(RuntimeError, "exactly 8"):
            export_quartus.map_m4_control_fifos("module mkRxTop(); endmodule", "")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "either global"):
                self.export_fixture(directory, fifo_logic=True, logic_fifo_profile="m4-control")

    def test_export_rejects_testbench_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "Unexpected synthesis dependency"):
                self.export_fixture(directory, ("mkTestInjected.v",))

    def test_export_never_overwrites_existing_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(RuntimeError, "Refusing to replace"):
                export_quartus.export("bsc", root, root, root)


class TimingReportChecks(unittest.TestCase):
    def make_reports(self, directory, target_mhz=400):
        project = Path(directory)
        reports = project / "timing_reports"
        reports.mkdir()
        (project / "rx_core_400mhz.sdc").write_text((timing_iteration.MODULE / "quartus/rx_core_400mhz.sdc").read_text())
        rows = ["corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto"]
        for group in ("all_internal", "core_internal"):
            for kind in ("setup", "hold", "recovery", "removal"):
                rows.append(f"1\tSlow fixture\t{group}\t{kind}\t0.010\ta\tb")
        (reports / "summary.tsv").write_text("\n".join(rows) + "\n")
        (reports / "corner_1_min_pulse_width.rpt").write_text("Found 20 results (0 violated). Worst case slack is 0.900")
        (reports / "corner_1_fmax.rpt").write_text("; 401.61 MHz ; 401.61 MHz ; rx_clk ;\n")
        (reports / "check_timing.rpt").write_text("".join(f"; {name} ; 0 ;\n" for name in ("no_clock", "no_input_delay", "no_output_delay", "unsupported_latches")))
        (reports / "unconstrained_paths.rpt").write_text("; RX clock domain ; 0 ; 0 ;\n")
        (reports / "registers.tsv").write_text("group\tregisters\nall_internal\t2000\ncore_internal\t1500\nm4\t300\nm5\t300\nm6\t300\nm7\t300\nm8\t300\n")
        output = project / "output_files"
        output.mkdir()
        (output / "rx_core_400mhz.tq.drc.signoff.rpt").write_text(
            '; CDC-50006 - Unsynchronized bus ; High ; 0 ; 0 ; synchronizer ;\n'
            '; CDC-50007 - Insufficient constraints ; High ; 0 ; 0 ; synchronizer ;\n'
            '; FLP-10501 - Missing pin location ; Medium ; 1 ; 0 ; system ;\n')
        (output / "rx_core_400mhz.sta.rpt").write_text(
            '; Design Closure Summary ;\n'
            '; Design Closure Summary ; Pass ;\n'
            '; Timing Closure ; Pass ;\n'
            '; Design Assistant Summary ; Medium Severity Violations ;\n')
        (output / "rx_core_400mhz.drc.partitioned.rpt").write_text(
            '; RES-10204 - Missing reset release IP ; High ; 1 ; 0 ; system ;\n')
        (output / "rx_core_400mhz.drc.synthesized.rpt").write_text(
            '; RES-30134 - Reset not reachable ; Medium ; 5,000+ ; 0 ; reset ;\n')
        (output / "rx_core_400mhz.fit.summary").write_text("Fitter Status : Successful\n")
        ram = ["; Fitter RAM Summary ;", "; Name ; Type ; Port A Depth ; Port A Width ; M20K blocks ;", "; --- ; --- ; --- ; --- ; --- ;"]
        for lane in range(4):
            for bank in ("even", "odd"):
                ram.append(f"; dut|buffer_lanes_{lane}_{bank}Payload_memory ; M20K ; 1040 ; 256 ; 26 ;")
        ram.append("; dut|window_pendingPackets|RAM ; M20K ; 64 ; 217 ; 6 ;")
        (output / "rx_core_400mhz.fit.rpt").write_text("\n".join(ram) + "\n")
        if target_mhz != 400:
            revision = timing_iteration.revision_name(target_mhz)
            (project / "rx_core_400mhz.sdc").unlink()
            (project / f"{revision}.sdc").write_text(timing_iteration.timing_sdc(target_mhz))
            for path in list(output.glob("rx_core_400mhz.*")):
                path.rename(output / path.name.replace("rx_core_400mhz", revision))
        return project, reports

    def test_accepts_complete_positive_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            project, _ = self.make_reports(directory)
            self.assertTrue(timing_iteration.inspect_reports(project)["passed"])

    def test_target_and_margin_are_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            project, reports = self.make_reports(directory, target_mhz=450)
            (reports / "corner_1_fmax.rpt").write_text("; 452.00 MHz ; 452.00 MHz ; rx_clk ;\n")
            result = timing_iteration.inspect_reports(project, 450, 0.3)
            self.assertTrue(result["passed"])
            self.assertFalse(result["setup_margin_goal_met"])
            self.assertAlmostEqual(result["setup_margin_shortfall_ns"], 0.29)
            path = reports / "summary.tsv"
            path.write_text(path.read_text().replace("0.010", "0.310"))
            self.assertTrue(timing_iteration.inspect_reports(project, 450, 0.3)["setup_margin_goal_met"])

    def test_400mhz_fmax_cannot_pass_450mhz(self):
        with tempfile.TemporaryDirectory() as directory:
            project, _ = self.make_reports(directory, target_mhz=450)
            result = timing_iteration.inspect_reports(project, 450)
            self.assertFalse(result["passed"])
            self.assertTrue(any("below 450 MHz" in p for p in result["problems"]))

    def test_target_naming_and_constraints(self):
        self.assertEqual(timing_iteration.revision_name(400), "rx_core_400mhz")
        self.assertEqual(timing_iteration.revision_name(450), "rx_core_450mhz")
        self.assertEqual(timing_iteration.revision_name(450.5), "rx_core_450p5mhz")
        old = timing_iteration.timing_sdc(400)
        new = timing_iteration.timing_sdc(450)
        self.assertEqual(old.replace("-period 2.500", "-period 2.222"), new)
        for invalid in (float("nan"), float("inf"), -1, 0, 1001):
            with self.assertRaises(ValueError):
                timing_iteration.revision_name(invalid)

    def test_clock_period_respects_quartus_picosecond_resolution(self):
        self.assertEqual(timing_iteration.clock_period_ns(450), 2.222)
        self.assertEqual(timing_iteration.fitter_period_ns(450, 0.3), 1.922)
        for target in (400, 450, 450.5, 1000):
            period = timing_iteration.clock_period_ns(target)
            self.assertLessEqual(period, 1000 / target)
            self.assertAlmostEqual(period * 1000, round(period * 1000))

    def test_negative_slack_and_low_fmax_are_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            project, reports = self.make_reports(directory)
            summary = reports / "summary.tsv"
            summary.write_text(summary.read_text().replace("0.010", "-0.010", 1))
            (reports / "corner_1_fmax.rpt").write_text("; 398.40 MHz ; 398.40 MHz ; rx_clk ;\n")
            result = timing_iteration.inspect_reports(project)
            self.assertFalse(result["passed"])
            self.assertTrue(any("Negative" in p for p in result["problems"]))
            self.assertTrue(any("Fmax" in p for p in result["problems"]))

    def test_high_cdc_cannot_pass_even_when_timing_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            project, _ = self.make_reports(directory)
            path = project / "output_files/rx_core_400mhz.tq.drc.signoff.rpt"
            path.write_text(path.read_text().replace("High ; 0 ; 0", "High ; 15 ; 0", 1))
            result = timing_iteration.inspect_reports(project)
            self.assertTrue(result["timing_passed"])
            self.assertFalse(result["passed"])
            self.assertFalse(result["design_assistant_passed"])
            self.assertTrue(any("CDC-50006" in p for p in result["problems"]))

    def test_gui_failure_and_waived_high_findings_cannot_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            project, _ = self.make_reports(directory)
            sta = project / "output_files/rx_core_400mhz.sta.rpt"
            sta.write_text(sta.read_text().replace("Design Closure Summary ; Pass", "Design Closure Summary ; Fail"))
            result = timing_iteration.inspect_reports(project)
            self.assertFalse(result["passed"])
            self.assertFalse(result["design_closure_passed"])
            sta.write_text(sta.read_text().replace("Design Closure Summary ; Fail", "Design Closure Summary ; Pass"))
            drc = project / "output_files/rx_core_400mhz.tq.drc.signoff.rpt"
            drc.write_text(drc.read_text().replace("High ; 0 ; 0", "High ; 0 ; 1", 1))
            self.assertFalse(timing_iteration.inspect_reports(project)["passed"])

    def test_missing_drc_report_is_a_flow_error(self):
        with tempfile.TemporaryDirectory() as directory:
            project, _ = self.make_reports(directory)
            (project / "output_files/rx_core_400mhz.tq.drc.signoff.rpt").unlink()
            with self.assertRaises(FileNotFoundError):
                timing_iteration.inspect_reports(project)

    def test_earlier_reset_findings_remain_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            project, _ = self.make_reports(directory)
            result = timing_iteration.inspect_reports(project)
            self.assertTrue(result["passed"])
            findings = result["design_assistant"]["earlier_stage_findings"]
            self.assertEqual(findings["elaborated"][0]["rule"], "RES-10204")
            self.assertEqual(findings["synthesized"][0]["violations"], "5,000+")

    def test_missing_core_and_altered_constraints_are_flow_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            project, reports = self.make_reports(directory)
            inventory = reports / "registers.tsv"
            original = inventory.read_text()
            inventory.write_text(original.replace("m6\t300", "m6\t0"))
            with self.assertRaisesRegex(RuntimeError, "no retained registers"):
                timing_iteration.inspect_reports(project)
            inventory.write_text(original)
            with (project / "rx_core_400mhz.sdc").open("a") as stream:
                stream.write("set_false_path -from [all_registers]\n")
            with self.assertRaisesRegex(RuntimeError, "differs"):
                timing_iteration.inspect_reports(project)


if __name__ == "__main__":
    unittest.main()
