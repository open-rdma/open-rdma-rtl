"""One registered M0-M11 OOC attempt. Only a checked five-corner fit can pass."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from xml.etree import ElementTree

from cocotb_tools.runner import get_runner
from gpu_validation import verify_gpu
from offline_runner import FLOW_ROOT, TREE_ROOT, NS3_ROOT, build_network
from openrdma_flow_tb.provenance import source_state
from retx_runner import harness_state
from retx_validation import CASES

HERE = Path(__file__).resolve().parent
TX = FLOW_ROOT / 'integrations/tx/tools'
TIMING = runpy.run_path(str(TX / 'timing_iteration.py'))
CORE = 'mkFullChainBenchmark'
TOP = 'full_chain_ooc'
REV = 'full_chain_200mhz'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    with path.open('x') as out:
        json.dump(obj, out, indent=2, sort_keys=True)
        out.write('\n')


def inputs():
    state = source_state(FLOW_ROOT)
    files = {FLOW_ROOT / p: h for p, h in state['files'].items()
             if not p.startswith(('experiment-design/', 'experiments/'))}
    files.update({TREE_ROOT / p: h for p, h in harness_state().items()})
    for path in [*HERE.glob('*'), TX.parent / 'quartus/tx_core_400mhz.sdc']:
        if path.is_file():
            files[path] = sha(path)
    return files


def run_step(dest, name, *cmd, allowed=(0,)):
    print('STEP', name, flush=True)
    save(dest / (name + '-command.json'), list(map(str, cmd)))
    with (dest / (name + '.log')).open('x') as log:
        rc = subprocess.run(cmd, cwd=dest, stdout=log, stderr=subprocess.STDOUT).returncode
    if rc not in allowed:
        raise RuntimeError(f'{name} failed ({rc}); see {log.name}')


def check_schedule(schedule):
    # The DUT arbitrates the four M0 table ports and each RX lane's
    # payload/completion methods. No external EN may block forwarding.
    rules = re.findall(r'Rule: (boundary_\w+_forward(?:Input|Output))\n.*?'
                       r'Blocking rules: (\(none\)|\w+(?:,\s*\w+)*)', schedule, re.S)
    allowed = {}
    for suffix in ('ReqPipeIn_forwardInput', 'RespPipeOut_forwardOutput'):
        ports = [f'boundary_{table}Cfg{suffix}' for table in ('slot', 'qp', 'mr', 'pgt')]
        for i, name in enumerate(ports):
            allowed[name] = set(ports[:i])
    for i in range(4):
        allowed[f'boundary_rxDmaCompletion{i}_forwardInput'] = {f'boundary_rxDmaPayload{i}_forwardOutput'}
    if len(rules) != 52 or len(dict(rules)) != 52:
        raise RuntimeError('Boundary interface changed')
    for name, blocked in rules:
        blockers = set() if blocked == '(none)' else set(re.split(r',\s*', blocked))
        if not blockers <= allowed.get(name, set()):
            raise RuntimeError(f'Unexpected scheduling conflict: {name}: {blocked}')


def export(dest):
    vdir = dest / 'verilog'
    run_step(dest, 'bsc', 'make', '-C', TREE_ROOT / 'rtl', 'verilog', f'TOP={CORE}',
             f'TOP_FILE={HERE}/FullChainBenchmark.bsv', f'BUILD_DIR={dest}',
             f'PYTHON={sys.executable}', 'BSC_FLAGS=-u -elab -check-assert -show-schedule '
             '-warn-action-shadowing -warn-method-urgency')
    schedule = (vdir / (CORE + '.sched')).read_text()
    check_schedule(schedule)
    tools = TIMING['module_dirs']()[1] / 'tools'
    lib = runpy.run_path(str(tools / 'export_quartus_rtl.py'))
    bsc = lib['executable_path'](os.environ['BSC'])
    sources = lib['collect_sources'](bsc, tools / 'listVlogFiles.tcl', vdir, vdir, CORE)
    rtl = dest / 'rtl'
    rtl.mkdir()
    for path in set(sources):
        if (rtl / path.name).exists():
            raise RuntimeError(f'Ambiguous dependency: {path}')
        shutil.copyfile(path, rtl / path.name)
    required = {CORE, 'mkTestGpuNs3Retx', 'mkTestNs3Retx', 'mkTxMvp', 'mkDmaEngine',
                'mkDmaPayloadCompactor', 'mkPacketAssemblyEngine', 'mkE2eTop', 'mkRxTop',
                'mkRxDmaLane', 'mkRetxTop', 'mkRetxStateManager', 'mkRetxReportEngine',
                'mkRetxRetryEngine'}
    if not required <= {p.stem for p in rtl.glob('*.v')}:
        raise RuntimeError('Incomplete full-chain dependency closure')
    wrapper = runpy.run_path(str(TX / 'export_quartus.py'))['reset_wrapper']
    (rtl / (TOP + '.v')).write_text(wrapper((rtl / (CORE + '.v')).read_text(), CORE, TOP))
    files = sorted(rtl.glob('*.v'))
    (dest / 'chain.qip').write_text(''.join(
        f'set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {p.name}]\n'
        for p in files))
    return files


def functional(dest, files):
    net = dest / 'online-txrx'
    build_network(source=NS3_ROOT / 'online-txrx.cc', output=net)
    sim = get_runner('verilator')
    sim.build(sources=files, hdl_toplevel=TOP, build_dir=dest / 'sim', always=True,
              build_args=['--Wno-fatal', '--timing', '-CFLAGS', '-O0'],
              timescale=('1ns', '1ps'), log_file=dest / 'verilator.log')
    env = dict(os.environ, RETX_RESULTS=str(dest), RETX_NETWORK_BINARY=str(net))
    sim.test(test_module='gpu_cosim', hdl_toplevel=TOP, build_dir=dest / 'sim',
             test_dir=dest, results_xml='results.xml', seed=1234, extra_env=env,
             log_file=dest / 'simulation.log')
    TIMING['verify_xml'](dest / 'results.xml', 3)
    cases = ElementTree.parse(dest / 'results.xml').findall('.//testcase')
    if {case.get('name') for case in cases} != set(CASES):
        raise RuntimeError('Missing a live GPU control')
    validation = verify_gpu(dest)
    save(dest / 'validation.json', validation)
    if validation['status'] != 'PASS':
        raise RuntimeError('Independent live GPU validation failed')


def fit(dest, seed):
    project = dest / 'project'
    (dest / 'clock.sdc').write_text(TIMING['timing_sdc'](200))
    run_step(dest, 'compile', 'quartus_sh', '-t', HERE / 'project.tcl', dest, str(seed))
    run_step(dest, 'sta', 'quartus_sta', '-t', TX / 'report_timing.tcl', project / REV,
             '200', 'fullchain', allowed=(0, 2))
    result = TIMING['inspect_reports'](project, 200, fullchain=True)
    if len(result['paths']) != 40 or len({p['condition'] for p in result['paths']}) != 5:
        raise RuntimeError('Expected five distinct Agilex operating conditions')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int, choices=(1, 2), default=1)
    parser.add_argument('--compile', action='store_true')
    args = parser.parse_args()
    base = FLOW_ROOT / 'integrations/e2e/build/timing-iterations'
    base.mkdir(parents=True, exist_ok=True)
    tx_lock = (TX.parent / 'build/.timing-iteration.lock')
    tx_lock.parent.mkdir(exist_ok=True)
    tx_guard = tx_lock.open('a')
    fcntl.flock(tx_guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
    lock = (base.parent / '.timing-iteration.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    now = datetime.now(timezone.utc)
    dest = Path(tempfile.mkdtemp(dir=base, prefix=now.strftime('%Y%m%dT%H%M%SZ-')))
    print('ITERATION_DIR', dest, flush=True)
    result = dict(state='flow_failed', passed=False, target_mhz=200, seed=args.seed,
                  period_ns=5.0, model_clock_ns=2, top=TOP, run_id=dest.name,
                  scope='Registered M0-M11 OOC; external network, CPU and DMA models; not board signoff')
    try:
        before = inputs()
        save(dest / 'source_hashes.json', {str(p): h for p, h in before.items()})
        for p, digest in before.items():
            root = FLOW_ROOT if p.is_relative_to(FLOW_ROOT) else TREE_ROOT
            target = dest / 'source' / root.name / p.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, target)
            if sha(target) != digest:
                raise RuntimeError(f'Source changed: {p}')
        files = export(dest)
        hashes = {f.name: sha(f) for f in [*files, dest / 'chain.qip']}
        save(dest / 'rtl-manifest.json', hashes)
        functional(dest, files)
        result['functional'] = 'PASS'
        if args.compile:
            if before != inputs() or any(sha(f) != hashes[f.name] for f in [*files, dest / 'chain.qip']):
                raise RuntimeError('Inputs changed before fit')
            timing = fit(dest, args.seed)
        if before != inputs() or any(sha(f) != hashes[f.name] for f in [*files, dest / 'chain.qip']):
            raise RuntimeError('Inputs changed during iteration')
        if not args.compile:
            result.update(state='functional_only', timing='NOT_RUN')
            return 0
        result.update(timing, state='passed' if timing['passed'] else 'timing_failed')
        return 0 if result['passed'] else 2
    except BaseException as error:
        result.update(error=str(error))
        raise
    finally:
        save(dest / 'result.json', result)
        print(result['state'], dest, flush=True)


if __name__ == '__main__':
    sys.exit(main())
