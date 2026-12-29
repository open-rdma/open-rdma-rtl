# Acceptance coverage and explicit gaps

Date: 2026-12-23  
Status: **partial implementation; not all acceptance criteria are met**

This file maps the design's required evidence to saved artifacts. It is not a
PASS certificate. Each run's raw evidence, manifest fingerprints, and independent
`validation.json` remain authoritative. Historical, model-only, network-only,
RTL-only, implementation-only, and bounded-formal evidence are not merged into a
stronger claim.

## E1 — submission paths

| Design requirement | Actual evidence / status |
|---|---|
| B0/B1 full-WQE model with explicit provenance | PASS, model-only: first-party non-standard 128-byte WQE; 96/96 bounded runs; `E1/matrix/revalidation.json` |
| B2 current M0/M1/M2/M3 RTL | PASS, bounded RTL-only: 33/33 runs; `E1/b2-matrix-r2/revalidation.json` |
| Payload 64 B/1 KiB/4 KiB/16 KiB; QP1/2/4; outstanding1/2/4/8; latency0/20/100; order/stall; 32/128 messages | Covered by bounded single-factor and combined points, **not the full Cartesian product**; see `experiments/submission/REPORT.md` |
| Control work, dependent reads, endpoint latencies, steady II/full-window rate | Saved in `E1/submission-comparison.{csv,json}`; 129 PASS rows; model and RTL values are explicitly separated |
| DMA occupancy/FIFO high-water/stall cycles | Test-side abstract DMA outstanding high-water measured as 1/2/4/8 for the four 100-cycle successors, with input-blocked cycles 3100/1367/517/78. Production FIFO occupancy and stall-reason cycles remain BLOCKED without a real production seam. Wrapper/test-side counters are separately scoped; a derived-summary omission of wrapper counters was detected and is being corrected from unchanged raw events. Earlier r2 zero-valued recorder rows are preserved and not used. |
| Distinct BDP capacity boundary at 100-cycle latency | **NOT MET**. The four authoritative r3 runs measure 72.496/139.142/249.661/347.671 payload bits/cycle at outstanding 1/2/4/8, strictly increasing with no adjacent plateau. This establishes neither saturation nor an exact transition. A boundary beyond supported outstanding8 remains BLOCKED without another legal configuration or an internal credit/capacity seam. |
| Aggregate-driven figures | 23 static SVGs in `E1/plots/`; every SVG embeds aggregate SHA-256 `41d4cce8e875b8e87827bee8de6bc5151057ce6b50acacbac310043646a07d07`. Three additional metrics SVGs in `E1/metrics-bdp-r3/plots/` are generated from corrected `metrics-bdp-summary-analysis-r2.json` SHA-256 `5c98d702ba21873a5dcf1b71e5fcec9228ad6af4c9bd38497640c42c15039d9a`, with per-figure hashes in `metrics-figures.json`. |
| Negative checker controls | E1 15 checker controls plus 52/52 full E1 suite; dropped doorbell/DMA, modified payload/fingerprint, source/harness mismatch, missing chunk markers, metrics raw-scope/plateau/figure-source regressions, and saved bad-connection control |

## E2 — sustained reliability and lifecycle

| Design requirement | Actual evidence / status |
|---|---|
| No-loss sustained 320+ messages | PASS for 320-message single-QP run and smaller pilot; raw CQE/DMA/release accounting saved |
| At least one 1000+ message sustained run | **PASS, bounded RTL-only**: r10 independently validates 1024/1024 messages, 7,424 original packet commits and releases, 1,622,016 DMA bytes, zero drops/retries, and one terminal marker. The checker verifies the archived source snapshot, not current-tree identity; nine unrelated experiment files changed during execution and are separately disclosed in `E5/20261223-r10-source-freeze-resolution.json`. Earlier r8 identity FAIL and r2 accounting FAIL remain preserved. |
| Loss without retry | PASS as a negative-control outcome: `20261223-negative-no-retry-4-successor` is EXPECTED_INCOMPLETE, never PASS |
| Real M11/M3 recovered loss | PASS for bounded 4-message and 320-message single-loss runs: real M11 SENT, M3 retry_commit, subsequent wire arrival, full CQE/DMA/release accounting |
| Four QPs / multi-QP interleave | **PASS for bounded legacy-private live co-simulation**: fresh `E2/live-gpu-20261223` drives simulated GPU raw doorbells through real M0/M1/M2–M11 and ns-3 on QPN0–3, with no-loss, expected-incomplete no-retry, and recovered-loss controls. The six-message workload is not sustained slot reuse. The earlier M2-ingress QPN11 pending-timeout investigation remains a separate unresolved path; it is not used to claim this live result. Saved-artifact provenance checks pass for 624 recorded source hashes against the current tree, 38 archived harness files, and the network binary; full pre-run source bytes were not archived. Standalone saved-evidence validation PASS plus 4/4 controls is recorded in `E5/20261223-live-gpu-final-artifact-audit.json`. |
| 24-bit PSN wrap or controlled diagnostic boundary | Initial PSN near wrap in some runs; a full 24-bit wrap across sustained traffic is not claimed. Local code17 failures are now localized to M6 pending-buffer scan aging (`rxPendingMaxAge = RxWindowSize - 1 = 15`), not header parsing; see `experiments/reliability/DIAGNOSIS-pending-timeout.md`. |
| Continuous reuse versus one-shot | **NOT MET** as a validated comparison; only real allocate-input/release events are available, and physical replay-store retirement has no exported seam |
| Single/burst/tail loss, duplicate, out-of-window, stale report, report/response delay, DMA reorder/delay, concurrent retry, runtime scan | **PARTIAL**. Tail-loss 4-message real M11/M3 recovery PASS. Independent accounting covers duplicate arrival/no duplicate completion. The out-of-window successor produces exactly the intended `RX_OUT_OF_WINDOW` code3, but also causes an unintended held-msg1 loss/retry; it is rejection evidence, not an isolated no-retry case. Four additional isolated stale-PSN attempts are preserved: r2–r4 complete 4/4 CQE with zero `rx_error`, because production classifies the stale in-window PSN as `RQ_DUPLICATE` rather than `RX_OUT_OF_WINDOW`. They are failed code3 expectations, not out-of-window PASS. A bounded DMA completion-reorder successor `20261223-dma-reverse-8-r4` independently PASSes with 8/8 CQE and actual completion order globalSeq 0..5,7,6. A bounded normal/retry concurrency successor `20261223-concurrent-retry-128` independently PASSes with 128/128 CQE, two real drops, two real M11 SENT/M3 retry commits, and 128 releases. Earlier reverse and concurrency gaps are therefore closed only at this bounded loopback scope. Corrected real-loss successors `20261223-report-delay-loss-4-r2` and `20261223-response-delay-loss-4-r2` independently PASS with 1 drop, 1 real M11 SENT/M3 retry, 4/4 CQE and 512 DMA bytes each. Raw model-cycle timing shows the first report at cycle 460 versus 260 without delay, and retry fetch at cycle 1,340 versus 1,056; response-delay fetch is 1,256, exactly 200 cycles later. Old report/response/stale-control runs had 0 drops/0 retries and remain control-only (`E5/20261223-e2-delay-scope-audit.json`). The earlier `burst_size=3` runs selected a single-packet message; real three-contiguous-drop successors injected three drops but later hit `RX_PENDING_TIMEOUT` code17 and were INTERRUPTED. A predeclared single-QP7 software dispatch-delay scan independently PASSes at 0/32,000/48,000 ns, each with 4/4 CQE and one real drop/retry; observed software virtual-time recovery latency is 64,000/96,000/112,000 ns. The 96,000 ns point is preserved FAILED because report age reaches `STALE_NS` and production refreshes rather than dispatching timeout recovery. True stale-report reinjection remains. Full fault matrix **NOT MET**. |
| ns-3 live M0–M11 co-simulation | **PASS, bounded legacy-private live evidence**: fresh `E2/live-gpu-20261223` runs simulated GPU stores/fence/raw doorbell → real M0/M1 → M2–M11 → Unix-socket ns-3 → real RX. Three controls cover no-loss, expected-incomplete no-retry, and one real M11/M3 recovered retry; 4 QPs / 6 messages / 15 original frames. A standalone checker recomputes saved artifact counts/hashes without rerunning ns-3 and passes, with 4/4 negative controls. Full pre-run source bytes were not archived; current-byte checks and archived harness/network hashes do not remove that historical-reproduction gap. This is not sustained 1000+ traffic, MRC/8×8 live, physical GPU/PCIe, or on-wire ACK/SACK. |
| Lifecycle ledger | `experiments/reliability/aggregate.py` can export only observed lifecycle events. Missing physical-retire/reuse operations must remain absent and explicit, not synthesized. |
| Random latency percentiles / p50/p95/p99 | Not reported for deterministic single-sample runs; no fabricated distribution |

## E2-MP — routed64 extension

| Design requirement | Actual evidence / status |
|---|---|
| Existing nine-case baseline rerun and fingerprint check | PASS: fresh 9/9 plus explicitly historical 9/9 recheck |
| Longer multi-message 8x8 network trace | PASS, network-only: 100 repetitions of 64 RTL-exported frames; **not sustained RTL goodput** |
| Single/burst loss and path-skew/reorder sweep | **PASS, network-only**: historical 12/12 package remains intact; its fresh strict revalidation FAILED after two evidence-index tools changed outside the old allowance. A new immutable successor records a four-file evidence-only allowance, preserves the historical failure, reproduces all 12 case artifacts byte-for-byte, and passes standalone validation plus generic E5 validation. Successor harness tests 151/151. No RTL recovery claim. |
| Real routed M11/M3 retry | **BLOCKED**: routed64 is network-only and does not connect MRC RX/M11/M3 |
| RX window/FCT/recovery latency | **BLOCKED**: no RTL RX in routed64 |
| Per-path fairness, queue/drop/mark | PASS from independent raw-event recomputation; scope is network-only |

## E3 — implementation

| Design requirement | Actual evidence / status |
|---|---|
| Real V1/V2/V3 variants | V1 is production `mkTxTop`; V2/V3 are real experiment-local synthesizable derivations with bounded differential semantic equivalence. V0 has bounded frontend differential PASS: seven WQEs / 21 requests, assertions enabled, independent saved-evidence PASS, six RTL negative controls, and a checker-corruption control. A separate 13-WQE / 32-DMA-request workload passes through unchanged M0MessageAdapter/M1/M2/M3 with completions, frames, and commits independently checked and a checker-corruption control. Payload/control SHA verification and cycle/compact-reservation equivalence are excluded. `E3/reports/V0_IMPLEMENTATION_GAP.md` records offsets, experiment-local request-ID/start-PSN ownership, and preserved failures. No B1 software model is substituted and no V0 QPF/fitted result exists. |
| Functional equivalence | V1 3/3 PASS; V2/V3 two workloads plus reset/malformed controls PASS; not cycle-equivalence or formal proof |
| At least one successful Fitter + all-corner STA | **PASS for Fitter + all-corner report completion; timing target FAIL**. V1 seed1: 130,864 ALMs, 205,589 registers, DSP0, default setup WNS −3.699 ns, signed TNS −117016.4 ns², 115,077 failing endpoints, hold +0.009 ns, lowest OOC Fmax 161.32 MHz. V1 seed2: 131,007 ALMs, 209,263 registers, 390 M20K/423,624 bits, DSP/PLL0, setup −4.321 ns, signed TNS −126841.277 ns², 121,855 failing endpoints, hold +0.005 ns, min pulse +0.643 ns, lowest OOC Fmax 146.61 MHz. V2 seed1 long r1: 128,594 ALMs, 207,769 registers, 385 M20K/422,908 bits, DSP/PLL0, setup −4.165 ns, signed TNS −106522.948 ns², hold +0.001 ns, min pulse +0.619 ns, lowest OOC Fmax 150.04 MHz; five-corner setup −4.165/−4.141/−2.460/−2.852/−2.881 ns. Every scoped path-set TNS hits the 100,000-path cap and is labeled truncated, with positive violation magnitude separate from signed endpoint TNS. V2 independent audit `E5/20261223-e3-v2-independent-fit-sta-audit.json` checks 343 non-self artifacts with zero errors and discloses the archive-index self-hash defect. V3 seed1 long r1 completed compile/Fitter/five-corner STA: 131,205 ALMs, 209,072 registers, 473 M20K/434,536 bits, DSP/PLL0, setup −3.758 ns, signed TNS −110678.606 ns², 115,998 failing endpoints, hold 0.000 ns, min pulse +0.624 ns, lowest OOC Fmax 159.80 MHz; five-corner setup −3.758/−3.747/−2.178/−2.524/−2.544 ns, hold +0.021/+0.023/+0.007/+0.007/0.000 ns, Fmax 159.80/160.08/213.77/199.04/198.26 MHz. `E5/20261223-e3-v3-final-fit-sta-audit.json` checks 370/370 artifact hashes. All four completed runs fail 400 MHz. This is not board signoff. |
| At least two fitter seeds | **Completed for V1, both with negative timing**: seed1 r2 and seed2 long r1 each have real Fitter and five-corner STA artifacts. This does not satisfy a successful 400 MHz two-seed comparison; seed2 is independently audited at `E5/20261223-e3-seed2-independent-fit-sta-audit.json`. |
| QP/DMA/window/journal/pipeline/table-mapping scans | Real pipeline variants exist. Production lacks the other top-level synth-time parameters; a real RAM-mapping equivalence variant is not implemented. See `E3/reports/PARAMETER_SCAN_AUDIT.md`. **2026-12-28:** the controlled module-level scaling matrix is now executed, 22/22 points with Fitter + five-corner STA (`E3/scaling/scale-20261226-r1/axis-summary.csv`); slot and DMA axes pass 400 MHz, journal and full-`mkTxTop` QP axes fail. See the continuation section. |
| Area/Fmax/Pareto/scaling figures | **PARTIAL**. Two real V1 seeds, V2 seed1 and V3 seed1 provide four fitted area/tool-reported OOC Fmax observations (V1: 161.32/146.61 MHz; V2: 150.04 MHz; V3: 159.80 MHz), but all fail the 400 MHz target. `E3/{fitted-area,ooc-fmax,setup-slack}.svg` are generated from `figures-input.csv` with an embedded source hash. They are observation plots, not a Pareto frontier, saturation result, or parameter-scaling law; no V0 or incomplete-run points are drawn. |

## E4 — bounded formal

**2026-12-26 update:** the table below is the historical quarantine record and is
kept unchanged. The verified successor `results/experiments/E4/verified-20261226/`
(`experiments/formal/REPORT.md`, `properties.md`, `formal-summary.json`,
`mutation-results.csv`) closes **P1, P2, P3, P4, P5, P6 and P6R** as bounded
safety properties, each with violation UNSAT, reachability SAT, effective-mutant
SAT, Yosys/libz3 agreement and Icarus replay of both SAT models. This supersedes
the "only P4/P6" and "P5 full-overwrite BLOCKED" rows for the stated bounded
domains, and the per-property mutation row is now effective for all seven.
Full-M9 deep unrolling, unbounded liveness and reset/stale-generation safety
remain **NOT MET**. See the 2026-12-26 continuation section below.

| Design requirement | Actual evidence / status |
|---|---|
| Doorbell exactly-once | **NOT MET after SAT-domain re-audit**. P1F/P1H raw SUCCESS are quarantined because the archived sequential domain used a global `initial assume(!RST_N)` conflicting with later active reset constraints. P1S also had an empty assertion block and duplicate `delivered` drivers; P1G had 16 constant-zero driver conflicts. Clean direct-violation development harnesses additionally constrained the address to exactly the BAR base while production accepts offsets below 32, making accepted+delivered reachability UNSAT; corrected-domain r58 reaches accepted, but no raw model shows out_valid=1 followed by delivered>0. r59/r68 out_valid=1 lines are proof constraints, not witnesses. Yosys 0.9 proof/model contradictions (r41/r127/r128/r130) and the lack of an independent sequential solver block acceptance; real-output mutation effectiveness is not established. No accepted+delivered non-vacuity or sequential safety claim exists. |
| Unique/contiguous PSN reservation | **NOT MET after SAT-domain re-audit**. P2S/P2CS/P2F raw SUCCESS are quarantined: their global initial reset assumption conflicts with later active-cycle reset constraints. New direct-sat development successors remain unaccepted until real output mutations yield counterexamples. Input hashes alone do not establish a non-vacuous proof. |
| Ordered flag not before DMA watermark | **NOT MET after SAT-domain re-audit**. P3S/P3F are quarantined for both unread initialized monitor state and the global initial-reset assumption conflict. P3G/P3H/P3I/P3L/P3M development successors are not accepted: the explicit-violation method passes toy controls but real force-valid mutations have not yet produced counterexamples. Historical below-barrier reachability is not a clean final witness. |
| Generation-qualified replay lookup | P4 bounded proof and relevant generation-truncation counterexamples (P4 and immutable post-correction P4-new); input hashes rechecked |
| Ring/queue publish/retire/no overwrite | **BLOCKED**: production `mkRetxSmallQueue3` uses raw `EN_clear > EN_deq > EN_enq` count priority with independently updating pointers/data. Original P5S/P5T shift monitors diverged; 29 immutable follow-up attempts P5U–P5X/P5Z–P5AX also failed to produce a state-aligned monitor proof. These are classified monitor/legal-domain blockers, not accepted DUT counterexamples or SUCCESS. Full queue no-overwrite remains BLOCKED. |
| Retry/journal release/reuse | Isolated P6/4 one-row release seam SUCCESS; full M9 depth64 is UNKNOWN/resource-stopped and full-manager lifecycle remains unproven |
| Relevant mutation for each successful property | **NOT MET**. P4 is effective. New direct output-corruption/force-valid mutants for P1S/P2S/P3S/P1G/P2F/P3F all ESCAPED; P1/P2/P3/P5 old mutants were also ineffective. Escaped mutants are not successful controls. |
| Assumptions/depth/legal domain/input hashes | Present in final post-correction proof directories and independently hash-checked. P2CS/P3S reachability SUCCESS; P1F/P1G accepted+delivered witness attempts remain BLOCKED at the bounded depth, P2W shows request acceptance but not independently forced response visibility, and wrap/reuse non-vacuity remains BLOCKED. |

Yosys registers posedge `assume` cells. Legal/ready/reset assumptions intended to
constrain the current cycle are being moved to combinational blocks. Old logs are
preserved as superseded evidence, not deleted or counted as final acceptance.

## E5/E6 — evidence integrity

| Design requirement | Actual evidence / status |
|---|---|
| Canonical schema, raw-event oracle, hashes, fail-closed status | Implemented; shared checker/plot/index suite **21/21 PASS**, including hash-checked supersession of stale recorded PASS without rewriting raw evidence |
| Loss-without-retry negative control | Present in E2 as EXPECTED_INCOMPLETE |
| Bad connection | Present at `E1/negative-controls/bad-connection/`: expected FAIL, validator exit 1 for missing events/artifact connection. Scope is evidence artifact connection, not an RTL/network connection test. |
| Malformed doorbell | Present in V2/V3 expected-fatal controls |
| Stale generation | P4 generation-truncation mutation has a relevant counterexample |
| Premature Flag/completion | E4 P3 and E2 CQE/retry-order controls; post-correction formal successor pending |
| Frame byte corruption | E1 payload/fingerprint controls and E2-MP payload/send mutation controls |
| Source fingerprint mismatch | Shared/E1/E2 negative controls and saved real source-mismatch CLI run |
| Failure/interruption preservation | E6 register and per-run records; interrupted runs never promoted to PASS |

## 2026-12-26 continuation evidence

New artifacts produced after the tables above. Historical rows are not rewritten;
these entries supersede only the specific gaps they name.

- **E1 credit-pressure/BDP bracket:** `E1/passive-bdp-20261226/passive-bdp-r1.json`
  scans ten legal eight-slot `dma_latency` points with archived harness byte
  snapshots, all E5+domain PASS. First tested degradation of middle-half payload
  endpoint rate together with increased production
  `mkContextChunkSynchronizer` full-with-pending-first fraction occurs at 60
  cycles, bracket **[50, 60]**. Steady rate 627.139 (latency 0/20/50) → 616.809
  (60) → 146.613 bits/cycle (400); production DMA slot high-water 6→8, steady
  slot demand-wait fraction 0.0000 at every point. Sampling on/off and separate
  pristine RTL controls produce byte-identical raw events
  (`E5/e1-passive-20261226/sampling-no-perturbation.json`). E1 suite 61/61.
  Limits: deterministic single configuration, selected M1/M3 FIFO seams only, no
  analytic BDP theorem, no network RTT/physical throughput. The older 100-cycle
  outstanding-8 "no plateau" observation remains true and is not replaced.
- **E2 true active stale-report:** `20261226-stale-active-exact-disk-transaction-r1/r2`
  PASS. Saved header/holes/notification bytes are re-read from disk and
  re-injected into production `Runtime.ingest_report`; the old generation is
  rejected with duplicate counter +1, unchanged cached state and zero new retry
  requests, followed by a real timeout retry and 4/4 CQE. Scope is same
  session/epoch old-seen generation only.
- **E2 real three-contiguous-drop burst:** `20261226-burst3-mixed4-edge-observed`
  PASS (3 drops, 5 real M11 SENT, 5 M3 retry commits, 4/4 CQE), with a no-observer
  control whose 109 external key events match exactly. The earlier code17
  `RX_PENDING_TIMEOUT` path is now explained by per-entry scan aging in
  `m6-pending-burst3-causal.json` (max age 4/3, requeue at 3485/3505, far below
  age 15); it is not claimed as a production fix.
- **E2 physical replay retire/reuse observation:** direct-root rising-edge VPI
  observer plus independent `check_diagnostic.py` PASS; 29 unique replay handles,
  23 real physical slot reuses, terminal allocation bitmap zero, and same-slot new
  generation allocated only after the old handle's retired ACK. This is bounded
  normal-ACK lifecycle evidence, not reset/stale-generation isolation.
- **E2 sustained legacy ns-3 live:** `ns-3-sim/experiments/stream/REPORT.md` and
  `results/stream/verified-20261226/summary.json`. `sustained-1024-20261226-r2`
  PASS: 1024/1024 CQE, 1008 slot reuses, 820 interior CQEs, model 6.870 Gb/s;
  `sustained-320-20261226-r2` PASS (304 reuses, 6.849 Gb/s). Both `r1` runs are
  preserved FAIL. Four point-to-point 100 Gb/s paths, no injected loss, no wire
  ACK, no saturation claim.
- **E2-MP live routed MRC vertical slice:** `ns-3-sim/results/live64/REPORT.md`,
  **15/15 independent PASS**, including real routed M11/M3 retry in
  `single01`/`burst01`/`flat_single01`/`flat_burst01` and eight no-loss runs
  covering 64 distinct paths across resets. Two experiment-private derived bridge
  adaptations are required and are **not** production fixes. `RING_REPORT.md`
  adds ring32a/ring320a bounded continuous reuse on one EV bank. Still NOT MET:
  64 simultaneous sustained paths, sustained goodput under loss, physical replay
  retirement during reset.
- **E3 bounded functional matrix:** `E3-functional-20261226/functional-summary.json`
  reports `functional_matrix_complete: true`, 20 final runs freshly revalidated
  PASS, 98 positive tests and 46 expected-failure controls across DMA capacity
  N=1/2/4/8, QP count 1/2/4 and M3 channel depth. All `timing: NOT_RUN` and
  `overall_E3_acceptance_complete: false`. `E3/scaling/scale-20261226-r1/plan.json`
  holds 22 prepared QPFs (slot register/bram, journal w8/w16, dma 1/2/4/8,
  qp 1/2/4, seeds 1/2) that have **not** been compiled.
- **E3 seed matrix — CLOSED on 2026-12-27.** `v0-seed2-matrix-20261226` was killed
  at 18:20 with the previous session's background tasks; a resume attempt inside
  the agent environment failed at 19:14 with
  `Error (114016): Out of memory in module quartus_fit (18637 megabytes used)`
  because that process tree carries a 16 GiB `RLIMIT_DATA` hard cap (log
  preserved). Re-running in the user's own terminal (`ulimit -d` = unlimited)
  succeeded: V0 seed2 compile finished at 20:38 with 0 errors, and V2 seed2,
  V3 seed2 and V1 seed1 followed at 22:08, 23:30 and 00:56. The audited matrix
  `E3/matrices/matrix-20261226/v1-seed1-matrix-20261226/` now contains **8 runs,
  two seeds for each of V0/V1/V2/V3**, all with real Fitter + five-corner STA,
  343–370 verified non-self artifact hashes per run and identical per-variant RTL
  manifests across seeds. **All 8 runs still fail 400 MHz**: OOC Fmax
  144.65–161.32 MHz, setup WNS −3.699 to −4.413 ns, hold non-negative throughout.
  Per-variant (seed1/seed2) WNS ns and Fmax MHz: V0 −4.203/−3.824,
  149.19/158.13; V1 −3.699/−4.321, 161.32/146.61; V2 −4.165/−3.894,
  150.04/156.40; V3 −3.758/−4.413, 159.80/144.65. The new V1 seed1 run exactly
  reproduces historical `v1-seed1-long-r2` (130,864 ALMs, 205,589 registers,
  WNS −3.699 ns, TNS −117016.4, Fmax 161.32 MHz), a determinism cross-check.
  V0 therefore now has real QPF/Fitter evidence; the earlier "no V0 QPF" row is
  historical.
- **E3 controlled scaling matrix — 22/22 compiled on 2026-12-28.**
  `E3/scaling/scale-20261226-r1/axis-summary.csv` plus 22 `*-result.json` files,
  each with successful Fitter, five corners, 40 path rows and 77 report hashes.
  Registered out-of-context module scope, comparable within an axis only.
  slot register/bram: 4/4 PASS, 502.77–624.22 MHz. DMA capacity 1/2/4/8: 8/8
  PASS, 430.85–458.51 MHz, ALMs 8.4k → 21.6k and M20K 30 → 240 scaling with
  capacity and no monotonic frequency loss. journal w8/w16: 4/4 FAIL,
  222.17–237.59 MHz, +44% ALMs from w8 to w16 with overlapping Fmax ranges, so
  no depth trend. qp 1/2/4 (`mkTxTop`): 6/6 FAIL, 128.30–161.39 MHz, area nearly
  unchanged when QP count drops, so the QP table is not the cause.
  `e3_qp_4_s1/s2` exactly reproduce V1 seed1/seed2. The 400 MHz target is **not
  met**; the limit lies in the retransmission-metadata manager and the complete
  TX datapath, not in slot service or DMA capacity. No board signoff.
- **E4 verified successor:** seven bounded properties as described above.
- **E5 registered checker defect:** `evidence.py` writes
  `payload_goodput_bits_per_ns` equal to the bits/cycle value. Because that field
  is embedded in hundreds of archived oracle/validation files and the live64
  frozen gate, checker behaviour was deliberately **not** changed; verdicts use
  `payload_goodput_bits_per_cycle`. Unified index refreshed to 469 runs,
  `acceptance-inventory.json` still `complete=false`.

## Overall conclusion

The saved evidence supports specific mechanism, model, network-model, and bounded
formal claims. It does **not** support full experimental completion, real hardware
performance, sustained network goodput, full-NIC timing/area, board signoff,
standard MRC interoperability, or unbounded correctness. Unmet rows above must be
closed by new evidence or remain explicitly BLOCKED/NOT MET.
