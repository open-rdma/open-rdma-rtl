"""Compare verified E1-B M3 edge traces in the original measurement windows."""
import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from openrdma_flow_tb.tx.model.m3 import EthPacket, TxCommit


def traces(root, analysis):
    path = root / analysis
    assert json.loads((path / 'validation.json').read_text())['status'] == 'PASS'
    with (path / 'comparison.csv').open() as stream:
        return {row['group'] + '-' + row['path']: row for row in csv.DictReader(stream)}


def analyze(root, name, row):
    lo = int(row['window_start'])
    hi = int(row['window_end'])
    commits = {}
    last = {}
    gaps = Counter()
    late = Counter()
    beats = 0
    holes = 0
    with gzip.open(root / name / 'edges.tsv.gz', 'rt') as stream:
        for line in stream:
            t, port, data = line.split()
            t = int(t)
            if t > hi:
                break
            if port == 'txCommitPipeOut':
                c = TxCommit.unpack(int(data, 16))
                commits[int(c.channel), int(c.requestId), int(c.psn)] = t
            if not port.startswith('channel'):
                continue
            ch = int(port[7])
            w = EthPacket.unpack(int(data, 16))
            if lo < t:
                beats += 1
                prev, eof = last[ch]
                gap = t - prev - 1
                assert eof == int(w.sof)
                if eof:
                    gaps[gap] += 1
                    if commits[ch, int(w.requestId), int(w.psn)] > prev:
                        late[gap] += 1
                else:
                    holes += gap
            last[ch] = (t, int(w.eof))
    return dict(bits_cycle=round(float(row['steady_bits_cycle']), 5),
                full_bits_cycle=round(float(row['full_bits_cycle']), 5),
                window_cycles=hi-lo, idle_channel_cycles=4*(hi-lo)-beats,
                gap_histogram=dict(sorted(gaps.items())), late_commit_histogram=dict(sorted(late.items())),
                intra_frame_idle=holes)


base, candidate = map(Path, sys.argv[1:])
ref = traces(base, 'analysis-r2')
trial = traces(candidate, 'analysis')
summary = {}
for name, row in trial.items():
    for key in ('frame_sha256', 'request_sha256', 'chunks_sha256'):
        assert ref[name][key] == row[key], (name, key)
    assert json.loads((base / name / 'case.json').read_text()) == json.loads((candidate / name / 'case.json').read_text())
    summary[name] = dict(baseline=analyze(base, name, ref[name]), candidate=analyze(candidate, name, row))
print(json.dumps(summary, indent=2))
