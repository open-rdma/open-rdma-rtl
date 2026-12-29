#!/usr/bin/env python3
"""Independently verify saved clean-successor evidence and update only the summary."""
import datetime,hashlib,json,pathlib,re
ROOT=pathlib.Path(__file__).resolve().parents[3]
BASE=ROOT/'results/experiments/E4/integrity-reaudit'
SUMMARY=ROOT/'results/experiments/E4/formal-summary.json'
rows=[]
for pid,depth in [('P1H',20),('P3G',40)]:
 d=BASE/'successors'/pid/str(depth); log=(d/'proof.log').read_text(errors='replace')
 hv=(d/'harness.v').read_text()
 hashes=[]
 for line in (d/'input-sha256.txt').read_text().splitlines():
  expected,name=line.split(None,1); p=pathlib.Path(name);p=p if p.is_absolute() else ROOT/p
  actual=hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
  hashes.append({'file':name,'recorded_sha256':expected,'actual_sha256':actual,'match':actual==expected})
 regs={}
 for n in re.findall(r"Creating register for signal `\\([^'\\]+)' using process",log):
  regs[n]=regs.get(n,0)+1
 dup={n:c for n,c in regs.items() if c>1}
 conflicts=re.findall(r'Warning: Driver-driver conflict',log)
 promoted=re.findall(r'Promoting init spec',log)
 raw='SUCCESS' if 'SAT proof finished - no model found: SUCCESS!' in log else 'OTHER'
 accepted=(raw=='SUCCESS' and not dup and not conflicts and not promoted and all(x['match'] for x in hashes) and len(re.findall(r'\bassert\s*\(',hv))>0 and (d/'process-status.txt').read_text().strip()=='exit_code=0')
 rows.append({'property':pid,'depth':depth,'raw_sat_status':raw,'accepted':accepted,'scope':'doorbell accepted/delivered conservation and no unsolicited output; bounded scoreboard capacity; no liveness/non-vacuity claim' if pid=='P1H' else 'ordered request/credit visibility only after DMA ACK watermark; no liveness/wrap claim','proof_log':str((d/'proof.log').relative_to(ROOT)),'proof_log_sha256':hashlib.sha256((d/'proof.log').read_bytes()).hexdigest(),'harness_sha256':hashlib.sha256((d/'harness.v').read_bytes()).hexdigest(),'input_hashes':hashes,'duplicate_registers':dup,'driver_driver_conflict_count':len(conflicts),'promoted_initialization_count':len(promoted),'assertion_count':len(re.findall(r'\bassert\s*\(',hv))})
s=json.loads(SUMMARY.read_text())
s['accepted_proof_count']=6+sum(r['accepted'] for r in rows)
s['accepted_proofs']=['P2S','P4','P2CS','P6','P1F','P2F']+[r['property'] for r in rows if r['accepted']]
s['integrity_clean_successors']=rows
s['proof_integrity_reaudit'].update({'clean_count':s['accepted_proof_count'],'successor_audit_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'successor_acceptance':'Only raw SUCCESS artifacts with matching input hashes, nonempty assertions, exactly one register driver, no driver conflicts, and no promoted initializations are accepted. P1H/P3G do not add liveness, wrap/reuse, or complete accepted+delivered non-vacuity.'})
for r in s['properties']:
 if r['property'] in {'P1S','P3S'}:
  r['raw_sat_status']=r['status'];r['status']='RAW_SUCCESS_QUARANTINED';r['acceptance_status']='SUPERSEDED_BY_INTEGRITY_REAUDIT'
for r in s['new_successors']:
 if r['property'] in {'P1G','P3F'}:
  r['raw_sat_status']=r['status'];r['status']='RAW_SUCCESS_QUARANTINED';r['acceptance_status']='SUPERSEDED_BY_INTEGRITY_REAUDIT'
s['supported_claims']=[r['name'] for r in s['properties'] if r['property'] not in {'P1S','P3S'}]+['doorbell accepted/delivered conservation and no unsolicited output (P1H)','ordered request/credit visibility only after DMA ACK watermark (P3G)']
SUMMARY.write_text(json.dumps(s,indent=2)+'\n')
out={'audited_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rows':rows,'accepted_clean_count':s['accepted_proof_count']}
(BASE/'successor-independent-audit.json').write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps({'accepted_clean_count':s['accepted_proof_count'],'successors':[(r['property'],r['accepted']) for r in rows]},indent=2))
