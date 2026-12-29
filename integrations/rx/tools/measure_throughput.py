#!/usr/bin/env python3
"""Reproducible sustained-RX measurements against an immutable tested RTL bundle."""
from datetime import datetime
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET

MODULE = Path(__file__).resolve().parents[1]
ROOT = MODULE.parents[1]


def measurement_frequency(signoff_mhz, requested_mhz=None):
    frequency = signoff_mhz if requested_mhz is None else requested_mhz
    if not math.isfinite(frequency) or not 50 <= frequency <= signoff_mhz:
        raise ValueError('Measurement frequency must be finite, at least 50 MHz, and no higher than signoff')
    return frequency


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reference', type=Path, required=True)
    p.add_argument('--sizes', default='256,512,1500,4068')
    p.add_argument('--lanes', default='1,4')
    p.add_argument('--delays', default='0,20,100')
    p.add_argument('--warmup', type=int, default=4000)
    p.add_argument('--window', type=int, default=20000)
    p.add_argument('--frequency-mhz', type=float,
                   help='Measurement clock; defaults to the passed signoff target and may not exceed it')
    args = p.parse_args()
    reference = args.reference.resolve()
    manifest = json.loads((reference / 'rtl/manifest.json').read_text())
    verdict = json.loads((reference / 'result.json').read_text())
    if not verdict['passed']:
        raise RuntimeError('Reference timing/functional gates must pass')
    frequency_mhz = measurement_frequency(verdict['target_mhz'], args.frequency_mhz)
    for name, expected in manifest['sha256'].items():
        actual = hashlib.sha256((reference / 'rtl/rtl' / name).read_bytes()).hexdigest()
        if actual != expected:
            raise RuntimeError(f'Reference RTL changed: {name}')
    run = MODULE / 'build/throughput-runs' / (datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])
    rtl = run / 'rtl'
    shutil.copytree(reference / 'rtl/rtl', rtl)
    quartus = Path(shutil.which('quartus_sh')).resolve()
    candidates = [quartus.parents[1] / 'eda/sim_lib/altera_mf.v',
                  quartus.parents[2] / 'ip/altera/subsystems/hssi_ss/example_project/common_f/altera_mf.v']
    model = next(x for x in candidates if x.is_file())
    shutil.copy2(model, rtl / 'altera_mf.v')
    tests = MODULE / 'cocotb/tests/test_rx_throughput.py'
    helpers = MODULE / 'cocotb/tests/test_rx_top.py'
    metadata = {'reference': str(reference), 'reference_state': verdict['state'],
                'reference_timing_target_mhz': verdict['target_mhz'],
                'measurement_frequency_mhz': frequency_mhz,
                'line_rate_gbps': int(os.getenv('RX_BENCH_LINE_GBPS', '0')),
                'scope': 'RTL cycle model using exact tested production bundle; not post-fit/board throughput',
                'rtl_sha256': manifest['sha256'], 'vendor_model': str(model),
                'vendor_model_sha256': hashlib.sha256(model.read_bytes()).hexdigest(),
                'test_sha256': {str(x.relative_to(ROOT)): hashlib.sha256(x.read_bytes()).hexdigest()
                                for x in (tests, helpers, Path(__file__))},
                'sizes': args.sizes, 'lanes': args.lanes, 'delays': args.delays,
                'warmup': args.warmup, 'window': args.window}
    (run / 'provenance.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(f'THROUGHPUT_DIR={run}', flush=True)
    env = dict(os.environ, SIM='icarus', RX_BENCH_RTL=str(rtl), RX_BENCH_BUILD=str(run / 'simulation'),
               RX_BENCH_RESULT=str(run / 'measurements.json'), RX_BENCH_SIZES=args.sizes,
               RX_BENCH_LANES=args.lanes, RX_BENCH_DELAYS=args.delays,
               RX_BENCH_WARMUP=str(args.warmup), RX_BENCH_WINDOW=str(args.window),
               RX_BENCH_FREQUENCY_MHZ=str(frequency_mhz),
               PYTHONPATH=str(ROOT / 'shared/python') + ':' + str(ROOT / 'shared/generated/retx/python'))
    command = [sys.executable, '-m', 'openrdma_flow_tb.sim.runner', '--project-root', str(MODULE),
               '--config', str(MODULE / 'tools/throughput_sim_config.py'), '--target', 'throughput', '--suite', 'short']
    with (run / 'simulation.log').open('w') as log:
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    xml = run / 'simulation/icarus/results-throughput-short.xml'
    if result.returncode or not xml.exists():
        raise RuntimeError(f'Benchmark failed; see {run / "simulation.log"}')
    x = ET.parse(xml).getroot()
    if len(x.findall('.//testcase')) != 1 or any(x.findall('.//' + t) for t in ('failure', 'error', 'skipped')):
        raise RuntimeError(f'Benchmark XML did not pass: {xml}')
    measured = json.loads((run / 'measurements.json').read_text())
    expected_count = len(args.sizes.split(',')) * len(args.lanes.split(',')) * len(args.delays.split(','))
    if len(measured['scenarios']) != expected_count:
        raise RuntimeError('Incomplete scenario matrix')
    if measured['frequency_mhz'] != frequency_mhz or any(
            scenario['frequency_mhz'] != frequency_mhz for scenario in measured['scenarios']):
        raise RuntimeError('Measured clock differs from the signed-off reference clock')
    for name, expected in manifest['sha256'].items():
        if hashlib.sha256((rtl / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError('RTL changed during benchmark')
    for relative, expected in metadata['test_sha256'].items():
        if hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() != expected:
            raise RuntimeError('Test inputs changed during benchmark')
    (run / 'result.json').write_text(json.dumps({'state': 'passed', 'scenario_count': expected_count,
        'measurements': 'measurements.json', 'provenance': 'provenance.json', 'xml': str(xml)}, indent=2) + '\n')
    print(f'PASS: {expected_count} byte-checked sustained-throughput scenarios; {run / "measurements.json"}', flush=True)


if __name__ == '__main__':
    main()
