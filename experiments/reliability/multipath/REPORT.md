# E2-MP 8×8 Multipath Baseline and Network-only Trace Extension

Date: 2026-12-23  
Primary evidence: `results/experiments/E2-MP/20261223-baseline-sustained/run-current/`  
Harness: `experiments/reliability/multipath/`

## 1. Question and method

Can the existing 64-logical-path, two-level ns-3 model replay a current raw-doorbell M0/M1/M2/M3 RTL export without changing packet bytes, preserve exact routing/conservation, expose queue loss/marking, and sustain a longer **network-only** offered-load trace repetition?

The unchanged `ns3/routed64.cc` model was used. A new runner, independent raw-event checker, scoped provenance gate, and canonical JSONL adapter were added under `experiments/reliability/multipath/`. Production RTL and the existing ns-3 harness were not edited.

The topology remains `source -> leaf -> A[0..7] -> B[0..7] -> receiver`: 19 nodes, 81 links, three forwarding hops per delivered packet. The 64 path IDs share source-to-leaf and `B[j]->receiver`; they are not physically disjoint.

## 2. Evidence levels and boundaries

| Level | Evidence in this package | Supported |
|---|---|---|
| Network-only | Fresh routed64 TSV/JSON + canonical `events.jsonl` | Routing, conservation, payload identity, queue/drop/mark observation, fairness |
| RTL TX export | Eight raw-doorbell row simulations, 64 combined frames | Current M0/M1/M2/M3 TX frame generation under recorded source dependencies |
| RTL loopback | Separate existing `integrations/rx` evidence, not rerun here | Not a routed64 claim |
| Live co-simulation | Existing legacy `TestNs3Retx`/GPU controls, not run here | `WIRE_LEGACY_PRIVATE`, not routed MRC retry |

**The 100-copy case is network-only trace repetition, not sustained RTL goodput.** It repeats one 64-frame RTL export 100 times; it does not execute the RTL continuously, feed an RTL receiver, measure application goodput, or close a sender-control loop.

Synthetic ECT is a network-only positive control, not DUT ECN. No on-wire CNP, sender rate/window control, MRC RX, retransmission, FCT, RX-window impact, or recovery-latency claim is made.

## 3. Provenance and validation

The original export's global fingerprint became stale during concurrent experiment work. Two attempts were stopped/rejected and preserved:

- `superseded-export.json`: canonical collector rejected a stale source snapshot.
- `superseded-export-stable-hold.json`: export stopped on coordinator HOLD.
- `blocked-shared-dependency.json`: a later real shared-evidence change blocked fresh execution.
- `run-attempt1-gate-failure/`, `run-attempt2-shared-gate-failure/`: pre-case failures.

The final scoped gate (`scoped_provenance.py`) requires byte-identical production, shared, integration, and retx-runtime dependencies versus the RTL export. Global fingerprint differences are permitted only under unrelated `experiments/` paths and are recorded explicitly. E2-MP network harness files are fingerprinted separately. Any production/shared/integration/retx-runtime change fails closed.

Final package validation:

- Independent routed64 checker: **10/10 cases PASS**.
- Harness mutation/provenance tests: **48/48 PASS**.
- Generic E5 `validate_run`: **PASS**, 51,586 canonical events.
- Independent package validator: **PASS**.
- Historical legacy nine-case recheck: **9/9 PASS**, explicitly not current-source baseline evidence.

See `run-current/manifest.json`, `scoped-provenance-gate.json`, `generic-validation.json`, and `independent-package-validation.json`.

## 4. Fresh nine-case baseline

Three ns-3 RNG runs × three controls, using the current 64-frame RTL export.

| Case | Sent | Received | Dropped | Marks | CE |
|---|---:|---:|---:|---:|---:|
| uncongested run1 | 64 | 64 | 0 | 0 | 0 |
| uncongested run2 | 64 | 64 | 0 | 0 | 0 |
| uncongested run3 | 64 | 64 | 0 | 0 | 0 |
| DUT ECN=0 run1 | 3200 | 907 | 2293 | 0 | 0 |
| DUT ECN=0 run2 | 3200 | 912 | 2288 | 0 | 0 |
| DUT ECN=0 run3 | 3200 | 907 | 2293 | 0 | 0 |
| synthetic ECT run1 | 3200 | 990 | 2210 | 4202 | 945 |
| synthetic ECT run2 | 3200 | 990 | 2210 | 4202 | 945 |
| synthetic ECT run3 | 3200 | 990 | 2210 | 4202 | 946 |

The values reproduce the historical baseline, but this table comes from the fresh current-dependency export and fresh raw events.

## 5. Longer network-only trace repetition

Case: `sustained_trace/congested_synthetic_ect-100copies`; 100 copies, 2 µs repeat period, 1 Gb/s bottleneck, synthetic ECT.

| Metric | Value |
|---|---:|
| Sent | 6400 |
| Received | 1964 |
| Dropped | 4436 |
| RED mark events | 8502 |
| Received CE | 1919 |
| Peak queue occupancy | 22 packets |
| Total enqueued / dequeued | 12292 / 12292 |

This demonstrates sustained **offered-load trace replay and observable congestion**, not sustained RTL throughput.

## 6. Per-path distribution, fairness, queues, and order

All 64 paths have equal offered packet count per copy. Because frame sizes differ, offered-byte Jain fairness is 0.808285 rather than 1.0; this is a property of the exported workload, not a routing failure.

Jain fairness is computed over all 64 paths as `(sum x)^2 / (64 * sum x^2)`.

| Case | Delivered packet Jain | Delivered wire-byte Jain | Inversion pairs | Reorder fraction |
|---|---:|---:|---:|---:|
| uncongested run1 | 1.000000 | 0.808285 | 8 | 0.003968 |
| DUT ECN=0 run1 | 0.472378 | 0.548700 | 9623 | 0.023421 |
| DUT ECN=0 run2 | 0.454247 | 0.515619 | 9402 | 0.022633 |
| DUT ECN=0 run3 | 0.465771 | 0.540680 | 9726 | 0.023672 |
| synthetic ECT run1 | 0.453804 | 0.617460 | 11156 | 0.022788 |
| synthetic ECT run2 | 0.453804 | 0.617460 | 11156 | 0.022788 |
| synthetic ECT run3 | 0.453804 | 0.617460 | 11156 | 0.022788 |
| 100-copy synthetic ECT | 0.438469 | 0.594644 | 22691 | 0.011771 |

Per-path packet/byte arrays, dropped bytes, marks, all 81 link counters, peak occupancy, and delivery-order metrics are in `run-current/validation.json`. Raw TSV files remain authoritative. Queue totals count link traversals, not unique packets.

The measured reorder fraction is relative to ascending repeated trace packet ID. It is a network ordering observation only; no RX window/FCT/recovery-latency effect is inferred.

## 7. Controlled fault and path-skew extension

The original `ns3/routed64.cc` remains unchanged. A separately fingerprinted experiment-local fork, `experiments/reliability/multipath/routed64_faults.cc`, adds deterministic source-injection loss and scheduled send-time skew. New evidence is under `results/experiments/E2-MP/20261223-faults/run/`; baseline evidence was not rewritten.

The extension uses a **recorded narrower provenance gate**, separate from the historical baseline gate. Every production/shared/integration/retx-runtime dependency must match the RTL export except these two coordinator-approved evidence-inventory tools:

- `shared/tools/acceptance_inventory.py`
- `shared/tools/tests/test_acceptance_inventory.py`

They are not imported by RTL export, routed64/common network code, the fork, or checker. Before/after hashes and the rationale are saved in the fault run manifest. Any other dependency difference fails closed. This policy does not alter the baseline package.

### 7.1 Matrix and outcomes

Three seeds × four controls; each case offers the same 64-frame export once. `fault_drop` is a deterministic source-injection terminal event and is counted separately from RED `drop`.

| Control | Injected IDs | Sent | Received | RED drops | Injected drops | Injected wire bytes | Delivery inversions | Reorder fraction |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| no fault | none | 64 | 64 | 0 | 0 | 0 | 8 | 0.003968 |
| single loss | 7 | 64 | 63 | 0 | 1 | 64 | 7 | 0.003584 |
| burst loss | 8, 9, 10, 11 | 64 | 60 | 0 | 4 | 472 | 8 | 0.004520 |
| path skew 200 ns/level1 index | none | 64 | 64 | 0 | 0 | 0 | 63 | 0.031250 |

All three seeds produced the same counts and ordering metrics. The burst payload loss is 392 bytes. The single loss removes 44 payload bytes. Exact fault identities/timestamps and per-path outcomes are in `20261223-faults/run/validation.json`.

Path skew uses `(pathId % 8) * 200 ns` added to the planned send timestamp. It creates 42 unequal-time send-order inversion pairs versus 16 in the no-fault control, and increases observed delivery inversions from 8 to 63. Routes, TTL delta, destination, payload bytes, and packet conservation remain independently checked. This is a controlled network send-skew/reorder observation, not an RX-window/FCT/recovery-latency result.

### 7.2 Fault-package validation

- Harness tests: **145/145 PASS**, including missing/extra fault drops, wrong reason, wrong skew timestamp, RED/fault separation, and recorded provenance allowance.
- Independent checker: **12/12 cases PASS**.
- Generic E5 `validate_run`: **PASS**, 1,538 canonical events.
- Standalone independent fault-package validator: **PASS**, rereads preserved raw TSV/config without executing ns-3, recomputes all 12 cases, verifies every listed artifact/harness hash and the recorded provenance gate, and cross-checks the saved validation. Output: `20261223-faults/run/independent-package-validation.json`.
- Validator negative tests: missing artifact, changed artifact hash, false RTL claim, and saved-validation mismatch all fail closed. Full harness suite: **149/149 PASS**.
- Raw TSV, JSON summaries, config, source/harness hashes, build binary, logs, and canonical `events.jsonl` are preserved in the new run directory.

### 7.3 Strict rerun failure and immutable successor

The original fault package at `20261223-faults/run/` remains an immutable historical **PASS** under its original two-file extension allowance. A later standalone strict rerun failed closed because two additional evidence-index tools changed after export:

```text
shared/tools/experiment.py
shared/tools/tests/test_experiment_index.py
```

The failure output and log are preserved at:

- `20261223-faults/run/strict-rerun-failure.json`
- `20261223-faults/logs/strict-rerun-failure.log`

Dependency-closure inspection verified these are evidence-index-only files: `shared/tools/experiment.py` implements experiment run creation/validation/indexing, and `test_experiment_index.py` tests that indexer. No routed64/common network source, M0–M3 RTL export code, shared runner/BFM/model, fork, or checker imports either file. Searches found no references in the ns-3 execution tree or TX integration execution closure. The historical allowance was not broadened.

A new immutable successor package was created at `20261223-faults-successor/run/` with a **successor-only** recorded gate. It permits exactly the four evidence-tool differences below; every actual RTL/network dependency remains byte-identical to export.

| File | Export SHA-256 | Successor-current SHA-256 |
|---|---|---|
| `shared/tools/acceptance_inventory.py` | `dc2596291e2cebb7a7f9ad738362bf42dcf97cf95e61769cff71e4f341661968` | `e736615998e485b7d0e1fd70104b3f4c271cddc7ed27b4714a32d62a5543b2e2` |
| `shared/tools/experiment.py` | `edcbb004cb9148e0e230c2fd12220e9179832335b9b9214b384033a728c5660b` | `4afcea88e418f4945bf3d590d510215a88f1a7aa7ef16cea0212ff9c0bfb76c7` |
| `shared/tools/tests/test_acceptance_inventory.py` | absent | `f7bd09cfa8d761cfd5283fb81fee8efec8ea72e8c162ade225e209b8e1ffa975` |
| `shared/tools/tests/test_experiment_index.py` | absent | `8b8ad003b0451c4e27aec2238bd193444cac0724e619aa94eaf75861001c694f` |

Successor aggregate production fingerprint: export `f59588496862896bf6599336baeaf80e1b4a6682e9a6c56d9a995e6bd0408580`; current `52e58783d6c01594d462fe6de65af16cf9babf336bbe8c170949a35cbf641281`. Global export fingerprint `5d663415b8b807f12c6f418d2f1f6ff440d7730d5bb0c0159b115f42dab04a76`; successor global fingerprint `7b466a03afbab64f914d279dfb1f459aab37e1453831f880783615e80d6d7565`. All other global differences are unrelated experiment-local files and are enumerated in the successor manifest.

Successor results:

- **12/12 bounded cases PASS**, with every case report and independent metric identical to the historical fault package.
- Standalone raw-evidence validator: **PASS**, 12 cases recomputed and saved validation cross-checked.
- Generic E5 `validate_run`: **PASS**, 1,538 canonical events.
- Harness suite: **151/151 PASS**, including successor allowance and actual-dependency rejection tests.
- Exact independent output: `20261223-faults-successor/run/independent-package-validation.json`.

The historical strict-rerun failure remains a failure; the successor is new evidence, not a relabeling of the old package.

## 8. Recovery coverage and remaining blockers

| Required extension | Status | Reason |
|---|---|---|
| Controlled single-packet loss | **PASS, network-only** | Experiment-local source injection; no retry |
| Controlled burst loss | **PASS, network-only** | Four contiguous injected IDs; no retry |
| Controlled path-skew/reorder | **PASS, network-only** | Planned send shifts and observed delivery order checked |
| Real M11/M3 retry recovery over routed64 | **BLOCKED** | routed64 is network-only and does not connect MRC RX/M11/M3 |
| RX window/FCT/recovery latency | **BLOCKED** | No RTL RX in routed64 |
| Per-path fairness + queue/drop/mark | **PASS** | Raw-event independent metrics |
| Longer multi-message network trace | **PASS, network-only** | 100 × 64 repeated frames |

No network-only retry counter was substituted for real M11/M3 recovery. Existing live Retx/GPU controls use `WIRE_LEGACY_PRIVATE` and cannot be relabeled as routed MRC retry evidence. The fault extension demonstrates controlled network impairment only.

## 9. Reproduction

```bash
source /home/ziheng/rdma-ji/ns-3-sim/env.sh
PYTHONPATH=/home/ziheng/rdma-ji/open-rdma-rtl/shared/python:/home/ziheng/rdma-ji/open-rdma-rtl/experiments/reliability/multipath \
/home/ziheng/.venvs/rdma-cocotb2/bin/python3 \
  /home/ziheng/rdma-ji/open-rdma-rtl/experiments/reliability/multipath/validate_package.py \
  /home/ziheng/rdma-ji/open-rdma-rtl/results/experiments/E2-MP/20261223-baseline-sustained/run-current
```

The runner supports fresh execution and `--finalize-existing` for revalidating preserved raw cases without rerunning the network. Finalization never fabricates a missing source snapshot; the original execution manifest is retained.

Fault-extension reproduction:

```bash
source /home/ziheng/rdma-ji/ns-3-sim/env.sh
/home/ziheng/.venvs/rdma-cocotb2/bin/python3 \
  /home/ziheng/rdma-ji/open-rdma-rtl/experiments/reliability/multipath/run_faults.py \
  --export /home/ziheng/rdma-ji/open-rdma-rtl/results/experiments/E2-MP/20261223-baseline-sustained/m0-mrc64-current \
  --output /home/ziheng/rdma-ji/open-rdma-rtl/results/experiments/E2-MP/<new-run-directory>
```

For the recorded successor policy only, add `--successor`; this does not change the historical extension gate. Independent fault-package recheck (does not rerun network cases):

```bash
/home/ziheng/.venvs/rdma-cocotb2/bin/python3 \
  /home/ziheng/rdma-ji/open-rdma-rtl/experiments/reliability/multipath/validate_fault_package.py \
  /home/ziheng/rdma-ji/open-rdma-rtl/results/experiments/E2-MP/20261223-faults-successor/run \
  --output /home/ziheng/rdma-ji/open-rdma-rtl/results/experiments/E2-MP/20261223-faults-successor/run/independent-package-validation.json
```

## 10. Harness file index

- `runner.py`, `checker.py`, `test_checker.py`: original baseline/trace runner and independent checker.
- `collect_scoped.py`, `scoped_provenance.py`, `test_scoped_provenance.py`: baseline and recorded extension provenance gates.
- `validate_package.py`: independent baseline package validation.
- `routed64_faults.cc`: experiment-local controlled source-loss/path-skew fork.
- `run_faults.py`: bounded 12-case fault/skew matrix runner and E5 package writer.
- `test_fault_checker.py`: fault identity, timestamp, loss-separation, and skew mutation tests.
- `validate_fault_package.py`, `test_validate_fault_package.py`: standalone raw-evidence fault-package revalidation and fail-closed negative tests.
