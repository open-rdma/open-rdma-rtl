#!/usr/bin/env python3
"""One auditable M1 450 MHz iteration; RTL fixes are driven by path analysis.

Exit 0: passed; 2: valid timing failure; 1: build/test/evidence failure.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET

MODULE = Path(__file__).resolve().parents[1]
ROOT = MODULE.parent
PROJECT = 'm1_core_450mhz'


def sources() -> dict[str, str]:
    paths = [MODULE / 'Makefile']
    for directory in (MODULE / 'src', MODULE / 'tb', MODULE / 'cocotb',
                      MODULE / 'tools', MODULE / 'quartus', ROOT / 'shared'):
        paths.extend(p for p in directory.rglob('*') if p.is_file()
                     and p.suffix in {'.bsv', '.py', '.tcl', '.sdc', '.mk'}
                     and '__pycache__' not in p.parts)
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(set(paths))}


def verify_xml(path: Path, expected: int) -> dict:
    root = ET.parse(path).getroot()
    cases = root.findall('.//testcase')
    if (len(cases) != expected or root.findall('.//failure')
            or root.findall('.//error') or root.findall('.//skipped')):
        raise RuntimeError(f'Functional regression failed: {path}')
    return {'tests': len(cases), 'passed': len(cases)}


def inspect_reports(project: Path) -> dict:
    sdc = (project / f'{PROJECT}.sdc').read_text()
    exceptions = [line.strip() for line in sdc.splitlines()
                  if line.strip().startswith('set_false_path')]
    if sorted(exceptions) != sorted(('set_false_path -from $virtual_inputs',
                                     'set_false_path -to [all_outputs]')):
        raise RuntimeError('Unexpected timing exceptions')
    for command in ('set_multicycle_path', 'set_max_delay', 'set_min_delay',
                    'set_clock_groups', 'set_disable_timing'):
        if re.search(rf'(?m)^\s*{command}\b', sdc):
            raise RuntimeError(f'Disallowed internal timing override: {command}')
    period = re.search(r'create_clock -name m1_clk -period ([\d.]+)', sdc)
    if not period or abs(float(period[1]) - 2.222222) > 0.000001:
        raise RuntimeError('Clock is not 450 MHz')
    reports = project / 'timing_reports'
    with (reports / 'summary.tsv').open() as stream:
        rows = list(csv.DictReader(stream, delimiter='\t'))
    corners = sorted({int(row['corner']) for row in rows})
    if not corners:
        raise RuntimeError('No timing corners')
    problems = []
    for corner in corners:
        for group in ('all_internal', 'core_internal'):
            for kind in ('setup', 'hold', 'recovery', 'removal'):
                found = [r for r in rows if int(r['corner']) == corner
                         and r['group'] == group and r['check'] == kind]
                if len(found) != 1 or (kind in {'setup', 'hold'} and found[0]['slack_ns'] == 'N/A'):
                    raise RuntimeError(f'Missing timing result: {corner}/{group}/{kind}')
                if found[0]['slack_ns'] != 'N/A' and float(found[0]['slack_ns']) < 0:
                    problems.append(f"Negative {corner}/{group}/{kind}: {found[0]['slack_ns']} ns")
    pulse = {}
    fmax = {}
    for corner in corners:
        text = (reports / f'corner_{corner}_min_pulse_width.rpt').read_text()
        match = re.search(r'Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)', text)
        if not match or int(match[1]) == 0:
            raise RuntimeError('Missing min-pulse-width result')
        pulse[corner] = float(match[3])
        if int(match[2]) or pulse[corner] < 0:
            problems.append(f'Pulse width failure in corner {corner}')
        text = (reports / f'corner_{corner}_fmax.rpt').read_text()
        match = re.search(r'^;\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*m1_clk\s*;', text, re.M)
        if not match:
            raise RuntimeError(f'Missing Fmax in corner {corner}')
        fmax[corner] = {'fmax_mhz': float(match[1]), 'restricted_fmax_mhz': float(match[2])}
        if min(float(match[1]), float(match[2])) < 450:
            problems.append(f'Fmax below 450 MHz in corner {corner}')
    text = (reports / 'check_timing.rpt').read_text()
    checks = {name: int(count) for name, count in re.findall(r'^;\s*(\w+)\s*;\s*(\d+)\s*;', text, re.M)}
    if not {'no_clock', 'no_input_delay', 'no_output_delay', 'unsupported_latches'} <= checks.keys():
        raise RuntimeError('Incomplete constraint checks')
    problems.extend(f'Constraint issue {name}: {count}' for name, count in checks.items() if count)
    text = (reports / 'unconstrained_paths.rpt').read_text()
    ucp = re.findall(r'^;\s*(.*?)\s*;\s*(\d+)\s*;\s*(\d+)\s*;', text, re.M)
    if not ucp:
        raise RuntimeError('Missing unconstrained path summary')
    problems.extend(f'Unconstrained {name}: setup={setup}, hold={hold}'
                    for name, setup, hold in ucp if int(setup) or int(hold))
    fit_summary = (project / f'output_files/{PROJECT}.fit.summary').read_text()
    if 'Fitter Status : Successful' not in fit_summary:
        raise RuntimeError('Fitter did not complete')
    setup = min(float(r['slack_ns']) for r in rows if r['check'] == 'setup')
    hold = min(float(r['slack_ns']) for r in rows if r['check'] == 'hold')
    return {'passed': not problems, 'problems': problems, 'paths': rows,
            'worst_setup_slack_ns': setup, 'worst_hold_slack_ns': hold,
            'preferred_setup_margin_met': setup >= 0.3,
            'fmax': fmax, 'min_pulse_width_slack_ns': pulse,
            'constraint_checks': checks, 'fitter_summary': fit_summary}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--family', default='Agilex 7')
    parser.add_argument('--device', default='AGIB027R29A1E2VC')
    parser.add_argument('--bsc', default='bsc')
    parser.add_argument('--quartus-sh', default='quartus_sh')
    parser.add_argument('--quartus-sta', default='quartus_sta')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--run-root', type=Path, default=ROOT.parent / 'timing-agent/m1-runs')
    parser.add_argument('--long', action='store_true', help='Include 512-message long regressions')
    args = parser.parse_args()
    run_root = args.run_root.resolve()
    run_root.mkdir(parents=True, exist_ok=True)
    (MODULE / 'build').mkdir(exist_ok=True)
    lock = (MODULE / 'build/.timing-iteration.lock').open('w')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    run = run_root / (datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])
    run.mkdir()
    print(f'ITERATION_DIR={run}', flush=True)
    initial = sources()
    for relative in initial:
        destination = run / 'source' / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    (run / 'source_hashes.json').write_text(json.dumps(initial, indent=2) + '\n')
    diff = subprocess.run(['git', 'diff', '--binary', '--', 'm1_dma_engine', 'shared'],
                          cwd=ROOT, text=True, capture_output=True, check=True)
    (run / 'changes.patch').write_text(diff.stdout)
    env = dict(os.environ, PYTHON=sys.executable, BSC=args.bsc)
    env['PATH'] = str(Path(sys.executable).parent) + os.pathsep + env.get('PATH', '')
    verdict = {'scope': 'registered-input core benchmark, NOT board I/O sign-off',
               'target_mhz': 450, 'period_ns': 2.222222, 'family': args.family,
               'device': args.device, 'seed': args.seed, 'virtual_port_paths_excluded': True,
               'internal_paths_excluded': False, 'board_io_passed': None,
               'iteration': str(run), 'tests': {}}

    def execute(name: str, command: list[str], allowed: tuple[int, ...] = (0,)) -> None:
        print(f'STEP={name}', flush=True)
        with (run / f'{name}.log').open('w') as log:
            completed = subprocess.run(command, cwd=MODULE, env=env, stdout=log,
                                       stderr=subprocess.STDOUT, check=False)
        if completed.returncode not in allowed:
            raise RuntimeError(f'{name} failed ({completed.returncode}); see {run / (name + ".log")}')

    def make(*arguments: str) -> list[str]:
        return ['make', *arguments, f'PYTHON={sys.executable}', f'BSC={args.bsc}']

    def test(target: str, simulator: str, suite: str = 'short') -> None:
        name = f'test-{target}-{simulator}-{suite}'
        command = (make('test-benchmark-rtl', f'SIM={simulator}', f'SUITE={suite}')
                   if target == 'benchmark_rtl' else make('test', f'TARGET={target}', f'SIM={simulator}', f'SUITE={suite}'))
        execute(name, command)
        xml = MODULE / f'build/{target}/cocotb/{simulator}/results-{target}-{suite}.xml'
        verdict['tests'][name] = verify_xml(xml, 14 if suite == 'short' else 1)
        shutil.copy2(xml, run / f'{name}.xml')

    try:
        execute('export-check', make('check-benchmark-rtl'))
        for simulator in ('verilator', 'icarus'):
            for target in ('dma', 'benchmark', 'benchmark_rtl'):
                test(target, simulator)
                if args.long:
                    test(target, simulator, 'long')
        execute('test-negative', make('test-negative', 'SIM=icarus', 'TARGET=dma'))
        if '全部 16 个 expected-fatal 用例通过' not in (run / 'test-negative.log').read_text():
            raise RuntimeError('Expected-fatal regression did not complete')
        verdict['negative_cases_passed'] = 16
        shutil.copytree(MODULE / 'build/benchmark-rtl', run / 'rtl')
        project = run / 'project'
        execute('quartus-compile', [args.quartus_sh, '-t', str(MODULE / 'tools/benchmark_project.tcl'),
                                    str(run / 'rtl'), str(project), args.family, args.device, 'compile', str(args.seed)])
        execute('timing-report', [args.quartus_sta, '-t', str(MODULE / 'tools/report_timing.tcl'),
                                  str(project / PROJECT)], allowed=(0, 2))
        verdict.update(inspect_reports(project))
        if sources() != initial:
            raise RuntimeError('Source files changed during iteration; results are stale')
        verdict['state'] = 'passed' if verdict['passed'] else 'timing_failed'
    except Exception as error:
        verdict.update(passed=False, state='flow_failed', error=str(error))
    (run / 'result.json').write_text(json.dumps(verdict, indent=2) + '\n')
    print(json.dumps({'state': verdict['state'], 'result': str(run / 'result.json'),
                      'problems': verdict.get('problems', []), 'error': verdict.get('error')}), flush=True)
    return 0 if verdict['passed'] else (2 if verdict['state'] == 'timing_failed' else 1)


if __name__ == '__main__':
    sys.exit(main())
