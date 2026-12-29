#!/usr/bin/env python3
"""Exhaustively check mkE4SmallQueue3 transitions against raw-enable semantics.

Enumerates every reachable count/read/write/data state (data alphabet is
representative, not complete: equivalence is over actual enqueue values and
arbitrary pre-reset data), every enable combination, every representative
value, and reset. The result is exact for queue shape/pointer/head behavior.
"""
import json
from pathlib import Path
from collections import deque

ROOT = Path('/home/ziheng/rdma-ji/open-rdma-rtl')
OUT = ROOT / 'results/experiments/E4/recovery-20261224/P5-20261224T002050Z-3133615/tests/exhaustive-r5'
OUT.mkdir(parents=True, exist_ok=False)
ALPHABET = (0x00000000, 0x11111111, 0xAAAAAAAA, 0xFFFFFFFF)


def next_state(s, rst, enq, deq, clear, value):
    count, rp, wp, d0, d1, d2 = s
    # Production data writes are independent and occur even during reset.
    if enq and wp == 0: d0 = value
    if enq and wp == 1: d1 = value
    if enq and wp == 2: d2 = value
    if clear:
        return (0, 0, 0, d0, d1, d2)
    if not rst:
        return (0, 0, 0, d0, d1, d2)
    # Raw count priority clear > deq > enq.
    if deq: count = (count - 1) & 3
    elif enq: count = (count + 1) & 3
    if deq: rp = 0 if rp == 2 else rp + 1
    if enq: wp = 0 if wp == 2 else wp + 1
    return count, rp, wp, d0, d1, d2


def outputs(s):
    count, rp, wp, d0, d1, d2 = s
    return {'RDY_enq': count != 3, 'RDY_deq': count != 0,
            'notFull': count != 3, 'notEmpty': count != 0,
            'first': (d0, d1, d2)[rp] if count != 0 else None}

# All structurally reachable states over the representative data alphabet.
initial_data = ALPHABET[2]
initial = (0, 0, 0, initial_data, initial_data, initial_data)
seen = {initial}
queue = deque([initial])
transitions = []
while queue:
    s = queue.popleft()
    for rst in (0, 1):
        for enq in (0, 1):
            for deq in (0, 1):
                for clear in (0, 1):
                    for value in ALPHABET:
                        ns = next_state(s, rst, enq, deq, clear, value)
                        transitions.append({'state': s, 'rst': rst, 'enq': enq, 'deq': deq,
                                            'clear': clear, 'value': value, 'next': ns})
                        if ns not in seen:
                            seen.add(ns); queue.append(ns)

# Check each transition against a second direct implementation of the raw spec.
def direct(s, rst, enq, deq, clear, value):
    c, r, w, a, b, d = s
    data = [a, b, d]
    if enq: data[w] = value
    if rst:
        if clear: c = 0; r = 0; w = 0
        else:
            if deq: c = (c - 1) % 4
            elif enq: c = (c + 1) % 4
            if deq: r = (r + 1) % 3
            if enq: w = (w + 1) % 3
    else:
        c = 0; r = 0; w = 0
    return (c, r, w, *data)

mismatches = []
for t in transitions:
    expected = direct(t['state'], t['rst'], t['enq'], t['deq'], t['clear'], t['value'])
    if expected != t['next']:
        mismatches.append(t)

# Reachability witnesses for handshake/head/polarity controls.
def find(predicate, max_depth=12):
    q = deque([(initial, [])])
    visited = {initial}
    while q:
        s, path = q.popleft()
        if predicate(outputs(s)):
            return s, path
        if len(path) >= max_depth: continue
        for rst, enq, deq, clear, value in [
            (1,1,0,0,0x11111111), (1,0,1,0,0x11111111),
            (1,1,1,0,0x33333333), (1,0,0,1,0x11111111),
            (1,1,0,0,0x55555555), (1,0,1,0,0x55555555),
            (1,1,0,0,0x77777777)]:
            ns = next_state(s, rst, enq, deq, clear, value)
            if ns not in visited:
                visited.add(ns); q.append((ns, path + [(rst,enq,deq,clear,value)]))
    return None

controls = {
    'empty_notFull_ready': find(lambda o: o['notFull'] and o['RDY_enq'] and not o['notEmpty'] and not o['RDY_deq']),
    'nonempty_head_deq': find(lambda o: o['notEmpty'] and o['RDY_deq'] and o['first'] == 0x11111111),
    'full_polarity': find(lambda o: not o['notFull'] and not o['RDY_enq']),
    'simultaneous_handshakes': find(lambda o: o['RDY_enq'] and o['RDY_deq']),
}

def enc(x):
    if isinstance(x, tuple): return list(x)
    raise TypeError
result = {'scope': 'finite representative-data exhaustive shape/pointer/raw-enable model check; not unbounded RTL proof',
          'reachable_states': len(seen), 'transitions_checked': len(transitions),
          'mismatches': len(mismatches), 'controls': {k: v is not None for k,v in controls.items()},
          'data_alphabet': [hex(x) for x in ALPHABET]}
(OUT / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
(OUT / 'transitions.json').write_text(json.dumps(transitions, default=enc))
(OUT / 'controls.json').write_text(json.dumps(controls, default=enc, indent=2) + '\n')
print(json.dumps(result, indent=2))
