#!/usr/bin/env python3
"""Measure explicitly scoped unloaded RX latency on an immutable passed bundle."""
from datetime import datetime
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET

from measure_throughput import measurement_frequency

MODULE = Path(__file__).resolve().parents[1]
ROOT = MODULE.parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--sizes', default='1,64,256,512,1500,4068')
    parser.add_argument('--samples', type=int, default=64)
    parser.add_argument('--completion-delay-cycles', type=int, default=0)
    parser.add_argument('--frequency-mhz', type=float)
    args = parser.parse_args()
    sizes = [int(x) for x in args.sizes.split(',')]
    if args.samples < 1 or args.completion_delay_cycles < 0 or not sizes or any(not 1 <= x <= 4068 for x in sizes):
        parser.error('Require positive samples, nonnegative delay, payload sizes 1..4068')
    reference = args.reference.resolve()
    verdict = json.loads((reference / 'result.json').read_text())
    manifest = json.loads((reference / 'rtl/manifest.json').read_text())
    if not verdict['passed']:
        raise RuntimeError('Reference timing/functional gates must pass')
    frequency = measurement_frequency(verdict['target_mhz'], args.frequency_mhz)
    for name, expected in manifest['sha256'].items():
        if hashlib.sha256((reference / 'rtl/rtl' / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError(f'Reference RTL changed: {name}')
    run = MODULE / 'build/latency-runs' / (datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])
    rtl = run / 'rtl'
    shutil.copytree(reference / 'rtl/rtl', rtl)
    quartus = Path(shutil.which('quartus_sh')).resolve()
    model = next(p for p in (quartus.parents[1] / 'eda/sim_lib/altera_mf.v',
        quartus.parents[2] / 'ip/altera/subsystems/hssi_ss/example_project/common_f/altera_mf.v') if p.is_file())
    shutil.copy2(model, rtl / 'altera_mf.v')
    inputs = [Path(__file__), MODULE / 'tools/latency_sim_config.py',
              MODULE / 'tools/measure_throughput.py', MODULE / 'cocotb/tests/test_rx_latency.py',
              MODULE / 'cocotb/tests/test_rx_top.py']
    metadata = dict(reference=str(reference), reference_timing_target_mhz=verdict['target_mhz'],
        measurement_frequency_mhz=frequency, rtl_sha256=manifest['sha256'], vendor_model=str(model),
        vendor_model_sha256=hashlib.sha256(model.read_bytes()).hexdigest(),
        input_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
        scope='RTL cycle model; not post-fit timing simulation, board, TX-RX or commercial NIC loopback')
    (run / 'provenance.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(f'LATENCY_DIR={run}', flush=True)
    env = dict(os.environ, SIM='icarus', RX_LATENCY_RTL=str(rtl), RX_LATENCY_BUILD=str(run / 'simulation'),
        RX_LATENCY_RESULT=str(run / 'measurements.json'), RX_LATENCY_SIZES=args.sizes,
        RX_LATENCY_SAMPLES=str(args.samples), RX_LATENCY_DELAY=str(args.completion_delay_cycles),
        RX_LATENCY_FREQUENCY_MHZ=str(frequency),
        PYTHONPATH=str(ROOT / 'shared/python') + ':' + str(ROOT / 'shared/generated/retx/python'))
    command = [sys.executable, '-m', 'openrdma_flow_tb.sim.runner', '--project-root', str(MODULE),
               '--config', str(MODULE / 'tools/latency_sim_config.py'), '--target', 'latency', '--suite', 'short']
    with (run / 'simulation.log').open('w') as log:
        process = subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    xml = run / 'simulation/icarus/results-latency-short.xml'
    if process.returncode or not xml.exists():
        raise RuntimeError(f'Latency benchmark failed; see {run / "simulation.log"}')
    tree = ET.parse(xml).getroot()
    if len(tree.findall('.//testcase')) != 1 or any(tree.findall('.//' + tag) for tag in ('failure', 'error', 'skipped')):
        raise RuntimeError(f'Latency benchmark XML did not pass: {xml}')
    data = json.loads((run / 'measurements.json').read_text())
    if data['frequency_mhz'] != frequency or [x['payload_size'] for x in data['scenarios']] != sizes:
        raise RuntimeError('Incomplete or mismatched latency measurements')
    if any(x['samples'] != args.samples or len(x['observations_cycles']) != args.samples for x in data['scenarios']):
        raise RuntimeError('Incomplete latency samples')
    for relative, expected in metadata['input_sha256'].items():
        if hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() != expected:
            raise RuntimeError('Latency test inputs changed during measurement')
    for name, expected in manifest['sha256'].items():
        if hashlib.sha256((rtl / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError('RTL changed during latency measurement')
    (run / 'result.json').write_text(json.dumps(dict(state='passed', scenario_count=len(sizes),
        packet_count=len(sizes) * args.samples, measurements='measurements.json', xml=str(xml)), indent=2) + '\n')
    print(f'PASS: {len(sizes) * args.samples} byte-checked unloaded latency samples; {run / "measurements.json"}', flush=True)


if __name__ == '__main__':
    main()
