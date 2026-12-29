"""Run one fresh, non-overwriting matrix. Analyze saved edges separately."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from cocotb_tools.runner import get_runner
from openrdma_flow_tb.sim.runner import validate_results
from workload import PATHS, workload

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
E1 = ROOT / 'results/experiments/E1/submission-comparison.csv'
PROFILE = os.environ.get('PROFILE', 'original')
BUILD = HERE / 'build' / {'stream': 'stream', 'original': ''}[PROFILE]
TOP = 'mkE1SharedTx'
KEYS = 'messages payload_size qps dma_outstanding dma_latency completion_order stall pmtu'.split()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save(p, obj):
    p.write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n')


def plan():
    # Retain only exact semantic and chunk matches, not a join on case names.
    matched = {path: set() for path in PATHS}
    with E1.open() as stream:
        for row in csv.DictReader(stream):
            if row['status'] == 'PASS':
                matched[row['path']].add(tuple(row[k] for k in KEYS + [
                    'semantic_requests_sha256', 'dma_chunks_sha256']))
    common = sorted(set.intersection(*matched.values()))
    assert len(common) == 20
    for i, key in enumerate(common):
        params = {k: int(v) if v.isdigit() else v for k, v in zip(KEYS, key)}
        yield f'e1-{i:02}', dict(workload=params, mode='saturated', original_hashes=key[-2:])
    for size in (128, 256, 512, 65536):
        yield f'size-{size}', dict(workload=dict(payload_size=size, messages=32), mode='saturated')
    for size in (128, 1024):
        for mode in ('saturated', 'paced'):
            params = dict(payload_size=size, messages=1024, qps=4, dma_outstanding=8)
            yield f'long-{size}-{mode}', dict(workload=params, mode=mode)
    for size in (64, 1024, 4096):
        yield f'paced-{size}', dict(workload=dict(payload_size=size, messages=32), mode='paced')
    for size in (128, 1024):
        params = dict(payload_size=size, messages=128, qps=4, dma_outstanding=8)
        yield f'matched-{size}', dict(workload=params, mode='matched39')


def simulate(job):
    dest, case = job
    dest.mkdir()
    save(dest / 'case.json', case)
    workload(case)
    runner = get_runner('verilator')
    runner.test(hdl_toplevel=TOP, hdl_toplevel_lang='verilog', test_module='drive',
                build_dir=BUILD / 'sim', test_dir=dest, results_xml='results.xml',
                seed=1234, log_file=dest / 'simulation.log')
    validate_results(dest / 'results.xml', 'long')
    return dest.name


def snapshot(out):
    paths = [E1, HERE / 'Makefile', HERE / 'E1SharedTx.bsv', HERE / 'drive.py',
             HERE / 'workload.py', HERE / 'run.py', HERE / 'build.py', HERE.parent / 'model_wqe.py',
             ROOT / 'experiments/implementation/E3/src/E3V0.bsv',
             ROOT / 'integrations/tx/cocotb/m0_chain_model.py', BUILD / 'bsc.log',
             *sorted((BUILD / 'rtl').glob('*.v'))]
    if PROFILE == 'stream':
        paths.extend([HERE / 'derive_stream.py', BUILD / 'derived/E3V0.bsv'])
    paths.extend(sorted((ROOT / 'shared/python/openrdma_flow_tb').rglob('*.py')))
    files = {}
    for p in paths:
        rel = p.relative_to(ROOT)
        dst = out / 'source' / rel
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(p, dst)
        files[str(rel)] = sha(dst)
    return files


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--only', nargs='+')
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Python assertions are required')
    groups = dict(plan())
    if args.only:
        groups = {name: groups[name] for name in args.only}
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    binary = BUILD / 'sim' / TOP
    manifest = dict(groups=groups, profile=PROFILE, seed=1234, clock_ps=2000, python=sys.version,
                    simulator_sha256=sha(binary), source=snapshot(out),
                    verilator=subprocess.check_output(['verilator', '--version'], text=True).strip())
    save(out / 'manifest.json', manifest)
    jobs = [(out / f'{name}-{path}', dict(group, path=path))
            for name, group in groups.items() for path in PATHS]
    failures = []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = [(dest, pool.submit(simulate, (dest, case))) for dest, case in jobs]
        for dest, future in futures:
            try:
                future.result()
            except (Exception, SystemExit) as exc:
                failures.append((dest.name, str(exc)))
    assert sha(binary) == manifest['simulator_sha256']
    assert all(sha(ROOT / p) == h for p, h in manifest['source'].items())
    save(out / 'simulation.json', dict(attempted=len(jobs), failures=failures,
         edges={p.name: sha(p / 'edges.tsv.gz') for p, _ in jobs if (p / 'edges.tsv.gz').exists()}))
    if failures:
        raise SystemExit(failures)
    print(f'{len(jobs)} simulations complete; run check.py to validate semantics and metrics')


if __name__ == '__main__':
    main()
