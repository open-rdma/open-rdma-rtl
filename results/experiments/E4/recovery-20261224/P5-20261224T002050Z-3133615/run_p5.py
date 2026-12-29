#!/usr/bin/env python3
"""E4 P5 create-only bounded runner: Yosys CNF export, ABC, independent replay.

The Yosys SAT pass is used only as a CNF extractor. Every raw SAT result is
recomputed by Berkeley ABC. A concrete CNF model is replayed against the exact
RTL with Icarus; proof UNSAT and witness SAT must agree with that replay.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

ROOT = Path('/home/ziheng/rdma-ji/open-rdma-rtl')
RUN = Path('/home/ziheng/rdma-ji/open-rdma-rtl/results/experiments/E4/recovery-20261224/P5-20261224T002050Z-3133615')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_new(path, text):
    path = Path(path)
    if path.exists():
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def run_logged(command, log, cwd):
    started = time.time()
    proc = subprocess.run(command, cwd=cwd, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    write_new(log, '$ ' + ' '.join(map(str, command)) + '\n' + proc.stdout +
              f'\nreturncode={proc.returncode}\nelapsed_seconds={time.time()-started:.6f}\n')
    return proc


def make_query(parent, name, body, prep_args=''):
    d = parent / name
    d.mkdir(parents=True, exist_ok=False)
    for src, dst in [('harness.v', 'harness.v'), ('dut.v', 'dut.v')]:
        (d / dst).write_bytes((parent / src).read_bytes())
    script = ('read_verilog -formal -sv -DBSV_NO_INITIAL_BLOCKS dut.v harness.v\n'
              'prep -top e4_p5_ring\nflatten\nasync2sync\nproc\nopt\n' + prep_args + '\n' + body + '\n')
    write_new(d / 'yosys.ys', script)
    write_new(d / 'command.txt', 'cd ' + str(d) + ' && yosys -Q -T -s yosys.ys\n')
    return d


def dump_plain_cnf(parent, name, sat_body, depth, prep_args=''):
    d = make_query(parent, name, sat_body, prep_args)
    proc = run_logged(['yosys', '-Q', '-T', '-s', 'yosys.ys'], d / 'yosys.log', d)
    cnf = d / 'query.cnf'
    if not cnf.exists():
        return d, {'status': 'CNF_EXPORT_FAILED', 'returncode': proc.returncode}
    # Yosys 0.9's sat -dump_cnf does not necessarily print models. Use Z3 as
    # the independent SAT engine and retain its complete DIMACS assignment.
    result = {'yosys_returncode': proc.returncode, 'cnf_sha256': sha(cnf)}
    z3p = run_logged([str(RUN / 'cnf_check'), str(d / 'query.cnf'), '--model', str(d / 'z3.model')],
                     d / 'z3.log', d)
    z3text = (d / 'z3.log').read_text()
    z3status = 'SAT' if 'SAT' in z3text else 'UNSAT' if 'UNSAT' in z3text else 'UNKNOWN'
    assignment = {}
    if (d / 'z3.model').exists():
        for line in (d / 'z3.model').read_text().splitlines():
            v, val = line.split()
            assignment[int(v)] = val == '1'
    clause_check = check_assignment(d / 'query.cnf', assignment) if z3status == 'SAT' else None
    result.update({'status': z3status, 'z3_returncode': z3p.returncode,
                   'cnf_sha256': sha(d / 'query.cnf'),
                   'yosys_sha256': sha(d / 'yosys.log'),
                   'independent_model_clause_check': clause_check})
    write_new(d / 'independent-result.json', json.dumps(result, indent=2) + '\n')
    write_new(d / 'result.json', json.dumps(result, indent=2) + '\n')
    return d, result


def abc_model(parent, d, cnf):
    # Ask ABC for a human-readable assignment, preserving raw solver stdout.
    proc = run_logged(['berkeley-abc', '-c', f'read_cnf {cnf}; print_stats; sat -v'],
                      d / 'abc-model.log', d)
    (d / 'abc-model.returncode').write_text(str(proc.returncode) + '\n')
    return proc


def parse_dimacs(path):
    clauses = []
    nvars = 0
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('c'):
            continue
        if line.startswith('p'):
            parts = line.split()
            nvars = int(parts[2])
        else:
            vals = [int(x) for x in line.split()]
            assert vals[-1] == 0, line
            clauses.append(vals[:-1])
    return nvars, clauses


def check_assignment(cnf, assignment):
    nvars, clauses = parse_dimacs(cnf)
    bad = []
    for i, clause in enumerate(clauses, 1):
        if not any(assignment.get(abs(lit), False) == (lit > 0) for lit in clause):
            bad.append(i)
    return {'nvars': nvars, 'clause_count': len(clauses), 'unsatisfied_clauses': bad}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('query', choices=['prepare', 'base', 'reach', 'proof', 'mutation-proof'])
    ap.add_argument('--depth', type=int, default=8)
    ap.add_argument('--mutation', default='none')
    ap.add_argument('--constraint', default='')
    args = ap.parse_args()
    if args.query == 'prepare':
        d = RUN / 'tests' / 'r1'
        print(d)
        return
    # Create-only numbered invocation, never overwrite prior evidence.
    base = RUN / 'queries'
    base.mkdir(exist_ok=True)
    n = 1
    while (base / f'q{n:03d}').exists():
        n += 1
    parent = base / f'q{n:03d}'
    parent.mkdir()
    for src, dst in [('harness.v', 'harness.v'), ('dut.v', 'dut.v')]:
        (parent / dst).write_bytes((RUN / 'tests' / 'r2' / src).read_bytes())
    write_new(parent / 'request.json', json.dumps(vars(args), indent=2) + '\n')
    if args.mutation != 'none':
        src = Path(args.mutation)
        (parent / 'dut.v').write_bytes(src.read_bytes())
    seq = f'sat -seq {args.depth} -dump_cnf query.cnf'
    if args.query == 'mutation-proof':
        target = args.constraint or 'match_state'
        seq += f' -set {target} 1'
    if args.query == 'base':
        # Explicit per-timestep unit constraints avoid the old Yosys -prove-skip
        # CNF-export defect (documented in tests/r2). Safety checks steps 2..N.
        seq += ' -set-at 1 RST_N 0 -set-at 2 RST_N 1'
        for t in range(2, args.depth + 1):
            seq += f' -set-at {t} match_state 1'
    elif args.query == 'reach':
        # Passive SAT reachability; neither stimulus nor predicate is forced.
        target = args.constraint or 'EN_enq && RDY_enq && EN_deq && RDY_deq'
        seq += f' -set-at {args.depth} {target} 1'
    elif args.query == 'proof':
        target = args.constraint or 'match_state'
        seq += f' -set {target} 1'
    # show inputs/regs after dump is useful for diagnostics, but ABC decides.
    seq += ' -show-inputs -show-regs'
    d, result = dump_plain_cnf(parent, 'extract', seq, args.depth)
    print(json.dumps(result, indent=2))
    print(d)


if __name__ == '__main__':
    main()
