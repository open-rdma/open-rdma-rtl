#!/usr/bin/env python3
"""Read-only monitor/domain integrity audit; never rewrites archived formal evidence."""
import hashlib,json,pathlib,re,datetime
ROOT=pathlib.Path(__file__).resolve().parents[3]
OUT=ROOT/'results/experiments/E4'
DEST=OUT/'integrity-reaudit'
DEST.mkdir(exist_ok=True)
ids={'P1S':20,'P2S':20,'P3S':40,'P4':4,'P2CS':24,'P6':4,'P1F':20,'P1G':20,'P2F':20,'P3F':40}
rows=[]
for pid,depth in ids.items():
 d=OUT/'formal'/pid/str(depth)
 logp=d/'proof.log'; text=logp.read_text(errors='replace')
 harness=(d/'harness.v') if (d/'harness.v').is_file() else None
 if pid=='P4': harness=ROOT/'experiments/formal/harness/e4_replay_lookup.v'
 if pid=='P6': harness=ROOT/'experiments/formal/harness/e4_release_seam.v'
 hv=harness.read_text() if harness else ''
 global_initial_reset_assume=bool(re.search(r'initial\s+begin\s+assume\s*\(\s*!\s*RST_N\s*\)',hv))
 sequential_domain_conflict=global_initial_reset_assume and pid not in {'P4','P6'}
 conflicts=len(re.findall(r'Warning: Driver-driver conflict',text))
 dup=sorted(set(re.findall(r'Creating register for signal `([^\n]+?)\' using process',text)))
 # Identify repeated monitored state names only after the final design modules.
 state_dups=[]
 for name in re.findall(r'Creating register for signal `\\([^\'\\]+)\' using process',text):
  if name not in state_dups: state_dups.append(name)
 repeated={n:len(re.findall(r'Creating register for signal `\\'+re.escape(n)+r"' using process",text)) for n in state_dups}
 repeated={n:c for n,c in repeated.items() if c>1}
 promoted=re.findall(r'Promoting init spec (.*?) to constant driver',text)
 assertions=len(re.findall(r'\bassert\s*\(',hv))
 hashes=[]
 for line in (d/'input-sha256.txt').read_text().splitlines():
  h,f=line.split(None,1); p=pathlib.Path(f);p=p if p.is_absolute() else ROOT/p
  actual=hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
  hashes.append({'file':f,'recorded':h,'actual':actual,'match':actual==h})
 empty_property=pid=='P1S'
 issues=[]
 if empty_property: issues.append('No assertion in property block: safety claim has no predicate.')
 if conflicts: issues.append(f'{conflicts} driver-driver conflicts.')
 if repeated: issues.append('Duplicate register creation: '+json.dumps(repeated))
 if promoted: issues.append('Initialized monitor state promoted to constant driver: '+json.dumps(promoted))
 if pid in {'P3S','P3F'}: issues.append('expected_seq is assigned but never read; dead monitor state, but init promotion recorded.')
 if sequential_domain_conflict: issues.append('Global initial assume(!RST_N) conflicts with forced active-cycle RST_N=1; sequential proof domain is UNSAT/vacuous.')
 rows.append({'property':pid,'depth':depth,'raw_sat_status':'SUCCESS' if 'SAT proof finished - no model found: SUCCESS!' in text else 'OTHER','proof_log':str(logp.relative_to(ROOT)),'proof_log_sha256':hashlib.sha256(logp.read_bytes()).hexdigest(),'harness':str(harness.relative_to(ROOT)),'harness_sha256':hashlib.sha256(harness.read_bytes()).hexdigest(),'assertion_count':assertions,'input_hashes':hashes,'all_input_hashes_match':all(x['match'] for x in hashes),'duplicate_registers':repeated,'driver_driver_conflict_count':conflicts,'promoted_initializations':promoted,'global_initial_reset_assume':global_initial_reset_assume,'sequential_domain_conflict':sequential_domain_conflict,'accepted':not issues,'issues':issues})
audit={'audited_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'classification':'PROOF_MONITOR_AND_DOMAIN_INTEGRITY_REAUDIT','previous_accepted_count':10,'previous_accepted_count_valid':False,'clean_accepted_count':sum(r['accepted'] for r in rows),'rows':rows,'note':'Raw SUCCESS is a solver result, not acceptance. Empty assertions, duplicate monitor drivers, constant driver resolution, unread initialized state, and global initial reset assumptions conflicting with active-cycle reset constraints are quarantined. Current accepted set is pure combinational P4/P6 only; direct-sat/sticky development results are not included.'}
(DEST/'accepted-proof-monitor-domain-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
print(json.dumps({'previous':10,'clean':audit['clean_accepted_count'],'quarantined':[r['property'] for r in rows if not r['accepted']]},indent=2))
