"""Join validated E1-B profiles only if the shared implementation and B2 agree."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path

from check import write_csv
from run import PATHS, plan, sha


def verified(analysis, profile):
    root = analysis.parent
    stamp = json.loads((analysis / 'validation.json').read_text())
    assert stamp['status'] == 'PASS' and stamp['profile'] == profile
    assert stamp['checker_sha256'] == sha(Path(__file__).with_name('check.py'))
    for name, h in stamp['files'].items():
        assert sha(analysis / name) == h, name
    for name in ('manifest', 'simulation'):
        assert sha(root / f'{name}.json') == stamp[name + '_sha256']
    manifest = json.loads((root / 'manifest.json').read_text())
    rtl = {}
    for rel, h in manifest['source'].items():
        if rel.endswith('.v'):
            p = root / 'source' / rel
            assert sha(p) == h
            lines = (line for line in p.read_bytes().splitlines(True) if not line.startswith(b'// On '))
            rtl[p.name] = hashlib.sha256(b''.join(lines)).digest()
    with (analysis / 'comparison.csv').open() as f:
        rows = {(r['group'], r['path']): r for r in csv.DictReader(f)}
    assert len(rows) == stamp['cases']
    hashes = json.loads((root / 'simulation.json').read_text())['edges']
    for name in manifest['groups']:
        b0, b1, b2 = [rows[name, path] for path in PATHS]
        assert all(b0[k] == b1[k] for k in b0 if k != 'path')
        assert float(b1['mean_fetch_first_to_last']) == (30 if profile == 'original' else 15)
        p = root / (name + '-B2') / 'edges.tsv.gz'
        assert sha(p) == hashes[p.parent.name]
        yield name, (rtl, b1, b2, hashlib.sha256(gzip.decompress(p.read_bytes())).digest())


def main():
    if not __debug__:
        raise RuntimeError('Python assertions are required')
    parser = argparse.ArgumentParser()
    parser.add_argument('--original', type=Path, nargs='+', required=True)
    parser.add_argument('--stream', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    original = {}
    for d in args.original:
        for name, evidence in verified(d, 'original'):
            assert name not in original
            original[name] = evidence
    stream = dict(verified(args.stream, 'stream'))
    assert original.keys() == stream.keys() == dict(plan()).keys()
    rows = []
    for name, (rtl, v0, b2, trace) in sorted(original.items()):
        new_rtl, fast, replay, new_trace = stream[name]
        assert rtl.keys() == new_rtl.keys()
        assert {k for k in rtl if rtl[k] != new_rtl[k]} == {'mkE3V0.v'}
        assert trace == new_trace and all(b2[k] == replay[k] for k in b2 if k != 'profile')
        row = {k: b2[k] for k in ('group', 'mode', 'messages', 'payload', 'qps', 'latency',
                                   'outstanding', 'order', 'stall')}
        for key in ('steady_bits_cycle', 'full_bits_cycle', 'cold_dma', 'cold_sof',
                    'mean_last_eof', 'steady_ii'):
            for label, data in [('original', v0), ('stream', fast), ('B2', b2)]:
                row[label + '_' + key] = data[key]
        for key in ('steady_bits_cycle', 'full_bits_cycle'):
            for label, data in [('original', v0), ('stream', fast)]:
                row[key + '_vs_' + label] = float(b2[key]) / float(data[key])
        rows.append(row)
    write_csv(args.out, rows)
    print(f'{len(rows)} groups PASS: only mkE3V0.v differs, B2 traces identical')


if __name__ == '__main__':
    main()
