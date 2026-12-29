#!/usr/bin/env python3
"""Audit the fitted TX matrix or run the missing seed-2 jobs serially."""
import argparse
import csv
import fcntl
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from inspect_reports import inspect

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parents[3]
OUT = ROOT / 'results/experiments/E3'
SDC = TOOLS.parent / 'quartus/e3_tx_400mhz.sdc'
QUARTUS = Path('/tools/altera_pro/25.1/quartus/bin')
REFERENCE = ['v0-seed1-long-r1c', # V1 seed 1 has stale hashes (two empty TSVs, result.json).
             'v1-seed2-long-r1-fit-negative', 'v2-seed1-long-r1-fit-negative',
             'v3-seed1-long-r1-fit-negative']


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()


def save(path, data):
    with path.open('x') as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write('\n')


def check(run):
    variant, seed = run.name.split('-')[:2]
    index = json.loads((run / 'artifacts.json').read_text())
    entries = index if isinstance(index, list) else index['artifacts']
    files = set()
    for item in entries:
        name = item['path']
        if name == 'artifacts.json':  # legacy non-fixed-point self-entry
            continue
        p = run / name
        require(p.resolve().is_relative_to(run.resolve()) and name not in files, name)
        require(p.stat().st_size == item['bytes'] and sha(p) == item['sha256'], str(p))
        files.add(name)
    require({'bundle/manifest.json', 'bundle/tx.qip', 'project/timing_reports/summary.tsv'} <= files,
            'missing indexed inputs')
    bundle = run / 'bundle'
    m = json.loads((bundle / 'manifest.json').read_text())
    require(m.get('variant', 'V1').lower() == variant and m['top'] == 'e3_tx_benchmark', 'top')
    require(set(m['rtl']) == set(m['sha256']) != set(), 'RTL list')
    for name, digest in m['sha256'].items():
        require('bundle/rtl/' + name in files and sha(bundle / 'rtl' / name) == digest, name)
    project = run / 'project'
    qsf, = project.glob('*.qsf')
    revision = qsf.stem  # legacy V1 seed 2 retained the seed 1 revision name
    text = qsf.read_text()
    for key, value in [('SEED', seed[4:]), ('DEVICE', 'AGIB027R29A1E2VC'),
                       ('OPTIMIZATION_MODE', '"HIGH PERFORMANCE EFFORT"'),
                       ('TOP_LEVEL_ENTITY', 'e3_tx_benchmark'), ('NUM_PARALLEL_PROCESSORS', '4')]:
        require(re.findall(r'^set_global_assignment -name ' + key + r' (.*)$', text, re.M) == [value], key)
    original = run.name.removesuffix('-fit-negative')
    sdc = OUT / 'logs' / (original + '-preserved.sdc')
    require(sha(sdc) == sha(SDC), 'SDC differs')
    r = inspect(project, revision)
    t = r['timing']
    require(r['fitter_status'] == 'Successful' and r['fitter'].get('fitter_alms'), 'incomplete fit')
    expected = {(str(i), group, kind) for i in range(1, 6) for group in ('all_internal', 'core_internal')
                for kind in ('setup', 'hold', 'recovery', 'removal')}
    for table in ('paths', 'path_set_tns'):
        require(len(t[table]) == len(expected) and {(p['corner'], p['group'], p['check']) for p in t[table]} == expected, table)
    require(len({c['condition'] for c in t['corners']}) == 5, 'distinct corners')
    for c in t['corners']:
        require(c.get('fmax_clock') == 'e3_clk' and all(c.get(k) is not None for k in
                ['min_pulse_slack_ns', 'worst_setup_slack_ns', 'worst_hold_slack_ns', 'restricted_fmax_mhz']), str(c))
    default = r['default_sta']
    require(default['Setup']['slack_ns'] == t['worst_setup_slack_ns'], 'default setup mismatch')
    key = ('fitter_alms', 'fitter_registers', 'fitter_m20k', 'fitter_block_memory_bits', 'fitter_dsp', 'fitter_pll')
    row = dict(run_id=run.name, variant=variant, seed=int(seed[4:]),
               **{k: r['fitter'][k] for k in key}, setup_wns_ns=t['worst_setup_slack_ns'],
               hold_wns_ns=t['worst_hold_slack_ns'], pulse_ns=t['worst_min_pulse_slack_ns'],
               default_endpoint_tns_ns=default['Setup']['tns_ns'], fmax_mhz=t['lowest_fmax_mhz'],
               restricted_fmax_mhz=t['lowest_restricted_fmax_mhz'], timing_passed=t['passed'],
               corners=len(t['corners']), verified_nonself_files=len(files),
               legacy_self_entry_excluded=any(x['path']=='artifacts.json' for x in entries),
               rtl_manifest_sha256=sha(bundle/'manifest.json'), sdc_sha256=sha(sdc),
               input_bits=m['input_bits'], output_bits=m['output_bits'])
    return row, t


def command(prefix, name, limit, *args):
    with Path(f'{prefix}-{name}.log').open('x') as f:
        proc = subprocess.run(['timeout', '-k', '30s', limit, *args], stdout=f, stderr=subprocess.STDOUT)
    Path(f'{prefix}-{name}.rc').write_text(str(proc.returncode) + '\n')
    proc.check_returncode()


def launch(ref, tag):
    variant = ref.split('-')[0]
    seed = '1' if variant == 'v1' else '2'
    name = f'{variant}-seed{seed}-{tag}'
    project = TOOLS.parent / 'work' / name
    run = OUT / 'runs' / name
    prefix = OUT / 'logs' / name
    require(not (project.exists() or run.exists() or list(prefix.parent.glob(name+'-*'))), 'existing attempt '+name)
    require(subprocess.run(['pgrep', '-x', 'quartus_sh|quartus_fit|quartus_syn|quartus_sta'], stdout=subprocess.DEVNULL).returncode == 1, 'Quartus busy')
    bundle = OUT / 'runs' / ref / 'bundle'
    rev = f'e3_{variant}_seed{seed}'
    shutil.copyfile(SDC, str(prefix)+'-preserved.sdc')
    save(Path(str(prefix)+'-start.json'), dict(start_utc=datetime.now(timezone.utc).isoformat(),
        reference=ref, bundle_manifest=sha(bundle/'manifest.json'), qip=sha(bundle/'tx.qip'), sdc=sha(SDC),
        harness={p.name:sha(p) for p in (Path(__file__), TOOLS/'create_project.tcl', TOOLS/'report_all_corners.tcl', TOOLS/'inspect_reports.py', TOOLS/'archive_run.py')}))
    command(prefix, 'create', '2m', QUARTUS/'quartus_sh', '-t', TOOLS/'create_project.tcl', bundle,
            project, 'Agilex 7', 'AGIB027R29A1E2VC', '400', seed, rev)
    command(prefix, 'compile', '2h', QUARTUS/'quartus_sh', '--flow', 'compile', project/rev, '-c', project/(rev+'.qpf'))
    require('Fitter Status : Successful' in (project/'output_files'/(rev+'.fit.summary')).read_text(), 'no fit')
    command(prefix, 'sta', '25m', QUARTUS/'quartus_sta', '-t', TOOLS/'report_all_corners.tcl', project/rev,
            project/'timing_reports', rev)
    command(prefix, 'archive', '5m', sys.executable, TOOLS/'archive_run.py', '--project', project,
            '--revision', rev, '--seed', seed, '--run', run, '--bundle', bundle)
    return run


def report(dest, names):
    dest.mkdir(parents=True, exist_ok=False)
    rows, paths, details = [], [], {}
    for name in names:
        row, timing = check(OUT/'runs'/name)
        rows.append(row)
        details[name] = timing
        paths.extend(dict(run_id=name, **p) for p in timing['paths'])
    for variant in ('v0', 'v1', 'v2', 'v3'):
        require(len({r['rtl_manifest_sha256'] for r in rows if r['variant']==variant}) == 1, 'different RTL by seed')
    for filename, data in [('implementation-summary', rows), ('critical-paths', paths)]:
        with (dest/(filename+'.csv')).open('x', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
    save(dest/'timing.json', details)
    save(dest/'implementation-summary.json', rows)
    print([(r['run_id'],r['setup_wns_ns'],r['fmax_mhz']) for r in rows], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag', type=lambda s: s if re.fullmatch('[a-zA-Z0-9_-]+', s) else parser.error('invalid tag'))
    parser.add_argument('--launch', action='store_true')
    parser.add_argument('--include', nargs='*', default=[])
    args = parser.parse_args()
    dest = OUT/'matrices'/args.tag
    names = REFERENCE + args.include
    report(dest/'baseline', names)
    if args.launch:
        with (OUT/'logs'/'seed-matrix.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for ref in (REFERENCE[0], REFERENCE[2], REFERENCE[3], REFERENCE[1]):
                run = launch(ref, args.tag)
                names.append(run.name)
                report(dest/run.name, names)
