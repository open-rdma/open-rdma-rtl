"""Synthetic gate controls, not timing or functional evidence."""
import tempfile
import unittest
from pathlib import Path

import iteration


class FullChainGates(unittest.TestCase):
    def test_schedule_allows_only_known_arbitration(self):
        rules = {f'p{i}_forwardInput': '(none)' for i in range(50)}
        rules.update(pgtCfgReqPipeIn_forwardInput='boundary_qpCfgReqPipeIn_forwardInput,\n'
                                                '  boundary_slotCfgReqPipeIn_forwardInput',
                     rxDmaCompletion0_forwardInput='boundary_rxDmaPayload0_forwardOutput')
        schedule = ''.join(f'Rule: boundary_{name}\nPredicate: ready\nBlocking rules: {blockers}\n'
                           for name, blockers in rules.items())
        iteration.check_schedule(schedule)
        for bad in (schedule.replace('Payload0', 'Payload1'),
                    schedule.replace('boundary_slotCfgReqPipeIn_forwardInput', 'EN_bad'),
                    schedule.replace('(none)', 'p0_enq', 1),
                    schedule.replace('p1_forwardInput', 'p0_forwardInput')):
            with self.assertRaises(RuntimeError):
                iteration.check_schedule(bad)

    def test_report_requires_fullchain_clock_and_every_retained_module(self):
        inspect = iteration.TIMING['inspect_reports']
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            with self.assertRaises(ValueError):
                inspect(project, 199, fullchain=True)
            sdc = project / (iteration.REV + '.sdc')
            sdc.write_text(iteration.TIMING['timing_sdc'](200))
            self.assertIn('-period 5.000', sdc.read_text())
            reports = project / 'timing_reports'
            reports.mkdir()
            rows = ['corner\tcondition\tgroup\tcheck\tslack_ns\tfrom\tto']
            for corner in range(1, 6):
                for group in ('all_internal', 'core_internal'):
                    for check in ('setup', 'hold', 'recovery', 'removal'):
                        rows.append(f'{corner}\tfixture{corner}\t{group}\t{check}\t0.010\ta\tb')
                (reports / f'corner_{corner}_fmax.rpt').write_text('; 201.00 MHz ; 201.00 MHz ; tx_clk ;\n')
                (reports / f'corner_{corner}_min_pulse_width.rpt').write_text(
                    'Found 20 results (0 violated). Worst case slack is 0.900')
            (reports / 'summary.tsv').write_text('\n'.join(rows) + '\n')
            (reports / 'check_timing.rpt').write_text(''.join(f'; {key} ; 0 ;\n' for key in
                ('no_clock', 'no_input_delay', 'no_output_delay', 'unsupported_latches')))
            (reports / 'unconstrained_paths.rpt').write_text('; tx_clk ; 0 ; 0 ;\n')
            names = [f'm{i}' for i in range(12)] + ['compactor', 'boundary', 'replay']
            for missing in names:
                (reports / 'registers.tsv').write_text('group\tregisters\nall_internal\t2001\ncore_internal\t2000\n'
                    + ''.join(f'{name}\t42\n' for name in names if name != missing))
                with self.subTest(missing=missing), self.assertRaisesRegex(RuntimeError, 'inventory'):
                    inspect(project, 200, fullchain=True)


if __name__ == '__main__':
    unittest.main()
