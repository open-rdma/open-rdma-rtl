#!/usr/bin/env python3
"""Run one create-only reset/replay experiment from the repository root."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from cocotb_tools.runner import get_runner
from openrdma_flow_tb.provenance import source_state
from openrdma_flow_tb.sim.runner import PRIMITIVES, bsc_verilog_library, validate_results

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOP = 'mkLifecycle'


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def dependencies():
    return {k:v for k,v in source_state(ROOT)['files'].items() if not k.startswith(('experiment-design/', 'experiments/')) or k.startswith('experiments/lifecycle/')}


def execute(run_id):
    if Path(run_id).name != run_id:
        raise ValueError(run_id)
    dest = ROOT/'results/experiments/E2'/run_id
    dest.mkdir(parents=True)
    before = dependencies()
    for name in before:
        target = dest/'snapshot'/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/name,target)
        if digest(target)!=before[name]:
            raise ValueError(name)
    state = source_state(ROOT)
    manifest = dict(run_id=run_id,experiment_id='E2',case_id='reset_lease_retirement',top=TOP,
        evidence_level='RTL-only',created_utc=datetime.now(timezone.utc).isoformat(),model_clock_period_ns=2,
        seed=1234,epochs=4,git_commit=state['git_commit'],git_dirty=bool(state['git_status']),
        files=before,scope='M9-M11 + replay store, not M3, transport or network',status='RUNNING')
    (dest/'start.json').write_text(json.dumps(manifest,indent=2))
    try:
        with (dest/'bsc.log').open('x') as f:
            subprocess.run(['make','-C',HERE,'verilog',f'BUILD_DIR={dest}',f'PYTHON={sys.executable}',
                            'BSC='+os.environ['BSC']],stdout=f,stderr=subprocess.STDOUT,check=True)
        runner=get_runner('verilator')
        lib=bsc_verilog_library()
        sources=[lib/n for n in PRIMITIVES if (lib/n).exists()]+sorted((dest/'verilog').glob('*.v'))
        runner.build(sources=sources,hdl_toplevel=TOP,build_args=['--Wno-fatal','--timing'],
                     build_dir=dest/'build',timescale=('1ns','1ps'),log_file=dest/'build.log')
        runner.test(test_module='probe',hdl_toplevel=TOP,build_dir=dest/'build',test_dir=dest,
                    extra_env=dict(os.environ, LEDGER=str(dest/'events.jsonl'),
                                   RETX_GENERATED_DIR=str(ROOT/'shared/generated/retx')),
                    results_xml='results.xml',seed=1234,log_file=dest/'simulation.log')
        validate_results(dest/'results.xml','long')
        if dependencies()!=before:
            raise RuntimeError('dependency drift')
        manifest['status']='COMPLETED'
    except BaseException:
        manifest['status']='FAILED'
        raise
    finally:
        manifest['artifacts']={str(p.relative_to(dest)):digest(p) for p in [*dest.iterdir(),*(dest/'verilog').glob('*.v'),dest/'build'/TOP] if p.is_file()}
        (dest/'manifest.json').write_text(json.dumps(manifest,indent=2))
    subprocess.run([sys.executable,HERE/'check.py',dest,'--save'],check=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id')
    execute(parser.parse_args().run_id)
