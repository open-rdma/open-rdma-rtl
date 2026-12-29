#!/usr/bin/env python3
import json, pathlib, re
ROOT=pathlib.Path(__file__).resolve().parents[3]; OUT=ROOT/'results/experiments/E4'
META={
'P1':('doorbell-exactly-once-at-decoder-seam',20,'Aligned BAR base 0x100000000, four QPN words, 8-byte stores, byte-enable ff, arbitrary 64-bit tokens and input/output stalls; reset-prefix; no liveness/fairness.'),
'P2':('response-reservation-intervals-unique-contiguous',20,'Four QPs, at most two accepted-unanswered requests per QP shadow queue, MRC profile, PMTU 0..4, length 0..4096, arbitrary stalls; reset-prefix. Proves response-order intervals, not internal commit timing.'),
'P3':('ordered-flag-not-before-dma-watermark',40,'One QP initial PSN 1, legal aligned in-region flag, successful in-order DMA retire with monotonically nondecreasing ACK 0..63 (may be below barrier), arbitrary stalls; reset-prefix; no epoch/wrap/fairness.'),
'P4':('generation-qualified-replay-lookup',4,'Arbitrary valid/invalid journal rows, arbitrary 32-bit probe handle; isolated production replayHandleHits. Claim: row matches iff valid and full 32-bit replay handle equals probe; stale generation cannot alias slot.'),
'P5':('ring-publish-retire-no-full-overwrite',20,'Production mkRetxSmallQueue3, arbitrary legal enq/deq/clear and stalls; public notFull/notEmpty/head/ready observations plus independent reference count/data/pointers; reset-prefix.'),
}
rows=[]
for pid,(name,depth,assumptions) in META.items():
 d=OUT/'formal'/pid/str(depth); log=(d/'proof.log').read_text(errors='replace')
 if 'SAT proof finished - no model found: SUCCESS!' in log: status='SUCCESS'
 elif 'SAT proof finished - model found: FAIL!' in log or 'proof did fail' in log: status='FAIL'
 elif 'ERROR:' in log: status='ERROR'
 else: status='UNKNOWN'
 inputs={}
 for line in (d/'input-sha256.txt').read_text().splitlines():
  h,p=line.split(None,1); inputs[p]=h
 rows.append({'property':pid,'name':name,'depth':depth,'status':status,'assumptions_legal_domain':assumptions,'proof_log':str((d/'proof.log').relative_to(ROOT)),'input_sha256':inputs,'yosys_command':(d/'yosys-command.txt').read_text().strip(),'process_status':(d/'process-status.txt').read_text().strip() if (d/'process-status.txt').exists() else None})
blocked=[]
d=OUT/'formal/RetxFull/64'; log=(d/'proof.log').read_text(errors='replace')
blocked.append({'property':'RetxFull','depth':64,'status':'UNKNOWN','reason':'Full M9 manager SAT exceeded 140M variables and >90GB RSS; stopped by owner after >28 minutes. No SAT result.','proof_log':str((d/'proof.log').relative_to(ROOT))})
summary={'experiment':'E4','method':'Yosys 0.9 internal SAT bounded proofs on BSC 2025.01.1 generated Verilog','git_head':'7955923fc0a2ec5a0cad4fb85e14509e69f51d0a','properties':rows,'blocked_attempts':blocked,'supported_claims':[r['name'] for r in rows if r['status']=='SUCCESS'],'unsupported_claims':[r['name'] for r in rows if r['status']!='SUCCESS'],'explicitly_not_claimed':['unbounded liveness/fairness','complete M0-M11 protocol','all invalid doorbell inputs','network interoperability','M9 full manager lease lifecycle'],'mutation_note':'P4 has relevant FAIL; P1/P2/P3/P5 mutants ESCAPED and are not successful controls.'}
(OUT/'formal-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
import csv
with open(OUT/'mutation-results.csv','w',newline='') as f:
 fields=['property','mutation','depth','status','relevant_counterexample','diff','log']
 w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
 for r in json.loads((OUT/'mutation-evidence.json').read_text()): w.writerow({k:r.get(k,'') for k in fields})
