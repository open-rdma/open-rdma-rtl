#!/usr/bin/env python3
"""Regenerate the historical raw-successor index, never the accepted summary.

The accepted formal-summary.json is maintained by the integrity re-audit because
raw SAT SUCCESS is not proof acceptance. This script deliberately writes to a
separate historical artifact so it cannot restore quarantined claims.
"""
import csv,json,pathlib
ROOT=pathlib.Path(__file__).resolve().parents[3]; OUT=ROOT/'results/experiments/E4'
meta={
'P1S':('doorbell-exactly-once-at-decoder-seam',20,'Legal aligned doorbell words QPN0..3, 8-byte stores, byte-enable ff, arbitrary tokens/stalls; reset-prefix. Accepted-delivered <=2 is a bounded scoreboard capacity assumption. No liveness claim.'),
'P2S':('response-reservation-intervals',20,'Four configured QPs, MRC profile, PMTU0..4, len0..4096, arbitrary stalls; at most two accepted-unanswered requests per QP. Response-order allocation only.'),
'P3S':('ordered-flag-not-before-dma-watermark',40,'One configured QP, initial PSN1, legal aligned in-region flag, successful ordered retire ACK monotonically nondecreasing 0..63 and allowed below barrier; arbitrary stalls; reset-prefix.'),
'P4':('generation-qualified-replay-lookup',4,'Arbitrary valid/invalid journal rows and arbitrary 32-bit handle; isolated production replayHandleHits; no full-manager lease claim.'),
'P2CS':('configured-concurrent-psn-reservation',24,'Real cfg port configures four QPs during reset/prefix; four overlapping symbolic request streams; PMTU0..4, MRC, len0..4096, arbitrary stalls. PSN reference advances at production issue seam; response must match committed issue record.'),
'P6':('journal-terminal-release-seam',4,'Exact one-row production M9 feedback/release expression; arbitrary cum/SACK/match/old-state and lower-row matches. Release only valid SENT -> terminal, and only with cumulative ACK or SACK; isolated seam, not full manager.'),
}
rows=[]
for pid,(name,depth,assumptions) in meta.items():
 d=OUT/'formal'/pid/str(depth); log=(d/'proof.log').read_text(errors='replace')
 status='SUCCESS' if 'SAT proof finished - no model found: SUCCESS!' in log else ('FAIL' if 'SAT proof finished - model found: FAIL!' in log or 'proof did fail' in log else ('ERROR' if 'ERROR:' in log else 'UNKNOWN'))
 inputs={}
 for line in (d/'input-sha256.txt').read_text().splitlines():
  h,f=line.split(None,1);inputs[f]=h
 rows.append({'property':pid,'name':name,'depth':depth,'status':status,'assumptions_legal_domain':assumptions,'proof_log':str((d/'proof.log').relative_to(ROOT)),'input_sha256':inputs,'yosys_command':(d/'yosys-command.txt').read_text().strip() if (d/'yosys-command.txt').exists() else None,'process_status':(d/'process-status.txt').read_text().strip() if (d/'process-status.txt').exists() else None})
summary={'experiment':'E4','method':'Yosys 0.9 internal SAT on BSC 2025.01.1 generated Verilog','git_head':'7955923fc0a2ec5a0cad4fb85e14509e69f51d0a','evidence_generation':'post-combinational-assumption-correction','properties':rows,'superseded_pre_correction':['P1','P2','P3','P5','P1-new'],'preservation_failure':'Pre-correction proof logs and hashes were overwritten in place before archival. They are unrecoverable/superseded and are not counted as final evidence.','blocked':[{'property':'RetxFull','depth':64,'status':'UNKNOWN','reason':'Full M9 SAT exceeded 140M variables and >90GB RSS; stopped without result.'},{'property':'P5S/P5T','depth':20,'status':'BLOCKED_MONITOR_MODEL_FAILURE','raw_sat_status':'FAIL','reason':'Shift-reference queue monitors diverge (ref_count reaches 15 while DUT is empty); monitor-model failure, not accepted as DUT counterexample or SUCCESS.'}],'supported_claims':[r['name'] for r in rows if r['status']=='SUCCESS'],'unsupported_claims':['full M9 manager ACK/release/reuse lifecycle','unbounded liveness/fairness','P5 full queue no-overwrite pending monitor correction'],'explicitly_not_claimed':['complete M0-M11 correctness','network interoperability','invalid doorbell fail-stop']}
p=OUT/'historical-raw-successor-summary.json';p.write_text(json.dumps(summary,indent=2)+'\n')
print(f'Wrote historical raw index only: {p}')
print('Accepted claims remain in formal-summary.json and are not regenerated here.')
with open(OUT/'mutation-results.csv','w',newline='') as f:
 fields=['property','mutation','depth','status','relevant_counterexample','diff','log'];w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
 for r in json.loads((OUT/'mutation-evidence.json').read_text()):w.writerow({k:r.get(k,'') for k in fields})
