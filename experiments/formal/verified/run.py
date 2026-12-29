"""Fresh E4 builds, bounded SAT, independent DIMACS checks and cycle replay."""
import argparse
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BSC = Path(os.getenv('BSC', '/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc'))
LIB = BSC.parent.parent / 'lib/Verilog'
DEFINES = ['-DBSC_NO_INITIAL_BLOCKS', '-DBSV_NO_INITIAL_BLOCKS']
CASES = {
    'P4': ('mkE4ReplayLookup', 1, 'probe_rows[276:245] == probe_handle',
           'probe_rows[250:245] == probe_handle[5:0]'),
    'P6': ('mkRetxStateManager', 1, "(journalStates[2:0] == 3'd2 &&",
           "(journalStates[2:0] != 3'd0 &&"),
    'P6R': ('mkRetxStateManager', 1, '!replayLeased[reclaimCursor]', "1'b1"),
    'P3': ('mkE4Ordered', 23, "x__h10883 < dut_orderedQ_0$D_OUT[159:96]", "1'b0"),
    'P2': ('mkE4QpState', 38, "firstPsn__h11137 +", "firstPsn__h11137 + 24'd1 +"),
    'P5': ('mkE4SmallQueue3', 11, 'RDY_enq = dut_count != 2\'d3', 'RDY_enq = 1\'b1'),
    'P1': ('mkE4Decoder', 10, 'decodedOut_first = dut_decodedQ$D_OUT',
           'decodedOut_first = dut_decodedQ$D_OUT ^ {87\'d0, EN_decodedOut_deq}'),
}


def limit():
    resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))


def run(cmd, cwd, log, timeout=180):
    with (cwd / 'commands.txt').open('a') as out:
        print(subprocess.list2cmdline(list(map(str, cmd))), file=out)
    with (cwd / log).open('w') as out:
        subprocess.run(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                       timeout=timeout, check=True, preexec_fn=limit)
    return (cwd / log).read_text()


def sources():
    make = ('include shared/make/modules.mk\npaths:\n\t@printf "%s\\n" '
            '$(M0_DIR)/src $(M8_DIR)/src $(M9_DIR)/src $(SHARED_COMMON_BSV) '
            '$(SHARED_TX_BSV) $(SHARED_RX_BSV) $(RETX_GENERATED_BSV)\n')
    paths = subprocess.check_output(['make', '-s', '-f', '-', 'paths'], input=make, text=True, cwd=ROOT)
    return [HERE.parent / 'src', *map(Path, paths.splitlines())]


def build(dst):
    dst.mkdir(parents=True)
    search = sources()
    path = ':'.join(map(str, search)) + ':+'
    for number, top in [(0, 'Decoder'), (8, 'Ordered'), (9, 'SmallQueue3')]:
        src = HERE.parent / 'src' / ('E4M0Wrappers.bsv' if not number else f'E4M{number}Wrapper.bsv')
        run([BSC, '-u', '-show-schedule', '-verilog', '-p', path, '-bdir', dst,
             '-vdir', dst, '-info-dir', dst, '-g', 'mkE4' + top, src], dst, f'bsc{number}.log')
    run(['g++', '-O2', HERE / 'check_cnf.cpp', '-lz3', '-o', 'check_cnf'], dst, 'compile.log')
    run(['g++', '-O3', HERE / 'reduce.cpp', '-o', 'reduce'], dst, 'compile-reducer.log')
    fingerprint_build(dst)


def fingerprint_build(dst):
    freeze(dst, [file for p in sources() for file in sorted(p.glob('*.bsv'))] +
           [HERE / 'run.py', HERE / 'check_cnf.cpp', HERE / 'reduce.cpp', *sorted(dst.glob('*.v'))])


def freeze(dst, files):
    with (dst / 'input-sha256.txt').open('w') as out:
        for file in files:
            print(hashlib.sha256(file.read_bytes()).hexdigest(), ' ', os.path.relpath(file, dst), sep='', file=out)


def once(src, old, new):
    if src.count(old) != 1:
        raise ValueError(f'expected one occurrence of {old!r}')
    return src.replace(old, new)


def replay(dst, name, depth, log, files):
    # Yosys model rows, never constraint import messages. Compare each pre-edge
    # observation, including the final one, with four-state event simulation.
    rows = re.findall(r'^\s*(\d+)\s+\\(RST_N|stim|violation|reach)\s+\S+\s+\S+\s+([01]+)\s*$', log, re.M)
    values = {(int(t), key): bits for t, key, bits in rows}
    if len(values) != depth * 4 or values[depth, 'reach' if name == 'reach' else 'violation'] != '1':
        raise ValueError(f'missing or contradictory SAT model for {name}')
    width = len(values[1, 'stim'])
    with (dst / f'{name}-tb.v').open('w') as tb:
        print(f'module tb; reg CLK, RST_N; reg [{width-1}:0] stim; wire violation, reach;\n'
              'top m(CLK, RST_N, stim, violation, reach); initial begin CLK=0;', file=tb)
        for t in range(1, depth + 1):
            reset = int(t > 1 or depth == 1)
            if values[t, 'RST_N'] != str(reset):
                raise ValueError('reset schedule mismatch')
            print(f'RST_N={reset}; stim={width}\'b{values[t,"stim"]}; #5;\n'
                  f'$display("step={t} rst_n=%b violation=%b reach=%b", RST_N, violation, reach);\n'
                  f'if ({{violation,reach}} !== 2\'b{values[t,"violation"]}{values[t,"reach"]}) '
                  f'$fatal(1,"mismatch at step {t}"); CLK=1; #5; CLK=0;', file=tb)
        print('$display("REPLAY PASS"); $finish; end endmodule', file=tb)
    run(['iverilog', '-g2012', *DEFINES, '-DE4_TRACE', '-s', 'tb', '-o', name + '.vvp',
         name + '-tb.v', *files], dst, name + '-compile.log')
    result = run(['vvp', name + '.vvp'], dst, name + '-replay.log')
    if 'REPLAY PASS' not in result or 'Warning:' in result:
        raise ValueError('Icarus did not validate witness')
    (dst / (name + '.vvp')).unlink()


def manager_snapshot(dut, case):
    # Keep the complete generated combinational logic through the FF boundary.
    # No copied release/retirement equations. Unrelated cones must prune away:
    # an undriven live dependency will fail Yosys check -assert or Icarus replay.
    body, ff = dut.split('  // handling of inlined registers')
    if 'always@(posedge CLK)' not in ff:
        raise ValueError('missing manager clock boundary')
    if case == 'P6':
        width, size, observed = 448, 64, 'MUX_pendingRelease$write_1__VAL_2'
        if not re.search(r'WILL_FIRE_RL_doFeedback:\s+pendingRelease\$D_IN = ' + re.escape(observed), body):
            raise ValueError('wrong feedback mux')
        taps = ['{journalStates, pendingRelease, feedbackSacked, feedbackCumulative, feedbackMatches} = snapshot;']
    else:
        width, size, observed = 5184, 33, '{retireQ$ENQ, retireQ$D_IN}'
        body = once(body, '.FULL_N(retireQ$FULL_N)', '.FULL_N()')
        body += '  assign retireQ$FULL_N = snapshot[0];\n'
        taps = ['{qpsKeys_3, qpsKeys_2, qpsKeys_1, qpsKeys_0, journalStates, pendingRelease, replayLeased, '
                'journalValidMask, resetting, reclaimCursor, releasePhase, sentCommitReady, sentPending, '
                'completionPending, feedbackPhase, reservePhase, admissionPhase, snapshotPhase, scanning, '
                'retirePending} = snapshot[575:1];']
        for i in range(64):
            base = 576 + i*72
            taps.append(f"journalRows_{i} = {{4'd0, snapshot[{base+71}:{base+48}], 24'd0, "
                        f"snapshot[{base+47}:{base+32}], 74'd0, snapshot[{base+31}:{base}], 245'd0}};")
    body = once(body, 'RDY_debugAckQp);', 'RDY_debugAckQp, snapshot, observed);\n'
                f'  input [{width-1}:0] snapshot;\n  output [{size-1}:0] observed;')
    return body + f'  assign observed = {observed};\n  always @* begin\n    ' + '\n    '.join(taps) + '\n  end\nendmodule\n'


def check(dst, case, build_dir):
    top, depth, old, new = CASES[case]
    dst = dst / 'formal' / case / str(depth)
    dst.mkdir(parents=True)
    orig = build_dir / (top + '.v')
    dut = orig.read_text()
    if case in ('P6', 'P6R'):
        dut = manager_snapshot(dut, case)
    if case == 'P5':
        # Read-only port, not an unresolved cross-module Verilog reference.
        dut = once(dut, 'RDY_clear);', 'RDY_clear, occupancy);\n  output [1:0] occupancy;\n  assign occupancy = dut_count;')
    (dst / 'dut.v').write_text(dut)
    (dst / 'mutant.v').write_text(once(dut, old, new))
    shutil.copyfile(HERE / (case.lower() + '.v'), dst / 'harness.v')
    libs = [LIB / (lib + '.v') for lib in ['FIFO2', 'SizedFIFO'] if re.search(r'\b' + lib + r'\s+#', dut)]
    freeze(dst, [orig, dst / 'dut.v', dst / 'mutant.v', dst / 'harness.v', *libs])
    results = {}
    for name, target, expected in [('reach', 'reach', 'sat'), ('mutation', 'violation', 'sat'),
                                   ('proof', 'violation', 'unsat')]:
        files = ['mutant.v' if name == 'mutation' else 'dut.v', 'harness.v', *map(str, libs)]
        cnf = f'{name}.dimacs'
        cmd = (f'read_verilog {" ".join(DEFINES + files)}\n'
               'hierarchy -check -top top\nproc\nflatten\nopt\nmemory\nopt\n' +
               ('techmap; opt -full\n' if case in ('P2', 'P3') else '') +
               'check -noinit -assert\n' +
               f'sat -seq {depth} -set RST_N 1 ' + ('-set-at 1 RST_N 0 ' if depth > 1 else '') +
               f'-set-at {depth} {target} 1 -show RST_N -show stim -show violation -show reach '
               f'-dump_cnf {cnf} -dump_vcd {name}.vcd\n')
        (dst / f'{name}.ys').write_text(cmd)
        print(case, depth, name, flush=True)
        log = run(['yosys', '-Q', '-s', f'{name}.ys'], dst, name + '.log')
        status = re.findall(r'^SAT solving finished - (no model found\.|model found:)$', log, re.M)
        if len(status) != 1 or re.search(r'driver-driver|multiple conflicting|implicitly declared|has no driver', log):
            raise ValueError(f'unclean SAT run: {dst}/{name}.log')
        yosys = {'model found:': 'sat', 'no model found.': 'unsat'}[status[0]]
        verify = cnf
        if (dst / cnf).stat().st_size > 90_000_000:
            verify = name + '-reduced.dimacs'
            with (dst / cnf).open('rb') as inp, (dst / verify).open('wb') as out, \
                    (dst / (name + '-reduce.log')).open('w') as err:
                subprocess.run([build_dir / 'reduce'], stdin=inp, stdout=out, stderr=err,
                               check=True, timeout=180, preexec_fn=limit)
        z3 = run([build_dir / 'check_cnf', verify], dst, name + '-z3.log').strip()
        if yosys != expected or z3 != expected:
            raise ValueError(f'{case} {name}: expected {expected}, Yosys {yosys}, Z3 {z3}')
        if expected == 'sat':
            replay(dst, name, depth, log, files)
        with (dst / cnf).open('rb') as inp, gzip.open(dst / (cnf + '.gz'), 'wb', compresslevel=1) as out:
            shutil.copyfileobj(inp, out)
        (dst / cnf).unlink()
        results[name] = {'yosys': yosys, 'z3': z3, 'replayed': expected == 'sat'}
    result = dict(case=case, depth=depth, mutation=f'{old} -> {new}', checks=results)
    (dst / 'result.json').write_text(json.dumps(result, indent=2) + '\n')


def summarize(output):
    results = []
    for path in sorted(output.glob('formal/*/*/result.json')):
        root = path.parent
        subprocess.run(['sha256sum', '--quiet', '-c', 'input-sha256.txt'], check=True, cwd=root)
        entry = json.loads(path.read_text())
        for name, expected in [('proof', 'unsat'), ('mutation', 'sat'), ('reach', 'sat')]:
            marker = 'no model found.' if expected == 'unsat' else 'model found:'
            log = (root / (name + '.log')).read_text()
            if (re.findall(r'^SAT solving finished - (.*)$', log, re.M) != [marker]
                    or (root / (name + '-z3.log')).read_text().strip() != expected
                    or entry['checks'][name] != dict(yosys=expected, z3=expected, replayed=expected == 'sat')
                    or (expected == 'sat' and 'REPLAY PASS' not in (root / (name + '-replay.log')).read_text().splitlines())):
                raise ValueError(f'incomplete evidence: {root}/{name}')
        results.append(entry)
    if not results:
        raise ValueError('no completed checks')
    report = (HERE.parent / 'REPORT.md').read_text().split('## Historical SAT methodology quarantine')[0]
    (output / 'properties.md').write_text(report)
    (output / 'formal-summary.json').write_text(json.dumps(results, indent=2) + '\n')
    with (output / 'mutation-results.csv').open('w') as out:
        writer = csv.writer(out)
        writer.writerow(['case', 'depth', 'mutation', 'yosys', 'z3', 'replayed'])
        for r in results:
            m = r['checks']['mutation']
            writer.writerow([r['case'], r['depth'], r['mutation'], m['yosys'], m['z3'], m['replayed']])


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output', type=Path)
    ap.add_argument('cases', nargs='*', default=list(CASES))
    ap.add_argument('--audit-only', action='store_true')
    args = ap.parse_args()
    output = args.output.resolve()
    bdir = output / 'build'
    if not bdir.exists() and not args.audit_only:
        build(bdir)
    subprocess.run(['sha256sum', '--quiet', '-c', 'input-sha256.txt'], check=True, cwd=bdir)
    if not args.audit_only:
        for case in args.cases:
            check(output, case, bdir)
    summarize(output)
