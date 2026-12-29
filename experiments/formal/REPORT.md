# E4 bounded formal report

## Verified successor, 2026-12-26

Only the results under `results/experiments/E4/verified-20261226/` belong to this
run. In particular, the older root-level `formal-summary.json` still describes
the historical quarantine. Property IDs follow the existing E4 harnesses, not
section 8.2's listing order.

| ID | Steps | Checked domain and observation | Effective generated-RTL mutation |
|---|---:|---|---|
| P1 | 10 | M0 decoder, arbitrary aligned legal BAR writes, arbitrary tokens/stalls; ordered response validity, capacity and complete payload | Invert token bit 0 on actual dequeue |
| P2 | 38 | M0 two configured QPs, a burst of three overlapping reservations, lengths 1..1024 and arbitrary response stalls | Increment next PSN by count plus one |
| P3 | 23 | M8 real epoch/config/start, one legal flag, arbitrary successful retire and consumer timing within the bound | Remove QP 0's watermark comparison |
| P4 | 1 | M9 `replayHandleHits`: 64 valid bits, 64 independent 32-bit handles and arbitrary probe; other row fields zero | Compare only the low six bits for row 0 |
| P5 | 11 | Production three-entry queue; count, readiness and 32-bit FIFO ordering under serialized grants | Advertise ready even at count 3 |
| P6 | 1 | All 64 `doFeedback` pending-release mux bits in the generated manager, from arbitrary sampled classification masks, old states and pending bits | Permit a non-SENT row 0 to re-release |
| P6R | 1 | Generated M9 retirement issue and exact 32-bit handle from arbitrary pre-edge state, one of 64 rows | Bypass the lease check on the reclaim cursor |

Each row above requires **UNSAT for violation, SAT for reachability and SAT for
the mutant**, with agreement between Yosys internal SAT and system libz3 and
cycle-by-cycle Icarus replay of both SAT models. Logs, inputs, exact `.ys`
queries, CNFs, witness testbenches, VCDs, replay logs and hashes are under
`formal/<ID>/<steps>/`. A final-step constraint on `violation` queries the OR
of the current check and sticky past failures. The first sequential step drives
active-low reset, the remaining steps are active. No initial assumptions,
forced progress, forced-valid predicates or assumed DUT output values are used.
The one-step cases are combinational, with reset inactive. Both simulator and
SAT builds define `BSV_NO_INITIAL_BLOCKS` (the macro actually used by BSC 2025)
and `BSC_NO_INITIAL_BLOCKS`; `BSV_POSITIVE_RESET` is absent. `check -noinit
-assert` runs before SAT. Z3 checks the Yosys encoding, not a second translation
from RTL. Large Yosys DIMACS files (>90 MB) go through bounded Davis-Putnam
elimination (`reduce.cpp`) before libz3 import under a 4 GiB per-process limit.
Each eliminated variable's clauses are replaced by their non-tautological
resolvents, preserving satisfiability; the raw CNF and the reduced Z3 input are
both archived. Simulation separately checks both predicates at every sample of
the original Yosys witness, rejecting unknown predicate values.

- **P1:** 8 bytes, mask `ff`, offset `0x10000000 + 8*qpn` for QPN 0..3.
  Independent two-stage occupancy and end-to-end shift scoreboard; there is no
  outstanding-count assumption. The reach trace stalls a valid output and
  drains all four QPNs. The mutant accepts QPN 3 at step 4 and corrupts the
  delivered token at step 10. This is the decoded-submission seam, not a DMA
  request or an eventual delivery guarantee.
- **P2:** real configuration/response handshakes for QPN 0 and 1, initial
  PSNs `fffffe` and 17. A three-request burst uses the first available grants,
  symbolic QPN 0/1 and length 1..1024, MRC and PMTU code 0. Expected intervals
  advance at request acceptance by `ceil(length/256)` modulo 2^24, separately
  per QP. Every visible response must match the full next queued record, not
  just monotonic PSN. Reach accepts QPs 0,1,0 at steps 6..8 and drains all
  three at 35..37, including QP 0's post-wrap start of 1. No arbitrary issue
  bubbles, more than three requests, or eventual response claim. An earlier
  variable-issue run timed out on safety. `attempts/` contains only incomplete,
  excluded development runs (including memory-limited DIMACS imports); their
  large intermediates were not retained.
- **P3:** QPN 1 in bank 0, epoch 1 and initial PSN 1. The first available
  grant submits one flag at aligned in-range address 4, barrier 1..8 and valid
  key. Up to eight successful non-completing in-order retires advance ACK by
  one each; the independent reference models the registered retire FIFO and
  checks the DMA watermark, request visibility/barrier and credit. The normal
  trace waits at ACK 4 for barrier 5 and subsequently consumes the request and
  observes credit. The mutant publishes barrier 4 at ACK 3. No DMA response,
  PSN wrap, epoch change, failed retire or second flag is in scope.
- **P5:** the symbolic opcode selects idle/enqueue/dequeue/clear, at most one
  method per cycle, gated by reset and its RDY. In particular a full attempt is
  not an illegal raw enable. `enq` and `deq` conflict in the BSC schedule; the
  environment also serializes `clear`, without claiming all possible schedules.
  An observation-only count port is added to the archived DUT. The independent
  three-word shift queue checks every visible head. Reach requires a full
  refused write, subsequent space and refill, and an empty drain with no clear
  between them: both pointers must wrap and a physical entry is reused.
- **P4/P6:** the lookup witness includes a stale same-slot miss and an exact
  match. For release, the generated `WILL_FIRE_RL_doFeedback` mux input is
  observed directly: old pending OR matched SENT rows with cumulative ACK or
  SACK. One witness simultaneously exercises cumulative, selective and neither.
  The runner cuts the manager at its FF boundary, not at the result of the
  comparison. This is not a proof of the upstream classification, rule schedule,
  or a multi-cycle lease/release/reuse sequence.
- **P6R:** the generated `retireQ$ENQ`/`retireQ$D_IN` path is sampled at the
  manager's FF boundary with symbolic readiness, scheduling controls, cursor,
  QP keys, resetting mask, and all valid, state, lease, QPN, epoch and replay
  fields. Unrelated row bits are zero. Issue must equal readiness AND idle
  gates AND a valid unleased row with state 4 or a matching resetting owner.
  The normal trace issues handle `80000002` at row 2; removing the lease check
  issues from a leased row 8. This is a combinational issue condition, **not**
  proof of reachability of arbitrary internal snapshots from reset, external
  consumption, matching return or subsequent generation reuse. No deep full-M9
  unroll was attempted.

Rebuild from the project root, choosing a **new** output directory:

```sh
PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
make preflight PYTHON="$PYTHON"
"$PYTHON" experiments/formal/verified/run.py results/experiments/E4/verified-20261226-reproduction
```

These checks are bounded safety results and existential witnesses only. No
unbounded liveness, complete M0-M11, full-manager lifecycle or network
interoperability claim is made. The old runs below are historical, not inputs.

## Historical SAT methodology quarantine (superseded for new results only)

> **2026-12-23 final SAT falsifiability audit:** the previous eight- and
> ten-proof acceptance counts are withdrawn. Sequential successors have three
> independent integrity blockers: a global `initial assume(!RST_N)` conflicting
> with later active cycles, an exact-BAR-base domain narrower than production's
> `base..base+0x1f`, and inconsistent Yosys 0.9 proof/model results. The final
> agent audit verifies only a bounded accepted-doorbell witness in the corrected
> domain; no real output-valid/delivered witness or effective real-output mutation
> counterexample exists. Only pure combinational P4/P6 remain accepted: **2**.
> See `integrity-reaudit/AGENT-SAT-FALSIFIABILITY.md`, the immutable
> `agent-sat-20261223T1200/artifact-index.json` (26 key artifacts independently
> hash/outcome verified in `E5/20261223-e4-agent-final-independent-audit.json`),
> and `formal-summary.json:proof_integrity_reaudit`.

The sections below describe the earlier archived claim and are retained for
failure traceability; references there to ten accepted proofs are superseded.

## Archived raw-SUCCESS successors (acceptance revised below)

| Property | Depth | Status | Evidence |
|---|---:|---|---|
| P1S doorbell exactly-once at decoder seam | 20 | SUCCESS | `formal/P1S/20/proof.log` |
| P2S response-reservation intervals | 20 | SUCCESS | `formal/P2S/20/proof.log` |
| P3S ordered flag DMA watermark | 40 | SUCCESS | `formal/P3S/40/proof.log` |
| P4 generation-qualified replay lookup | 4 | SUCCESS | `formal/P4/4/proof.log` |
| P2CS configured concurrent PSN reservation | 24 | SUCCESS | `formal/P2CS/24/proof.log` |
| P6 isolated journal terminal-release seam | 4 | SUCCESS | `formal/P6/4/proof.log` |

Each archived directory contains its saved `proof.log`, `input-sha256.txt`,
`yosys-command.txt`, and process records where available. The table above is a
historical raw-result index, not the current accepted set. The current accepted
set is only the pure combinational P4/P6 successors described below.

## What changed

Earlier P1/P2/P3/P5 and P1-new evidence used `assume` inside `posedge` blocks.
Yosys registers such assumption cells, so they constrained the following cycle
rather than the current legal input domain. Those claims are superseded.

**Preservation failure:** the pre-correction logs/hashes were overwritten before
an archive was made. No untouched copy was located. They are unrecoverable and
are not counted as reproducible final evidence. Post-correction successors use
new directories and captured harness copies.

## Property scope

- **P1S:** legal aligned doorbell words QPN0..3, 8-byte stores, byte-enable ff,
  arbitrary tokens/stalls; reset-prefix. Accepted-delivered <=2 is an explicit
  bounded scoreboard-capacity assumption. No liveness/fairness claim.
- **P2S:** four configured QPs, MRC profile, PMTU0..4, length0..4096, arbitrary
  stalls; at most two accepted-unanswered requests per QP. Proves response-order
  interval uniqueness/contiguity, not internal commit timing.
- **P3S:** one QP initial PSN1, legal aligned in-region flag, successful ordered
  DMA retire with ACK monotonically nondecreasing in 0..63 and explicitly allowed
  below barrier; arbitrary stalls; reset-prefix. `next_seq` advances on request
  dequeue; `ref_ack` advances on retire handshake.
- **P4:** arbitrary valid/invalid journal rows and arbitrary 32-bit probe handle;
  isolated production `replayHandleHits`. Stale generation cannot alias slot.
- **P2CS:** real `cfg` port configures four QPs; four overlapping symbolic request
  streams; PMTU0..4, MRC, length0..4096, arbitrary stalls. PSN reference advances
  at the production issue seam and responses must match the committed issue
  record. This is the concurrent no-duplicate/no-skip reservation evidence.
- **P6:** exact one-row production M9 feedback/release expression. Release only
  a SENT row transitioning to terminal, and only with cumulative ACK or SACK.
  This is an isolated seam, **not** full-manager lease/reuse correctness.

## Mutations

- P4 generation truncation: relevant FAIL counterexample at
  `mutations/P4/proof.log`.
- P1/P2/P3/P5 earlier mutants: ESCAPED/ineffective; preserved in
  `mutation-results.csv` and not counted as successful controls.
- P1-new relevant FAIL used pre-correction assumption timing and is superseded.

## Blocked / not accepted

- Full `mkRetxStateManager` depth64: UNKNOWN; SAT exceeded 140M variables and
  >90GB RSS and was stopped without result. Full-manager release-once,
  no-premature-retire, and lease lifecycle remain unproven.
- P5S/P5T depth20: raw SAT logs are FAIL, classified
  `BLOCKED_MONITOR_MODEL_FAILURE` because the shift-reference monitor diverges
  (ref_count reaches 15 while DUT is empty). These are not accepted as DUT
  counterexamples and not counted as SUCCESS. P5 full-overwrite proof remains blocked.
- No claim for unbounded liveness/fairness, complete M0-M11 correctness, invalid
  doorbell fail-stop, or network interoperability.

## Reproduction

Use the exact per-directory `yosys-command.txt` only with the documented scope.
Do not rerun full M9 SAT. `experiments/formal/scripts/summarize_successors.py`
now writes a historical raw-successor index only; it cannot overwrite the
accepted `formal-summary.json` or restore quarantined claims.

## Bounded acceptance follow-up

- P2CS/24/reachability and P3S/40/reachability are SUCCESS: issued/committed
  paths and below-barrier retire states are reachable.
- P1X/24 and P2W/20 are preserved but do not complete accepted+delivered
  reachability. P1X reaches accepted=1 but not delivered within the bound; P2W
  shows req_count[3]=1 at step4 but response visibility was not independently
  forced. These remain BLOCKED, not non-vacuity successes.
- Wrap/reuse is not claimed by the final bounded properties and remains BLOCKED.
- P5S/P5T FAILs are monitor-model divergence (ref_count reaches 15 while DUT is
  empty), not accepted DUT counterexamples. P5 full-overwrite remains BLOCKED.
- P4-new is an immutable post-correction generation-truncation mutation with a
  relevant FAIL counterexample.
- P6 remains an extracted/isolated one-row production expression. No automated
  equivalence check ties the hand-copied equations to the current generated
  netlist; no full-manager correctness is claimed.

## Latest bounded successor/mutation pass

New immutable raw-SUCCESS successors: P1F/20, P1G/20, P2F/20, P3F/40. They
strengthen delivered-payload/response conservation and current-cycle reset
qualification. The later monitor audit quarantines P1G/P3F, and the later
global-initial-assumption audit quarantines all four sequential results,
including P1F/P2F. P1H/P3G do not restore acceptance because they inherit the
same global reset-assumption defect.

New direct mutants for P1S/P2S/P3S and P1G/P2F/P3F all ESCAPED. They are
recorded as ineffective, not successful mutation controls. No relevant FAIL was
obtained for these properties in this pass.

P1F/P1G accepted+delivered reachability remains BLOCKED: SAT counterexamples do
not reach the combined predicate within depth24. P2W/20 shows an accepted
request witness but not independently forced response visibility. No P5 or
full-M9 proof was rerun.

## Residual follow-up audit (agent stopped after permission wait)

The residual agent was stopped after a prolonged permission wait. The coordinator
audited its saved artifacts independently; none is added to the ten accepted proofs.

- **P1Y/20:** raw SAT FAIL, classified `BLOCKED_MONITOR_MODEL_FAILURE`. Yosys
  reports driver-driver conflicts on `delivered[15:0]` resolved as constant zero.
  The harness also asserts `accepted`, `delivered`, and `out_valid` without
  independently forcing those predicates. This is not an accepted DUT counterexample.
- **P1Z/20:** raw SAT SUCCESS, classified restricted forced-progress evidence, not
  a final accepted proof. Its harness assumes `EN_out`, `RDY_out`, and `out_valid`
  while `delivered==0`; it therefore does not establish accepted+delivered
  non-vacuity. Yosys also reports driver-driver conflicts on `delivered[4:0]`.
- Residual duplicate-enqueue mutants for P1S/P1F and the P1G payload-bitflip mutant
  all ESCAPED and are ineffective mutation controls.
- All archived input hashes for P1Y, P1Z, and the three residual mutants match.

The archived set was P1S/P2S/P3S/P4/P2CS/P6/P1F/P1G/P2F/P3F. **That ten-proof
acceptance is withdrawn** by the integrity re-audit below; it is not a current
claim.

## Monitor-integrity re-audit (2026-12-23)

The audit read the saved proof logs and archived harnesses without modifying
them. It checks raw SAT outcome, assertion presence, input hashes, duplicate
register creation, driver-driver conflicts, and promoted initializations.

- **P1S/20:** the property's `if (sampled && prev_rst && RST_N)` assertion block
  is empty. Yosys also creates `delivered` twice and promotes `accepted` and
  `delivered` initial values to constant drivers. There is no accepted safety
  predicate in this artifact.
- **P1G/20:** `delivered` has two drivers; Yosys reports 16 driver-driver
  conflicts and resolves them using constant zero. The raw SUCCESS is
  quarantined, not accepted as delivered-payload conservation.
- **P3S/40 and P3F/40:** `expected_seq` is assigned but never read. Its
  initialization is promoted to a constant driver. No driver conflicts were
  found for the used `ref_ack`/`next_seq` state, but this monitor defect still
  requires a clean successor before acceptance.
- **P2S/P4/P2CS/P6/P1F/P2F:** no duplicate register creation, driver-driver
  conflicts, or promoted initializations were found in this audit, and all
  archived input hashes match. They were the six monitor-clean candidates at
  this stage, but the later global-initial-assumption audit quarantines the
  sequential P2S/P2CS/P1F/P2F results too. Only combinational P4/P6 remain
  accepted; mutation and non-vacuity gaps are unchanged.

No new proof result is claimed by this audit. Clean successors must use exactly
one driver per monitor register, reset-only monitor state, no unread monitor
state, and no assumption that forces the progress predicate under test. The old
logs remain unchanged and are not deleted or relabeled as SUCCESS.

## Clean integrity successors

| Property | Depth | Raw result | Independent acceptance | Scope |
|---|---:|---|---|---|
| P4 | 4 (original archive) | SAT SUCCESS | PASS, combinational only | Pure combinational generation-qualified lookup; independent clean combinational successor also saved under `integrity-reaudit/comb-successors/P4/4/` |
| P6 | 4 (original archive) | SAT SUCCESS | PASS, combinational only | Pure combinational one-row release seam; independent clean combinational successor also saved under `integrity-reaudit/comb-successors/P6/4/` |

The independent audit checks saved raw SUCCESS, process exit status, archived
input hashes, assertion presence, one register driver per monitor register, no
driver-driver conflicts, and no promoted monitor initializations. Both successors
pass those checks. This does not close mutation effectiveness or the remaining
accepted+delivered non-vacuity gaps.

## Why the sequential successors are no longer accepted

The P1H/P3G harnesses passed the earlier monitor-integrity checks, and their
saved logs contain `SAT proof finished - no model found: SUCCESS!`. However,
that marker alone is not acceptance. A deliberately false control module with
`always @* assert(0)` and no enable condition returned SUCCESS under the exact
sequential command pattern used by E4.

The cause is **not** a defect in `-seq` or temporal induction. The harness used
`initial assume(!RST_N)`, which Yosys imports as an assumption at every timestep,
while the command forced RST_N high after the reset prefix. Those constraints
are contradictory. Removing only the global initial assumption makes the same
always-false control return FAIL; the saved `controls/v2/no-assume.log` and
`no-assume-skip.log` establish this. All archived sequential artifacts that
combine global initial reset assumptions with later active cycles are therefore
quarantined as vacuous, not accepted as BMC or induction results.

The pure combinational P4/P6 successors do not use `-seq`; their always-false
control counterpart correctly returns FAIL, so their method is retained. A
separate `-tempinduct-baseonly` attempt was stopped after it grew beyond 19,000
induction steps; no result is claimed from that attempt.

New direct-sat and sticky-BMC development harnesses remove the global initial
reset assumption and use explicit `violation` predicates. Constant and
single-register controls correctly return SUCCESS/FAIL, but obvious mutations
of the real P1/P2/P3 outputs still have not produced counterexamples. These runs
are **not accepted** until that falsifiability gap is explained. P1H/P3G and all
prior sequential proofs remain saved as raw artifacts, not accepted bounded
proofs. No liveness or unbounded correctness is inferred.

### Final falsifiability and Yosys-consistency audit (2026-12-23)

The final immutable successor is
`integrity-reaudit/agent-sat-20261223T1200/`; its full narrative is
`integrity-reaudit/AGENT-SAT-FALSIFIABILITY.md`. The coordinator independently
verified all 26 key artifact SHA-256 hashes, byte counts, and recorded raw outcome
strings with zero errors. No archived input was edited, no production RTL changed,
and no full-M9 SAT or Quartus job was run.

The original clean-P1 exact-base assumption (`in_value[143:80] == 0x10000000`)
conflicts with production's legal range `0x10000000 <= addr < 0x10000020`.
Accepted/delivered and output-valid reachability controls were UNSAT, while a
constant-witness control on the same environment was SAT. This invalidates the
original P1/sticky-P1 sequential SUCCESS and output-mutation SUCCESS as vacuous.

The corrected `base..base+0x1f` domain reaches a genuine bounded accepted-doorbell
witness: `r58/accepted-reach.log` has `accepted_dbg=1` and `reach_witness=1` at
steps 4 and 8. It does not establish response reachability. The SAT model tables
in `r66`, `r67`, and `r68` contain no `out_valid=1` or `delivered_dbg=1`; `r59`
returns SUCCESS for `-prove out_valid 0` and has no SAT model. Direct final-step
`out_valid=1` constraints in `r97`, `r98`, `r107`, `r108`, and `r111` are UNSAT.
The `out_valid=1` lines in `r59`/`r68` are proof-constraint import messages, not
model witnesses. No delivered-response, clean sequential safety, or liveness
claim follows from these artifacts.

Yosys 0.9 consistency controls also block acceptance. `r41` proves a zero witness
but its FAIL model prints the witness as zero; `r127`, `r128`, and `r130` return
SUCCESS for queries contradicted by independently visible accepted/handshake
witnesses; `r93` dumps a VCD for a proof FAIL whose printed witness is zero.
No independent SAT/SMT solver is installed and no independent sequential CNF check
was completed, so the exact tool trigger remains unresolved. These contradictions
prevent trusting either a new SUCCESS or a new FAIL without an independent checker.

Real-output mutation effectiveness remains **not established**. `r132` prints
zero output-valid/reach values; `r133` is SUCCESS; `r134` is only a constant-witness
sanity control. A bitflip in an output never observed cannot falsify a safety
property. P4/P4-new remains the effective mutation control. The accepted set stays
P4/P6, both pure combinational only. Any future sequential acceptance requires a
production-matching legal domain, a real handshake followed by delivered output,
repeatable proof/reachability polarity controls, an independent sequential solver,
and a mutated delivered-cycle value mismatch. Bounded SAT is never complete system
correctness.

## P5 first-principles monitor diagnosis (final)

Production `mkRetxSmallQueue3` has a three-entry ring. Its count next-state
priority is raw `EN_clear > EN_deq > EN_enq`; read/write pointers and data
registers update independently. The original P5S shift monitor incorrectly
cleared queue state and then appended using stale `ref_count`. In its trace at
step5, clear and enqueue are both asserted: production count becomes 0 while
the monitor computes 3, and the DUT count is 1 at the following step.

Immutable successors P5U through P5X and P5Z through P5AX tried exact raw
semantics, ready-qualified semantics, guarded full-enqueue behavior, and
previous-state-aligned output/reference snapshots. None produced SUCCESS.
Their raw SAT FAIL logs are preserved and classified
`BLOCKED_MONITOR_MODEL_FAILURE`, not accepted DUT counterexamples. The exact
remaining blocker is monitor state alignment: current/previous `valid`, `head`,
`q0`, occupancy, and clear snapshots must correspond to the same registered
state while production count uses raw-enable priority and data pointers update
independently. No P5 full no-overwrite SUCCESS is claimed.
