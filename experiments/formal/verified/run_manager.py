"""Check seeded M9 retire transitions; never SAT-unroll the unspecialized manager."""
import argparse
import gzip
import json
import re
import shutil
from pathlib import Path
from run import BSC, DEFINES, HERE, LIB, freeze, once, run, sources

TOP = 'mkRetxStateManager'
DEPTH = 9
PORTS = '''RDY_debugAckQp, lease_seed, m_issue, m_pending, m_handle, m_live, m_lease,
                       m_consume, m_data, m_changed);
  input lease_seed;
  output m_issue, m_pending, m_consume, m_changed;
  output [31:0] m_handle, m_data;
  output [63:0] m_live, m_lease;'''
TAPS = '''
  assign m_issue = retireQ$ENQ;
  assign m_pending = retirePending;
  assign m_handle = retiringHandle;
  assign m_live = journalValidMask;
  assign m_lease = replayLeased;
  assign m_consume = retiredQ$DEQ;
  assign m_data = retiredQ$D_OUT;
'''


def instrument(source):
    pins = re.findall(r'^  input +(?:\[(\d+) : 0\] )?(\w+);', source, re.M)
    harness = (HERE / 'manager.v').read_text()
    idle = [f".{name}({int(msb or 0)+1}'d0)" for msb, name in pins if f'.{name}(' not in harness]
    harness = once(harness, '// IDLE_PORTS', ',\n    '.join(idle))
    head, tail = source.split('  // handling of inlined registers')
    ff = tail.split('  // synopsys translate_off')[0].rstrip()
    head = once(head, 'RDY_debugAckQp);', PORTS)
    # Change the seed only. Preserve all generated non-reset transitions and
    # instantiate the actual BSC FIFO modules (also in the independent replay).
    ff = once(ff, "journalValidMask <= `BSV_ASSIGNMENT_DELAY 64'd0;",
              "journalValidMask <= `BSV_ASSIGNMENT_DELAY 64'd1;")
    ff = once(ff, "replayLeased <= `BSV_ASSIGNMENT_DELAY 64'd0;",
              "replayLeased <= `BSV_ASSIGNMENT_DELAY {63'd0,lease_seed};")
    gen = re.search(r"1664'h[0-9a-fA-F]+", ff)[0]
    ff = once(ff, gen, gen[:-1] + '2')
    if not ff.endswith('  end'):
        raise ValueError('unknown FF block')
    ff = ff[:-5] + '''    if (!RST_N) begin
      journalRows_0 <= {4'd12,138'd0,32'h40,245'd0};
      journalStates <= 192'd4;
    end
  end
'''
    replay = head + TAPS + '  assign m_changed = 0;\n' + ff + 'endmodule\n'
    # Substitute *only* reset-stable FF fanout, but keep the original FF writes
    # in shadow registers. Every sample checks equality. At the first possible
    # divergence the shadow transition is identical to the uncut transition.
    reset = ff.split('    else')[0]
    stable = dict(re.findall(r"(\w+) <= `BSV_ASSIGNMENT_DELAY\s+(\d+'[dh][0-9a-fA-F]+);", reset))
    for name in ['ownershipCheckReady', 'recordReclaimCursor', 'reclaimCursor', 'retirePending', 'journalValidMask']:
        stable.pop(name)
    stable['journalStates'] = "192'd4"
    stable['journalRows_0'] = "{4'd12,138'd0,32'h40,245'd0}"
    checks = []
    for name, value in stable.items():
        decl = re.search(r'^  reg (\[\d+ : 0\] )?' + name + ';', head, re.M)
        width = decl[1] or ''
        head = once(head, decl[0], f'  reg {width}shadow_{name};\n  wire {width}{name} = {value};')
        ff = re.sub(r'\b' + name + ' <=', f'shadow_{name} <=', ff)
        checks.append(f'(shadow_{name} != {name})')
    specialized = head + TAPS + '  assign m_changed = ' + ' ||\n    '.join(checks) + ';\n' + ff + 'endmodule\n'
    return harness, replay, specialized, stable


def build(output):
    b = output / 'build'
    if not b.exists():
        b.mkdir(parents=True)
        _, _, _, m9, common, _, _, retx = sources()
        run([BSC, '-u', '-show-schedule', '-verilog', '-p', f'{m9}:{common}:{retx}:+',
             '-bdir', b, '-vdir', b, '-info-dir', b, '-g', TOP, m9 / 'RetxStateManager.bsv'],
            b, 'bsc.log', timeout=100)
    run(['g++', '-O2', HERE / 'check_cnf.cpp', '-lz3', '-o', 'check_cnf'], b, 'compile.log', timeout=20)
    source = b / (TOP + '.v')
    h, replay, specialized, stable = instrument(source.read_text())
    (b / 'harness.v').write_text(h)
    (b / 'seeded.v').write_text(replay)
    (b / 'specialized.v').write_text(specialized)
    (b / 'checked-constants.json').write_text(json.dumps(stable, indent=2) + '\n')
    libs = [LIB / 'FIFO2.v', LIB / 'SizedFIFO.v']
    freeze(b, [source, b / 'harness.v', b / 'seeded.v', b / 'specialized.v', *libs,
               HERE / 'run_manager.py', HERE / 'manager.v', HERE / 'run.py', HERE / 'check_cnf.cpp'])
    cmd = ('read_verilog ' + ' '.join([*DEFINES, 'specialized.v', 'harness.v', *map(str, libs)]) +
           '\nhierarchy -check -top top\nproc\nflatten\nopt_clean -purge\nopt\nmemory\nopt\n'
           'opt_clean -purge\ncheck -noinit -assert\nstat\nwrite_json specialized.json\nwrite_ilang specialized.il\n')
    (b / 'prepare.ys').write_text(cmd)
    run(['yosys', '-Q', '-s', 'prepare.ys'], b, 'prepare.log', timeout=110)
    cells = json.loads((b / 'specialized.json').read_text())['modules']['top']['cells']
    bits = sum(len(c['connections']['Q']) for c in cells.values() if c['type'] == '$dff')
    print('specialized cells:', len(cells), 'FF bits:', bits, flush=True)
    if len(cells) > 2200 or bits > 15000:
        raise ValueError('specialized state too large; refusing SAT')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output', type=Path)
    args = ap.parse_args()
    build(args.output.resolve())
