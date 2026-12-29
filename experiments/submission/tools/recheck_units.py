"""Recompute E1 model rates from immutable events, without rewriting v1 oracles."""
import argparse
import csv
import json
import math
from pathlib import Path

from openrdma_flow_tb.evidence import read_json, read_jsonl, sha256_file


def rate(run):
    manifest = read_json(run / 'manifest.json')
    if manifest['status'] != 'COMPLETED' or read_json(run / 'validation.json')['status'] != 'PASS':
        raise ValueError(f'Unvalidated run: {run}')
    for item in manifest['artifacts']:
        path = (run / item['path']).resolve()
        if not path.is_relative_to(run.resolve()) or sha256_file(path) != item['sha256']:
            raise ValueError(f'Archive mismatch: {path}')
    events = read_jsonl(run / 'events.jsonl')
    begin, = (e for e in events if e['event'] == 'measurement_begin')
    end, = (e for e in events if e['event'] == 'measurement_end')
    period = manifest['model_clock_period_ns']
    if not math.isfinite(period) or period <= 0 or begin['time_unit'] != 'cycle' or end['time_unit'] != 'cycle':
        raise ValueError(f'Invalid model clock or interval units: {run}')
    cycles = end['time'] - begin['time']
    payloads = [e['attrs'] for e in events if e['event'] == 'payload_last'
                and begin['seq'] <= e['seq'] <= end['seq']]
    if not payloads or cycles <= 0 or len({p['msg'] for p in payloads}) != len(payloads):
        raise ValueError(f'Invalid payload interval: {run}')
    bits = sum(p['bytes'] for p in payloads) * 8
    saved = read_json(run / 'oracle.json')['measurement']
    if not math.isclose(bits / cycles, saved['payload_goodput_bits_per_cycle']):
        raise ValueError(f'Cycle rate differs from saved oracle: {run}')
    return dict(run_id=run.name, series=run.parent.name, evidence_level=manifest['evidence_level'],
                events_sha256=sha256_file(run / 'events.jsonl'), model_clock_period_ns=period,
                cycles=cycles, payload_bits=bits, bits_per_cycle=bits / cycles,
                model_bits_per_ns=bits / (cycles * period), v1_bits_per_ns=saved['payload_goodput_bits_per_ns'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('e1', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    with (args.e1 / 'submission-comparison.csv').open() as stream:
        paths = [args.e1 / row['aggregate_source'] / row['run_id'] for row in csv.DictReader(stream)]
    passive = args.e1 / 'passive-bdp-20261226'
    paths.extend(passive / row['run_id'] for row in read_json(passive / 'passive-bdp-r1.json')['rows'])
    if len(set(paths)) != len(paths) or not paths:
        raise ValueError('Duplicate or empty run selection')
    rows = [rate(path) for path in paths]
    with args.output.open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({'runs': len(rows), 'unit_mismatches': sum(
        not math.isclose(r['model_bits_per_ns'], r['v1_bits_per_ns']) for r in rows)}))


if __name__ == '__main__':
    main()
