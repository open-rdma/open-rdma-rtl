"""Create a saved expected-FAIL bad-connection evidence package.

This is a deliberately missing events artifact, not malformed event content.
The shared validator must reject it. No simulation is run.
"""
from __future__ import annotations
import json, shutil, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'shared/python'))
from openrdma_flow_tb.evidence import read_json, write_json
from openrdma_flow_tb.provenance import source_state

out=ROOT/'results/experiments/E1/negative-controls/bad-connection'
if out.exists() and any(out.iterdir()):
    raise SystemExit(f"Refusing to overwrite evidence: {out}")
(out/'logs').mkdir(parents=True)
source=source_state(ROOT)
write_json(out/'source-manifest.json',source)
write_json(out/'config.json',{
    'control':'bad-connection','expected':'FAIL','description':'manifest/artifact connection points to missing events.jsonl',
    'top':{'name':'synthetic-bad-connection'},'workload':{'messages':1,'payload_sizes':[64],'qps':1,'seeds':[0]},
    'measurement':{'warmup_messages':0,'measurement_messages':1,'drain_policy':'not-run'},
})
manifest={
    'schema_version':1,'run_id':out.name,'experiment_id':'E1','case_id':'bad-connection',
    'status':'RUNNING','created_utc':source_state(ROOT)['git_commit'] and __import__('openrdma_flow_tb.evidence',fromlist=['utc_now']).utc_now(),
    'evidence_class':'synthetic-negative-control',
    'source':{'git_commit':source['git_commit'],'git_dirty':bool(source['git_status']),
              'active_source_sha256':source['source_sha256'],'git_status':source['git_status']},
    'harness':{'sha256':'0'*64,'files':{}},'tools':{'synthetic':True},
    'top':{'name':'synthetic-bad-connection'},'parameters':{'expected_failure':True},
    'workload':{'messages':1,'payload_sizes':[64],'qps':1,'seeds':[0]},
    'measurement':{'warmup_messages':0,'measurement_messages':1,'drain_policy':'not-run'},
    'artifacts':[{'path':'events.jsonl','sha256':'0'*64,'bytes':0}],
    'checker':{'version':'openrdma-evidence-1','result':'NOT_RUN'},
    'limitations':['Synthetic negative control; no RTL was run and no malformed event is used.'],
}
write_json(out/'manifest.json',manifest)
cmd=[sys.executable,str(ROOT/'shared/tools/experiment.py'),'validate','--run',str(out)]
result=subprocess.run(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
(out/'logs/validator.log').write_text(result.stdout)
(out/'exit-code.txt').write_text(str(result.returncode)+'\n')
validation=json.loads(result.stdout)
write_json(out/'negative-control-result.json',{
    'control':'bad-connection','expected':'FAIL','validator_exit_code':result.returncode,
    'validator_status':validation.get('status'),'errors':validation.get('errors'),
    'passed_negative_control':result.returncode!=0 and validation.get('status')=='FAIL'
        and any('missing events.jsonl' in e for e in validation.get('errors',[])),
    'scope':'missing artifact connection only; not a network/RTL connection test',
})
if result.returncode==0 or validation.get('status')!='FAIL':
    raise SystemExit('negative control did not fail closed')
print(json.dumps({'control':'bad-connection','expected':'FAIL','actual':validation.get('status'),
                  'exit_code':result.returncode,'errors':validation.get('errors')},indent=2))
