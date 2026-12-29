"""Build isolated BSC capacity variants and retain per-point evidence."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from cocotb_tools.runner import get_runner
from openrdma_flow_tb.sim.runner import bsc_verilog_library, PRIMITIVES, validate_results
from openrdma_flow_tb.provenance import source_state

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]


def journal_variant(text):
    # Keep all ABI indices and record storage unchanged. Unimplemented rows
    # read as invalid and are permanently excluded by the allocator mask.
    changes=[('d != 0 && d <= 16;', 'd != 0 && d <= 8;'),
        ('span > 16 ? 16 : span;', 'span > 8 ? 8 : span;'),
        ('Vector#(64, Reg#(Jnl)) journalRows','Vector#(32, Reg#(Jnl)) journalRows'),
        ('let journalStorage = readVReg(journalRows);',
         'Vector#(64, Jnl) journalStorage = replicate(unpack(0));\n    for (Integer k = 0; k < 32; k = k + 1) journalStorage[k] = journalRows[k];'),
        ('rule commitJournalMetadata;\n        for (Integer i = 0; i < 64;',
         'rule commitJournalMetadata;\n        for (Integer i = 0; i < 32;'),
        ('journalExhausted <- mkReg(0);',"journalExhausted <- mkReg(64'hFFFFFFFF00000000);"),
        ('4 QP x 16 PSN window, 64 records, 64 packet journals.', '4 QP x 8 PSN window, 64 records, 32 packet journals.')]
    for old,new in changes:
        if text.count(old)!=1:
            raise ValueError('unexpected source: '+old)
        text=text.replace(old,new)
    return text


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def inputs():
    return {name:h for name,h in source_state(ROOT)['files'].items() if name.startswith('experiments/implementation/scaling/') or not name.startswith(('experiments/','experiment-design/'))}


def simulate(point,run):
    manager,paths=subprocess.check_output(['make','-s','-C',HERE,'paths'],text=True).strip().splitlines()
    w={'register':0,'bram':0,'w8':8,'w16':16}[point]
    top={'register':'mkSlotRegisters','bram':'mkSlotRam'}.get(point,'mkRetxStateManager')
    rtl=run/'rtl'
    rtl.mkdir(parents=True)
    src=HERE/'SlotMapping.bsv'
    if w:
        src=Path(manager)
        if w==8:
            src=run/'RetxStateManager.bsv'
            src.write_text(journal_variant(Path(manager).read_text()))
    state=inputs()
    config=dict(point=point,top=top,window=w,journal_rows=4*w,source=sha(src),files=state,seed=771)
    (run/'config.json').write_text(json.dumps(config,indent=2))
    with (run/'bsc.log').open('x') as log:
        subprocess.run([os.environ['BSC'],'-u','-verilog','-check-assert','-p',str(src.parent)+':'+paths,
            '-bdir',rtl,'-vdir',rtl,'-info-dir',rtl,'-g',top,src],stdout=log,stderr=subprocess.STDOUT,check=True)
    library=bsc_verilog_library()
    sources=[library/n for n in PRIMITIVES if (library/n).exists()]+sorted(rtl.glob('*.v'))
    runner=get_runner('verilator')
    runner.build(sources=sources,build_dir=run/'build',hdl_toplevel=top,always=True,
                 timescale=('1ns','1ps'),build_args=['--Wno-fatal','--timing'],log_file=run/'build.log')
    runner.test(test_module='scan_tb',hdl_toplevel=top,build_dir=run/'build',test_dir=run,seed=771,
                extra_env=dict(os.environ,WINDOW=str(w),RETX_TYPES=str(ROOT/'shared/generated/retx/bsv/RetxTypes.bsv')),
                log_file=run/'simulation.log',results_xml='results.xml')
    validate_results(run/'results.xml','long')
    if inputs()!=state:
        raise ValueError('source drift')
    manifest=dict(status='COMPLETED',scope='module functional only',run_id=run.name,artifacts={
        str(p.relative_to(run)):sha(p) for p in [*run.iterdir(),*rtl.glob('*.v'),run/'build'/top] if p.is_file()})
    (run/'manifest.json').write_text(json.dumps(manifest,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point',choices=['register','bram','w8','w16'])
    parser.add_argument('tag')
    args=parser.parse_args()
    if not args.tag.replace('-','').isalnum():
        parser.error('invalid tag')
    subprocess.run(['make','-C',ROOT,'preflight','PYTHON='+sys.executable],check=True)
    simulate(args.point,ROOT/'results/experiments/E3-scaling'/(args.point+'-'+args.tag))
