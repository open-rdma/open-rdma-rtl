"""Create controlled QPFs from the exact simulated RTL, then run serially.

A point is comparable only with other points on the same axis. The journal
point changes the per-QP PSN window and the implemented metadata rows together.
"""
import argparse
import fcntl
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from check_scaling import check as check_cap
from export_tx import write_registered_bundle
from inspect_reports import inspect
from seed_matrix import OUT, QUARTUS, SDC, TOOLS, command, require, save, sha

BSC_LIB = Path.home()/'.local/opt/bsc-2025.01.1/lib/Verilog'
AXES = {'slot': ['register','bram'], 'journal': ['w8','w16'], 'dma': [1,2,4,8], 'qp':[1,2,4]}


def read(path):
    return json.loads(path.read_text())


def qualified(axis, value):
    if axis in ('slot','journal'):
        run = OUT.parent/'E3-scaling'/f'{value}-20261226-r{1 if axis=="slot" else 2}'
        return run, read(run/'config.json')['top'], [check_cap(run)]
    evidence=[]
    for seed in [7,1]:
        name = f'qp-q{value}-seed{seed}-r2' if axis=='qp' else f'dma-n{value}-seed{seed}-r3'
        run = OUT.parent/'E3-functional-20261226'/name
        cmd = [sys.executable, TOOLS/('check_qp_m3_scan.py' if axis=='qp' else 'check_dma_scan.py'), '--run-dir',run]
        if axis=='qp':
            cmd += ['--kind','qp']
        result=json.loads(subprocess.check_output(cmd,text=True))
        require(result['status']=='PASS' and not result['errors'] and result.get('outstanding',result.get('value'))==value, name)
        evidence.append(dict(result, manifest_sha256=sha(run/'manifest.json')))
    return run, 'mkTxTop' if axis=='qp' else 'mkDmaEngine', evidence


def bundle_for(axis, value, dest):
    run,top,evidence=qualified(axis,value)
    # Use the actual generated modules from the tested run. BSC emits some
    # unused siblings too; walk instances starting only at the selected DUT.
    inputs=read(run/'manifest.json')['artifacts']
    files={}
    pending=[top]
    while pending:
        name=pending.pop()+'.v'
        if name in files:
            continue
        rtl=run/'rtl'/name
        if rtl.is_file():
            require(sha(rtl)==inputs['rtl/'+name], name)
            pending.extend(re.findall(r'^  ((?:mk|[A-Z])\w+) (?:#\(|\w+\()',rtl.read_text(),re.M))
        else:
            rtl=BSC_LIB/name
            require(rtl.is_file(),name)
        files[name]=rtl
    ports,names=write_registered_bundle(files,top,dest)
    manifest=dict(axis=axis,value=value,top='e3_tx_benchmark',dut=top,scope='registered OOC',
                  functional=evidence,rtl={n:sha(dest/'rtl'/n) for n in names},qip=sha(dest/'tx.qip'))
    save(dest/'manifest.json',manifest)
    with (dest/'lint.log').open('x') as f:
        subprocess.run([str(Path.home()/'.local/opt/rdma-sim/bin/verilator'),'--lint-only','--timing','--Wno-fatal',
            '--top-module','e3_tx_benchmark',*[dest/'rtl'/n for n in names]],stdout=f,stderr=subprocess.STDOUT,check=True)
    return ports


def prepare(dest):
    dest.mkdir(parents=True)
    shutil.copyfile(SDC,dest/'clock.sdc')
    # Unlike M0-M3, a 16-entry slot service need not have 1000 core FFs.
    sta=(TOOLS/'report_all_corners.tcl').read_text()
    require(sta.count('[get_collection_size $core] < 1000')==1, 'STA template')
    (dest/'module_corners.tcl').write_text(sta.replace('[get_collection_size $core] < 1000','[get_collection_size $core] < 1'))
    tasks=[]
    for axis, values in AXES.items():
        interface=None
        for value in values:
            point=dest/f'{axis}_{value}'
            bundle=point/'bundle'
            ports=bundle_for(axis,value,bundle)
            require(interface is None or interface==ports,'interface mismatch on '+axis)
            interface=ports
            for seed in [1,2]:
                name=f'e3_{axis}_{value}_s{seed}'
                project=point/name
                command(point/name, 'create', '2m',QUARTUS/'quartus_sh','-t',TOOLS/'create_project.tcl',
                        bundle,project,'Agilex 7','AGIB027R29A1E2VC','400',str(seed),name)
                qsf=project/(name+'.qsf')
                require((project/(name+'.qpf')).is_file() and f'-name SEED {seed}\n' in qsf.read_text(), name)
                tasks.append(dict(name=name,point=point.name,axis=axis,value=value,seed=seed,
                                  qsf=sha(qsf),qpf=sha(project/(name+'.qpf')),bundle=sha(bundle/'manifest.json')))
    save(dest/'plan.json',dict(sdc=sha(SDC),reports=sha(dest/'module_corners.tcl'),tasks=tasks))
    print('QPFs prepared, no fit implied:',len(tasks))


def execute(dest):
    plan=read(dest/'plan.json')
    require(plan['sdc']==sha(SDC)==sha(dest/'clock.sdc') and plan['reports']==sha(dest/'module_corners.tcl'),'clock or STA drift')
    with (OUT/'logs/seed-matrix.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for task in plan['tasks']:
            point=dest/task['point']
            name=task['name']
            project=point/name
            bundle=point/'bundle'
            summary=point/(name+'-result.json')
            if summary.exists():
                saved=read(summary)
                require(saved['task']==task and all(sha(project/k)==v for k,v in saved['reports'].items()),'saved report drift')
                continue
            require(shutil.disk_usage(dest).free > 30*1024**3,'insufficient disk space')
            require(subprocess.run(['pgrep','-x','quartus_sh|quartus_fit|quartus_syn|quartus_sta'],stdout=subprocess.DEVNULL).returncode==1,'Quartus busy')
            require(task['qsf']==sha(project/(name+'.qsf')) and task['qpf']==sha(project/(name+'.qpf')),'project drift')
            require(task['bundle']==sha(bundle/'manifest.json'),'bundle drift')
            m=read(bundle/'manifest.json')
            require(m['qip']==sha(bundle/'tx.qip') and all(sha(bundle/'rtl'/n)==v for n,v in m['rtl'].items()),'RTL drift')
            command(project,'compile','2h',QUARTUS/'quartus_sh','--flow','compile',project/name,'-c',project/(name+'.qpf'))
            require('Fitter Status : Successful' in (project/'output_files'/(name+'.fit.summary')).read_text(),'missing fit')
            command(project,'sta','25m',QUARTUS/'quartus_sta','-t',dest/'module_corners.tcl',project/name,project/'timing_reports',name)
            result=inspect(project,name)
            timing=result['timing']
            require(len(timing['corners'])==5 and len(timing['paths'])==len(timing['path_set_tns'])==40 and
                    all(c.get('min_pulse_slack_ns') is not None and c.get('fmax_clock')=='e3_clk' for c in timing['corners']), 'incomplete STA')
            reports={str(p.relative_to(project)):sha(p) for sub in ['output_files','timing_reports'] for p in (project/sub).iterdir() if p.is_file()}
            result.update(scope=m['dut']+' registered OOC, compare within axis only',reports=reports,task=task)
            save(summary,result)
            print(name,timing['worst_setup_slack_ns'],timing['lowest_fmax_mhz'],flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare','execute'])
    parser.add_argument('tag')
    args=parser.parse_args()
    require(re.fullmatch('[a-z0-9-]+',args.tag),'bad tag')
    (prepare if args.action=='prepare' else execute)(OUT/'scaling'/args.tag)
