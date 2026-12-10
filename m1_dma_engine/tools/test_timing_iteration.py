"""Fail-closed tests for the M1 timing acceptance gate."""
from pathlib import Path
import tempfile
import unittest

from timing_iteration import inspect_reports, verify_xml


class TimingGateTests(unittest.TestCase):
    def fixture(self, root: Path) -> None:
        sdc = Path(__file__).resolve().parents[1] / 'quartus/m1_core_450mhz.sdc'
        (root / 'm1_core_450mhz.sdc').write_text(sdc.read_text())
        out = root / 'output_files'
        out.mkdir()
        (out / 'm1_core_450mhz.fit.summary').write_text('Fitter Status : Successful\n')
        reports = root / 'timing_reports'
        reports.mkdir()
        rows = ['corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto']
        for corner in range(1, 5):
            for group in ('all_internal', 'core_internal'):
                for kind in ('setup', 'hold', 'recovery', 'removal'):
                    rows.append(f'{corner}\tcorner {corner}\t{group}\t{kind}\t0.010\ta\tb')
            (reports / f'corner_{corner}_min_pulse_width.rpt').write_text(
                'Found 20 results (0 violated). Worst case slack is 0.320\n')
            (reports / f'corner_{corner}_fmax.rpt').write_text(
                '; 452.00 MHz ; 452.00 MHz ; m1_clk ;\n')
        (reports / 'summary.tsv').write_text('\n'.join(rows) + '\n')
        (reports / 'check_timing.rpt').write_text('\n'.join(
            f'; {name} ; 0 ;' for name in
            ('no_clock', 'no_input_delay', 'no_output_delay', 'unsupported_latches')))
        (reports / 'unconstrained_paths.rpt').write_text('; Clocked registers ; 0 ; 0 ;\n')

    def inspect(self, mutate=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            if mutate:
                mutate(root)
            return inspect_reports(root)

    def test_complete_passing_report(self):
        result = self.inspect()
        self.assertTrue(result['passed'])
        self.assertFalse(result['preferred_setup_margin_met'])

    def test_negative_path_fails(self):
        def mutate(root):
            p = root / 'timing_reports/summary.tsv'
            p.write_text(p.read_text().replace('hold\t0.010', 'hold\t-0.010', 1))
        self.assertFalse(self.inspect(mutate)['passed'])

    def test_fmax_below_target_fails(self):
        def mutate(root):
            (root / 'timing_reports/corner_4_fmax.rpt').write_text(
                '; 449.99 MHz ; 449.99 MHz ; m1_clk ;\n')
        self.assertFalse(self.inspect(mutate)['passed'])

    def test_unconstrained_path_fails(self):
        def mutate(root):
            (root / 'timing_reports/unconstrained_paths.rpt').write_text('; Clocked registers ; 1 ; 0 ;\n')
        self.assertFalse(self.inspect(mutate)['passed'])

    def test_pulse_violation_fails(self):
        def mutate(root):
            (root / 'timing_reports/corner_2_min_pulse_width.rpt').write_text(
                'Found 20 results (1 violated). Worst case slack is -0.001\n')
        self.assertFalse(self.inspect(mutate)['passed'])

    def test_missing_corner_check_rejected(self):
        def mutate(root):
            p = root / 'timing_reports/summary.tsv'
            p.write_text('\n'.join(line for line in p.read_text().splitlines()
                                    if not line.startswith('4\tcorner 4\tcore_internal\thold')))
        with self.assertRaises(RuntimeError):
            self.inspect(mutate)

    def test_internal_exception_rejected(self):
        def mutate(root):
            p = root / 'm1_core_450mhz.sdc'
            p.write_text(p.read_text() + '\nset_multicycle_path 2 -from [all_registers]\n')
        with self.assertRaises(RuntimeError):
            self.inspect(mutate)

    def test_xml_failure_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / 'results.xml'
            p.write_text('<testsuites><testsuite><testcase><failure/></testcase></testsuite></testsuites>')
            with self.assertRaises(RuntimeError):
                verify_xml(p, 1)


if __name__ == '__main__':
    unittest.main()
