# E1 report: same-semantic submission paths

## 1. Question and evidence boundary

E1 asks how producer/NIC control work changes when full-WQE construction is
moved to the NIC, and what startup/throughput behavior is observable in the
current RTL. The package separates **model-only B0/B1** from **RTL-only B2**.
No model latency is subtracted from RTL latency as if both were hardware.

Tools: Python 3.10.12, cocotb 2.1.0, BSC 2025.01.1, Verilator 5.048. Model clock
is 2 ns/cycle. Git commit at capture: `7955923fc0a2ec5a0cad4fb85e14509e69f51d0a`,
with a dirty working tree. Exact active-source and harness maps are stored in
each run's `source-manifest.json` and `manifest.json`.

## 2. Baselines and frozen schema

`experiments/submission/model_wqe.py` freezes a first-party, explicitly
**non-standard** 128-byte, 8-byte-aligned little-endian WQE. The module
docstring and `schema()` specify every field offset, width and provenance:
identity (QPN/slot/request/debug), payload length/PMTU/derived PSN count, start
PSN/remote key, local/remote addresses, control/payload SHA-256 fingerprints,
and reserved zero bytes. It is not an InfiniBand/RoCE WQE.

B0 constructs in host memory; B1 constructs in GPU memory. Both then:

1. write 16 × 8-byte WQE stores (128 bytes);
2. copy the complete 128-byte WQE to a NIC-resident ring (`host_transfer` or
   `gpu_transfer`, default 128 bytes/cycle);
3. write an 8-byte dbrec and 8-byte doorbell;
4. have the NIC independently fetch all 128 bytes (default 8 × 16-byte reads)
   and decode it (default 8 cycles).

All copies are counted in `control_operation`; there is no uncosted free host or
GPU copy. Producer construction is 20 declared abstract instructions/request.
Digest operands are workload metadata; hash execution time is not modeled.
These are model accounting assumptions, not measured CPU/GPU instructions.

All paths share `RequestSpec`, `semantic_request()` and `dma_chunks()`.
Normalization is recorded in each manifest: slot 0, one 4-KiB-aligned local
lane, one remote lane/key. Slot-ID/MR/PTE lookup diversity is not covered.

### DMA split boundary

The canonical model splits at 1024-byte and 4-KiB boundaries. Production M0
`PhysicalDmaBurstSplitter` uses its own 1024-byte-window rule. At the normalized
4-KiB-aligned lane used by every E1 case, the two rules coincide exactly; the
16-KiB case is 16 × 1024-byte chunks. General unaligned-address equivalence is
**not** claimed. B2 validates every actual DMA address/length/chunk sequence and
full frame bytes independently.

## 3. Actual executed coverage

### B0/B1 model-only

The bounded single-factor matrix contains 48 configurations per path, **96 runs
total**, all independently revalidated PASS. It is not the full Cartesian
product.

* 32/128 messages; 64/1024/4096/16384-byte payloads.
* QP 1/2/4; DMA outstanding 1/2/4/8.
* DMA latency 0/20/100 cycles; in-order/reverse-batch; no/bounded stall.
* NIC full-WQE service sensitivity: fetch 8/16/32/64/128 bytes/cycle × decode
  1/4/8 cycles, identical for B0 and B1.
* Additional combined latency × outstanding points at 1 KiB, QP1, 32 messages,
  in-order, no stall: 12 configurations per path (24 runs), included in the 96.

Machine-readable results: `matrix/submission-comparison.{csv,json}`,
`matrix/matrix-status.json`, `matrix/revalidation.json`.

### Combined aggregate and evidence levels

The root-level `submission-comparison.{csv,json}` combines **129 validated PASS
rows**: 48 B0 model-only, 48 B1 model-only and 33 B2 RTL-only. It was produced by
`experiments/submission/tools/combine_e1.py` without rerunning simulations;
every source run was revalidated before inclusion. The source matrix aggregates
remain unchanged. `submission-comparison-manifest.json` records the combined
SHA-256 and both source-aggregate hashes.

Each row explicitly carries `implementation` and `evidence_level`. Missing
measurements remain null/BLOCKED and are never zero-filled or inferred from the
other evidence level. B0/B1 absolute model cycles and B2 RTL cycles must not be
subtracted as a hardware comparison. Combined plots in `plots/` are generated
only from this combined validated aggregate, carry its SHA-256, and directly
label the model-only versus RTL-only distinction.

### B2 RTL-only

Validated full M0→M1→M2→M3 RTL matrix: **33/33 runs PASS**, independently
revalidated with E5 and E1 checks in `b2-matrix-r2/`. Coverage is a bounded
single-factor design plus combined latency/outstanding points, not the full
Cartesian product:

* 32/128 messages; 64/1024/4096/16384-byte payloads.
* QP 1/2/4; DMA outstanding 1/2/4/8.
* DMA latency 0/20/100 cycles; in-order/reverse-batch; no/bounded stall.
* 12 combined latency × outstanding points at 1 KiB, QP1, 32 messages.

The single-owner observer was first validated on 1-KiB and 16-KiB pilots, then
used for every matrix run. Actual request IDs, `dmaSeq`, `isFirst/isLast`, DMA
addresses/lengths, complete frame bytes, PSNs and whole-message payload hashes
are checked; no B2 value is inferred from B0/B1. The earlier 16-KiB BLOCKED and
failed matrix directories are retained as historical evidence.

## 4. Endpoints and units

* `doorbell_accepted`: B2 exact decoder-input RDY/EN edge; B0/B1 modeled
  producer-to-NIC acceptance.
* `request_accepted`: B2 post-M0 request seam tee, not internal decoder state;
  B0/B1 completion of full-WQE fetch/decode.
* `dma_req_first/beat/last`, `dma_cpl_first/beat/last`: abstract DMA handshakes.
* `payload_first/beat/last`: payload handshakes. `payload_last.bytes` is the
  whole-message size; `payload_sha256` is the whole-message hash.
* `tx_commit`: M3 channel-buffer admission, not MAC/ACK.
* `control_operation`: counted instructions/stores/reads with units.

All times are integer model cycles. `tx_eof` is a local M3 egress event, not wire
EOF or RTT. No RX/CQE endpoint is present in this B2 wrapper.

## 5. Results that are supported

### Counted control work (default model service)

Per request, B0 and B1 each count 55 operations and 400 control bytes in the
aggregate's declared categories: 20 construction instructions, 16 WQE stores,
one 128-byte producer→NIC transfer, one dbrec, one doorbell, eight NIC dependent
reads and eight decode instructions. B2's RTL pilot emits one modeled 8-byte raw
doorbell operation/request and no full-WQE/dbrec/NIC-fetch operations. This is a
**control-accounting** result, not a hardware instruction/timing result.

### Model sensitivity

At the default 32-message/1-KiB/QP1/outstanding4/latency20 point, B0 and B1 have
identical modeled doorbell→request latency (15 cycles) and doorbell→last-payload
latency (44 cycles), as expected from their identical NIC service schedule.
Changing only NIC fetch/decode service changes modeled latency: the frozen
sensitivity runs cover 1–23 cycles doorbell→request. This demonstrates that the
model latency is an explicit function of service assumptions, not a universal
architectural advantage. The combined sweep shows goodput falling at 100-cycle
DMA latency, with the amount depending on outstanding depth. All points,
including slower ones, are retained.

### B2 RTL correctness for the executed matrix

The 33/33 bounded B2 matrix independently verifies request identity, DMA
addresses and lengths, complete expected frame bytes, PSN/packet indices and
whole-message payload fingerprints. E5 `validate_run` and the E1 domain checker
both PASS for every case. This supports mechanism functionality for the executed
bounded cases, not full Cartesian or physical performance coverage.

## 6. Independent checker and negative controls

`tools/e1.py` recomputes from raw events and checks exact message sets, semantic
fingerprints, DMA tuples and last markers, whole-message payload hashes,
PSN/packet-index sets, control counts, and frozen source/harness map/hash
consistency. Historical runs are not compared with today's source or harness;
`require_current_source` and `require_current_harness` are separate explicit
gates. Original harness bytes are verified only when an archived
`harness-snapshot/` is supplied. The 129 historical runs did not archive their
original harness bytes, so their revalidation establishes frozen-map identity
and raw-event correctness, **not byte-level reproduction**. This boundary is
recorded per run in `domain-revalidation.json` and collectively in
`historical-domain-revalidation.json` (129/129 PASS, zero byte-level snapshots).
New B2 and metrics runners archive exact harness bytes for future runs.

`test_e1_checker.py` rejects dropped doorbells, dropped DMA events, modified
payload bytes, modified payload fingerprints, wrong request fingerprints,
wrong source fingerprints, inconsistent frozen harness maps, corrupted archived
snapshots and missing multi-chunk last markers. It also verifies that a
legitimately changed current harness does not invalidate frozen historical
evidence unless current-harness matching is explicitly requested, and proves
idempotent `validate_run`. Model tests cover codec corruption/truncation, wrong
fingerprints, nonzero/wrapping PSNs, DMA gating, reverse batches, stalls and
service sensitivity.

Current test status: checker controls 15/15 PASS; full E1 suite **52/52 PASS**.
A saved synthetic bad-connection
negative control is expected FAIL and is rejected for a missing `events.jsonl`
artifact connection; its raw validator log and exit code are under
`negative-controls/bad-connection/`. It is classified as
`evidence_class=synthetic-negative-control`, not RTL evidence; the metadata
correction is audited in that directory's `metadata-correction.json` and the
experiment index carries the same non-RTL classification.

## 7. Plots

`matrix/plots/*.svg` and `b2-matrix-r2/plots/*.svg` are generated by
`tools/plot_e1.py` solely from validated aggregate rows. The categorical palette
is the dataviz-validated blue/orange/aqua set; the palette validator passes all
hard gates, with contrast WARN for orange/aqua relieved by direct labels and the
CSV table view. Charts use one axis, 2 px lines, >=4 px markers, neutral text and
no dual axis. The faceted DMA latency plot and the B2 latency plot were opened
and inspected for geometry/labels. Each SVG embeds its source data as a JSON
comment.

## 8. Failures and limitations retained

* First B2 full-M3 C++ build was slow; a pilot was stopped and later resumed.
* Harness syntax, PipeIn/PipeOut direction, config-field naming, PTE alignment,
  Bit-to-int comparisons and JSON scalar issues were fixed iteratively. Logs
  remain under `pilot/b2/simulation.log`.
* The 16-KiB observer initially desynchronized after a final DMA burst. The
  original log was accidentally truncated by a same-directory rerun; the exact
  assertion and ordering trace are preserved in
  `pilot/b2-16k-failed-observer-preserved/failure-record.md`.
* Two experiment-local observer defects were isolated and fixed without changing
  production RTL or expected semantics: (1) independent sampling of a shared
  source FIFO by the probe and `mkConnection` could duplicate/skip bursts under
  rule urgency; a single forwarding rule now owns source dequeue and both
  destination enqueues atomically; (2) `dmaMessageDonePipeOut` was initially
  undrained, filling after about 16 messages and stalling M3. A dedicated
  consumer now drains it and logs real `wqeTag/length/chunkCount`; it is not
  counted as a control transaction or separate completion metric. All failed
  matrix and pilot directories remain preserved.
* The PSN unit-test failure was a test expectation bug: it compared against a
  separate nonzero-start request while simulating a zero-start workload. The
  model already emitted reserved startPSN+index. Corrected tests include direct
  nonzero and `0xFFFFFE` wrap cases; history is in `pilot/model-tests.log`.
* B0/B1 are deterministic software models, not RTL/CUDA/PCIe/MAC/board tests.
  No producer overlap, cache/coherence, physical transaction overhead,
  network/RX/ACK or CQE is modeled.
* B2 request acceptance is observed after M0 construction, not at an internal
  decoder handshake. The wrapper adds observation FIFOs; production RTL is
  unchanged.
* The B2 matrix establishes correctness and model-cycle behavior only for the
  executed bounded cases. It does not establish physical NIC/GPU/PCIe/MAC
  performance, full Cartesian coverage, production FIFO occupancy or stall
  cycles. Accepted-doorbell II/full-window rate are producer-side observables,
  not decoder-internal II or wire goodput. The test-side abstract DMA
  outstanding high-water is recorded; production FIFO occupancy/stall-reason
  seams are BLOCKED. The 100-cycle latency sweep is executed, but a distinct
  BDP capacity boundary is not separately instrumented.

## 9. Supported and unsupported claims

Supported: the frozen model's counted control operations/bytes; explicit NIC
service sensitivity; real B2 RTL request/DMA/packet correctness for the executed
33-case bounded matrix; producer-side accepted-doorbell II/full-window rate and
test-side abstract DMA high-water for those cases; checker rejection of the
listed negative controls.

Unsupported: real GPU/CPU instruction cost, PCIe transaction timing, physical
NIC latency/throughput, network/RX/ACK behavior, CQE correctness in this wrapper,
standard IB/MRC interoperability, slot/MR/PTE lookup scaling, general unaligned
DMA-split equivalence, production FIFO occupancy/stall-reason cycles, a distinct
BDP capacity boundary, full Cartesian or physical performance coverage, and any
comparison to H20/CX-7/IBGDA/commercial RNICs.

## 10. Reproduction

```sh
cd /home/ziheng/rdma-ji/open-rdma-rtl
export PATH=/home/ziheng/rdma-ji/open-rdma-rtl/shared/tools/verilator_helpers:/home/ziheng/.local/opt/rdma-sim/bin:$PATH
export PYTHONPATH=/home/ziheng/rdma-ji/open-rdma-rtl/shared/python
PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
BSC=/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc
make preflight PYTHON="$PYTHON" BSC="$BSC"
"$PYTHON" -m unittest discover -s experiments/submission -p 'test_*.py' -v
"$PYTHON" experiments/submission/tools/run_matrix.py
"$PYTHON" experiments/submission/tools/e1.py aggregate --root results/experiments/E1/matrix
"$PYTHON" experiments/submission/tools/plot_e1.py --root results/experiments/E1/matrix
"$PYTHON" experiments/submission/tools/run_b2.py --config <config.json> --out <new-run-dir>
```

`run_matrix.py` refuses to overwrite existing case directories; use a new
output root for reruns. B2's first full-M3 C++ build takes roughly ten minutes
in this environment; reuse the compiled experiment-local build for subsequent
cases.

## 11. Remaining work and successor boundaries

Production FIFO high-water remains **BLOCKED**. Active production interfaces
expose ready/notFull and handshakes, but not internal FIFO depth or stall-reason
state. A wrapper seam cannot reconstruct an individual production FIFO's
occupancy; no such inference is made.

A distinct 100-cycle BDP capacity boundary remains **BLOCKED** beyond the
supported abstract outstanding window 1/2/4/8. The completed successor sweep in
`metrics-bdp-r3/` measures goodput 72.496/139.142/249.661/347.671 bits per cycle
at outstanding 1/2/4/8. It is monotonic with no adjacent-point plateau, so
saturation and an exact boundary are not established. The test-side DMA
high-water reaches 1/2/4/8 and input-blocked cycles fall 3100/1367/517/78.
Wrapper request/context/chunk forwarding blocked cycles are separately recorded
but are not production FIFO occupancy or stall-reason metrics. Exact results,
raw artifacts, O0 build override, and preserved failures are documented in
`metrics-bdp-r3/STATUS.md`. The original derived analysis selected the wrong
wrapper scope and reported empty wrapper metrics; it is preserved. Corrected
`analysis-r2` summaries use the actual raw `wrapper_seam_only` scope, match the
values above, and have explicit raw-scope and plateau unit controls.

Metrics figures are generated only from
`metrics-bdp-r3/metrics-bdp-summary-analysis-r2.json` (SHA-256
`5c98d702ba21873a5dcf1b71e5fcec9228ad6af4c9bd38497640c42c15039d9a`)
using `shared/tools/plot_aggregate.py` conventions. Figure paths and hashes are
recorded in `metrics-bdp-r3/plots/metrics-figures.json`:

- `metrics-bdp-r3/plots/goodput-vs-outstanding.svg` —
  `5489bf855b187bd9b3307ba6d4ece1cbaf613a44b46db3442b0d38363481c644`
- `metrics-bdp-r3/plots/test-side-blocked-vs-outstanding.svg` —
  `6c4a43682715df6e766bd5e8a8ffffb5a4e04be934eb67b87bea539e7ccdfc1e`
- `metrics-bdp-r3/plots/wrapper-blocked-vs-outstanding.svg` —
  `2821a952eacf22a98abdd09b0bc46b66372c5b73a94055319f3b8e2f9fc45dfd`

All three label RTL-only/model-cycle/test-side scope, state that no saturation
or exact BDP boundary is established, and embed the corrected aggregate
filename and full SHA-256. The single-series palette passes all dataviz checks;
SVG structure and layout were inspected.

### 2026-12-24 independent revalidation and observability audit

The four authoritative `metrics-bdp-r3` raw runs were independently revalidated
from `events.jsonl` with both E5 `validate_run` and E1 `domain_check` using the
mandatory normalized workload. **4/4 PASS**, including exact archived harness
snapshot byte verification. Recomputed goodputs, high-water and blocked-cycle
counts match the table and aggregate above. The initial audit used an
unnormalized workload and falsely flagged request fingerprints; that failed
auditor output is preserved rather than deleted. Evidence and the precise
normalization correction are in
`results/experiments/E5/e1-completion-20261224/`.

A source-level observability audit found 32 genuine production M3
`*_fifo_occupied` counters in the generated Verilator hierarchy (channel
packet/frame/assembly/payload-write/placement/egress and scheduler
admission/commit/config/control/first-desc/no-path queues). These are actual
occupancy state, not ready/notFull inference. They are only a subset: M0/M1 FIFO
depth, M2 packet queues and the M3 `mkSizedBypassFIFOF` payload FIFOs are not
exposed by the active production interfaces. No values from this partial seam
are presented as complete production FIFO high-water. M1's active-message,
free-slot and installed-context masks would require a production interface
change or a reconstructed top; neither was accepted as proof of the unchanged
production chain.

The BDP domain was also checked against the frozen driver schema and production
M1 resource widths: abstract outstanding is legally restricted to 1/2/4/8, and
production M1 has eight DMA slots/completion contexts. Outstanding 8 is already
the supported physical resource limit. The measured rate remains strictly
increasing at the last point, so **no plateau, saturation, or distinct capacity
boundary is established**. Increasing the test-side window above 8 would be an
unsupported configuration, not a new RTL capacity experiment. Production FIFO
occupancy/stall-reason and the distinct BDP boundary remain explicitly BLOCKED
for these interface/source reasons; no new simulation, inferred occupancy, or
fabricated boundary was introduced.

E1 unit tests remain 52/52 PASS and `make preflight` PASS after this audit. Logs
and the independent validation JSON are archived under
`results/experiments/E5/e1-completion-20261224/`. Full short/negative regressions
are owned by the coordinator's acceptance run, not duplicated here.

Verification scope summary (2026-12-24):

* Revalidated against raw artifacts: the four `metrics-bdp-r3` E5 PASS records,
  all exact archived harness snapshots, E1 raw request/DMA/frame semantic checks,
  and the reported goodputs/high-water/blocked-cycle values. The existing
  **33 B2 matrix-r2 cases were also independently revalidated 33/33 PASS with
  both E5 integrity and the E1 domain oracle**, including raw aggregate values;
  their frozen harness-map hashes are consistent, but **0/33 archived harness
  byte snapshots** exist. The combined 129-row JSON/CSV aggregate has 129/129
  matching source rows (96 model, 33 RTL), matching source/combined SHA-256
  records and no RTL lineage mismatch. The 96 B0/B1 model runs were not
  re-executed by the B2 oracle; their E5/lineage verification is separate.
  Evidence is in `results/experiments/E5/e1-completion-20261224/`
  (`b2-matrix-independent-validation.json`). The earlier 33/33 domain PASS claim
  is now independently confirmed, while its byte-reproduction boundary remains.
* New gaps closed: independent raw-event confirmation of the four BDP successor
  runs and 33 B2 matrix cases, combined-aggregate source/hash lineage, and a
  precise source-level explanation of which FIFO state is and is not observable.
  The report's broad "interfaces expose no FIFO depth" wording is
  qualified: 32 real M3 occupancy counters exist, but complete chain occupancy
  remains unavailable.
* Still BLOCKED: complete production FIFO high-water/stall-reason cycles and a
  measured BDP saturation/capacity boundary. Outstanding 8 is the supported
  production resource maximum and its goodput has not plateaued. No old run
  evidence was overwritten and no unsupported PASS was added.

Extend to full Cartesian, slot/MR/PTE diversity, general unaligned DMA splits,
RX/CQE and physical GPU/PCIe/MAC/network measurements only with new real
evidence. Preserve all failed and superseded runs.

Completed cleanup: the stale model-test event selector is fixed; the matrix
runner and B2 runner refuse to overwrite existing evidence; every SVG embeds the
source aggregate SHA-256. Final E1 suite is 52/52 PASS and preflight passes.

## 2026-12-26 passive BDP boundary continuation

New evidence under `results/experiments/E1/passive-bdp-20261226/`
(`passive-bdp-r1.json`, `passive-bdp-r1.csv`, per-run events/logs,
`plots/passive-bdp-r1-figures.json`) closes the previously BLOCKED **independent
credit-pressure / BDP boundary bracket** within the legal eight-slot
configuration, without changing production RTL or increasing outstanding beyond
its supported maximum. Ten deterministic normalized QP1 128 × 1024 B runs scan
`dma_latency` 0/20/50/60/65/70/75/100/200/400 cycles; all ten are E5 + domain
PASS with archived harness byte snapshots (`byte_level_reproduction: true`).
`steady_payload_bits_per_cycle` is the middle-half payload endpoint rate;
`sync_full_pending` is the production `mkContextChunkSynchronizer`
active-ID full-with-pending-first fraction in that same steady interval.

| Latency (cycles) | steady payload bits/cycle | relative to 0 | production DMA slot high-water | steady slot demand-wait fraction | sync full-with-pending-first fraction |
|---:|---:|---:|---:|---:|---:|
| 0 | 627.139 | 1.0000 | 6 | 0.0000 | 772/836 (0.9234) |
| 20 | 627.139 | 1.0000 | 6 | 0.0000 | 772/836 (0.9234) |
| 50 | 627.139 | 1.0000 | 8 | 0.0000 | 772/836 (0.9234) |
| 60 | 616.809 | 0.9835 | 8 | 0.0000 | 786/850 (0.9247) |
| 65 | 601.248 | 0.9587 | 8 | 0.0000 | 808/872 (0.9266) |
| 70 | 574.877 | 0.9167 | 8 | 0.0000 | 848/912 (0.9298) |
| 75 | 550.723 | 0.8782 | 8 | 0.0000 | 888/952 (0.9328) |
| 100 | 445.823 | 0.7109 | 8 | 0.0000 | 1112/1176 (0.9456) |
| 200 | 265.328 | 0.4231 | 8 | 0.0000 | 1912/1976 (0.9676) |
| 400 | 146.613 | 0.2338 | 8 | 0.0000 | 3512/3576 (0.9821) |

The first tested latency with lower middle-half endpoint rate than latency 0
**and** increased production synchronizer full-with-pending-first fraction is
60 cycles, bracketed at [50, 60] cycles. Production FIFO occupancy and
stall-reason local counters are recorded per run in `fifo_metrics` for the
selected M1/M3 seams, and `production_dma_slot_high_water` reaches 8 at
latency 50 while `steady_slot_demand_wait_fraction` stays 0.0000 at every
point, so the DMA scheduler free-slot gate is not the sole cause.

Sampling perturbation control (`results/experiments/E5/e1-passive-20261226/sampling-no-perturbation.json`):
128-message raw events are byte-identical (`6eef1246...df`) across
sampler-enabled, sampler-disabled and separately built untouched pristine RTL
controls. E1 unit suite 61/61 PASS (`e1-unit-r3.log`), `make preflight` PASS.

**Limits retained:** deterministic single configuration, no analytic BDP
theorem, no inferred network RTT/physical throughput, not all production FIFOs
covered, and local full/wait cycles are not exclusive global causal stall
attribution. The earlier 100-cycle r3 outstanding 1/2/4/8 runs still do not
show a plateau; this continuation brackets credit-pressure onset by injecting
latency instead of changing outstanding. No historical FAIL or BLOCKED record
was rewritten.

