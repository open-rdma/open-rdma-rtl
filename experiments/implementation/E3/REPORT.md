# E3 implementation report — current partial completion

## Continuation verification (2026-12-24)

See `results/experiments/E3/reports/VERIFICATION_20261224.md` for the independent
raw-artifact audit and new V0/DMA work. In brief: the saved V0 frontend and
downstream positive evidence was recomputed PASS, all six sealed negative
controls were verified, source fingerprints matched, and the four completed
V1/V2/V3 raw Fitter/STA reports confirmed successful fits with negative
400 MHz timing. A real controlled V0 seed1 project `v0-seed1-long-r1c` was
launched under a two-hour bound; no V0 fitted metric is claimed before its raw
reports are archived. Coordinated experiment-local DMA-outstanding 1/2/4/8
sources now elaborate under BSC with assertions, but functional equivalence and
timing are not yet claimed. QP/window/BRAM/journal and missing seeds remain
incomplete; overall acceptance is still not complete.

## Honest status

**The complete E3 matrix is NOT complete.** The real V1 M0–M3 production TX
passed functional regression. Later serial long runs completed real Fitter and
five-corner STA for V1 seed1, V1 seed2, V2 seed1, and V3 seed1. **All four fail
the 400 MHz target**; their negative values are recorded below without
best-seed selection. No Quartus job is currently active. V2/V3 bounded
differential semantic equivalence passed. The V0 seven-WQE fetch/decode/split
frontend now has **bounded differential PASS** at its `TxDmaReadRequest` seam,
independently checked, with six RTL negative controls and a checker-corruption
control. A separate 13-WQE workload also passes through unchanged
`M0MessageAdapter` and M1/M2/M3, with 32 independently checked DMA requests,
completions, frames, and commits. V0 has no QPF, Fitter, or timing result. No value is inferred from synthesis or
copied from legacy RX.

## What is actually implemented

- Real unmodified production `mkTxTop` (V1: M0 doorbell decode, NIC-side compact
  request construction, M1 DMA, M2 packet assembly, M3 scheduler).
- Real experiment-local V2/V3 variants under `experiments/implementation/variants`:
  V2 uses query depth 1 / pipeline FIFO depth 2 / zero snapshot stages; V3 uses
  query depth 4 / pipeline FIFO depth 4 / two registered snapshot stages.
- Identical experiment-local `e3_tx_benchmark` wrapper for V1/V2/V3: every
  non-clock port is registered and top-level port names/directions/widths match
  exactly; internal paths remain timed. Scope is M0–M3 OOC, not full-NIC.
- Device `AGIB027R29A1E2VC`, Quartus Pro 25.1.0 Build 129 Patch 0.36, 2.500 ns
  clock, HIGH PERFORMANCE EFFORT, virtual pins except CLK, no internal
  false-path/multicycle, no fitter margin, seeds 1 and 2.
- Reproducible exporter, QPF/SDC creation, all-corner STA script, raw-report
  inspector, archive/aggregate scripts and fail-closed inspector tests.
- Corrected report parser follows the actual Quartus text format and keeps
  `syn_*_estimation` separate from `fitter_*`; fitted metrics are populated only
  when `Fitter Status : Successful` is present. RAM inference messages and
  optimized-away RAM messages are counted separately.

## Actual evidence

### Functional V1

`runs/v1-functional/functional.log`: **3/3 PASS, 0 FAIL, 0 SKIP** on Verilator
5.048 / cocotb 2.1.0. Tests cover interleaved QP/address decode, multi-page PSN wrap,
DMA reordering/backpressure, reset and channel reconfiguration. BRAM2 monitor
reported 313 reads/313 writes and 102 reads/102 writes in the two boundary tests,
with zero live-packet read/write collisions.

The first attempt with system Verilator 4.218 failed on unsupported `--timing`;
it is retained in `runs/v1-functional-failed-verilator4/` and is not a pass.

### Synthesis (estimate only, not fitted area)

`work/pilot/project/output_files/e3_v1_seed1.syn.summary` reports:

- ALM logic-utilization estimate: **133,243 / 912,800**.
- Dedicated logic registers: **155,677**.
- Estimated DSP blocks post-merging: **0**.

The raw synthesis report contains **21 altsyncram inference messages** and **331
optimized-away RAM node messages**. Both are retained; inference messages do not
prove every intended RAM survived. The raw synthesis log also contains extensive
warnings: parallel_case synthesis attributes, reset-release IP absent, and ignored
maximum-fanout settings. They are not suppressed. No M20K/PLL fitted count or
memory-bit total is claimed at this stage.

### V2/V3 differential functional evidence

Both real variants passed two workloads against the production semantic model:
deterministic seed1 (8 messages / 23 DMA requests, digest
`054b3deaf0d573310a0d763ff99533ad54d50c3532530f77d1b75f0131027a8d`) and
queued-query deterministic-random seed7 (40 messages / 145 DMA requests, digest
`5d39f95733c6baae540ea9a8e0a375a6521c7bbf03a35c823edc3c2821703538`). Each is
**1/1 PASS, 0 FAIL/SKIP** per variant. V2/V3 request lists, final PSN and request-ID
state are identical for each seed; digests were independently recomputed from the
saved request lists.
Evidence: `variant-equivalence.json`, the independently checked
`../E3-variants/independent-check.json` (PASS, no errors), and the original
`../E3-variants/sim-v{2,3}-equivalence-seed{1,7}/` XML / `semantic.json` files.
Reset/replay and malformed below-window expected-fatal tests also pass on both. This is bounded differential evidence, not formal proof or
cycle-equivalence. Source provenance hashes match the current production inputs.

### V0 frontend differential evidence (seam only)

`../E3-v0/20261223-frontend-pass-final2/` is manifest PASS and independently
validated: one cocotb test, zero failures/errors/skips, terminal
`TESTS=1 PASS=1 FAIL=0 SKIP=0`, seven WQEs and exactly 21 `TxDmaReadRequest`
items. Lengths are 1, 511, 996, 997, 4096, 4097, and 8192 bytes, covering multiple
QPs, PSN wrap, 1024-byte splitting, and 4 KiB boundaries. The independently
recomputed request-list SHA-256 is
`54b569a067ff21bf2fbf0d261cc0b6ff11b92d56f03fe6faa851cd97a60a3738`.
`independent-validation.json` reports PASS with no errors and also records what
is not claimed. BSC used `-check-assert`, so the saved negative controls exercise
real generated assertions.

Six sealed RTL negative controls fail with their expected assertion markers:
`E3_V0_BAD_MAGIC`, `E3_V0_BAD_VERSION`, `E3_V0_RESERVED_TAIL`,
`E3_V0_RANGE` followed by `E3_V0_PSN_COUNT`, `E3_V0_PSN_COUNT`, and
`E3_V0_FETCH_ORDER`. None writes a semantic PASS file. An immutable copy of the
positive semantic result with one remote-address bit flipped makes the independent
checker exit 1 with `saved requests differ from independently recomputed WQE
model`. The verification summary is `../E3-v0/negative-controls-summary.json`.

This is **frontend-to-request equivalence only**, not downstream M0–M3
integration, cycle equivalence, payload/control SHA verification, formal proof,
QPF/Fitter/timing, or board signoff. Request ID and start PSN remain owned by the
experiment-local WQE; compact QP reservation is not exercised. Earlier failed,
interrupted, and stale development evidence under `../E3-v0/` remains preserved
and is not counted as PASS.

### V0 downstream M0–M3 differential evidence

`../E3-v0/20261223-downstream-r7/` is manifest PASS and independently validated by
`E5/20261223-v0-downstream-r7-independent-audit.json` (PASS, no errors). The
experiment-local `E3V0Top.bsv` connects `E3V0.requestOut` to unchanged production
`M0MessageAdapter.requestIn`, then unchanged `DmaPhaseAIntegration` (M1/M2/M3).
BSC generated all RTL with `-check-assert`; production/shared RTL was not edited.

The fixed workload has 13 WQEs and 32 DMA requests across mixed QPs, PMTU 0–4,
PSN wrap, packet boundaries, 1024-byte splits, 4 KiB boundaries, and unaligned
payload addresses. The production M0-chain scenario independently checks every
DMA request, DMA completion, `DmaMessageDone`, `TxCommit`, and full Ethernet frame
against expectations derived from the frozen first-party WQE model. DMA requests
complete round-robin with three-cycle latency and four primed outstanding
requests; no expectation is read from the DUT. Raw occurrence-indexed DMA events
are in `sim/v0-downstream-events.jsonl`. The independently recomputed request-list
SHA-256 is
`afd0e7a03c8fe2b5f69b60fcb7b49b3f6caf29b5c46c6a11853e0726bd21543c`.
An immutable semantic-copy control with one physical-address bit flipped is
rejected with `saved DMA requests differ from independently recomputed WQE model`.

This is bounded downstream differential evidence only. It does not establish
cycle equivalence, compact QP-reservation equivalence, payload/control SHA
verification, formal proof, full-NIC behavior, MAC/ACK, QPF/Fitter/timing, or board
signoff. `TxCommit` remains M3 channel-buffer admission. No V0 Quartus job has
been launched.

### Fitter / STA

V2 seed1 completed analysis/synthesis and placement, then entered routing. Its
45-minute hard bound triggered with return code 124 at 45:00 wall time
(01:54:12–02:39:11 +0800) during routing. No final fit
summary or STA exists. Its synthesis estimate is **132,315 ALMs, 154,931 registers,
DSP0**; the synthesis report has **20 inference** and **139 optimized-away RAM**
messages. These are not fitted values. The archived incomplete project is
`runs/v2-seed1/`. This early bounded V2 attempt timed out; V3 had not been started
at that historical point.

### Historical incomplete attempts (superseded by completed long runs)

The following attempts are retained as run history, not as current status.
V1 seeds 1 and 2 initially reached the Fitter before their bounded pilot windows
(about 43 minutes elapsed for seed 1, 42 minutes for seed 2) because no final
`.fit.summary` or routed database had appeared under heavy shared-host contention
(roughly 200%/190% CPU and 16 GB/18 GB RSS; other experiment C++/Yosys jobs were
active). They produced intermediate `.fit.plan.rpt` and `.pin` files but no final
fit summary or STA reports. Both QPF projects, RTL bundles, logs and intermediate
reports are archived under `runs/v1-seed1/` and `runs/v1-seed2/`. Their status is
`INCOMPLETE_STOPPED_NO_FIT_SUMMARY`, explicitly not pass or timing fail. These
initial attempts are historical; the completed long-run results are below.

The continuation started at 01:00:19 +0800 and was terminated at 01:45:21 +0800.
It reached Fitter placement but the last log line is `Fitter placement operations
beginning`; no `.fit.summary` or `.sta.rpt` exists. `timeout` returned **124**.
The archived continuation is
`runs/v1-seed1-continuation-retry/` (the first archive attempt used the revision
subdirectory instead of the project root and failed before copying; its log is
`logs/archive-seed1-continuation.log`). Seed2 remains initial-incomplete only. Only the
owned E3 Quartus task PIDs were terminated; stop evidence is in
`logs/fitter-stop.json`. At the time, the next step was to resume the saved QPF
without changing seed, clock or effort; that continuation later became the
completed `v1-seed1-long-r2` run documented below.

## Variants and scans

- **V0:** `FRONTEND_AND_DOWNSTREAM_DIFFERENTIAL_PASS_TIMING_NOT_RUN`. The
  experiment-local 128-byte WQE frontend passed seven WQEs / 21 requests with
  assertions enabled. A separate 13-WQE workload passed through the integration
  top into unchanged production M0/M1/M2/M3: 32 DMA requests plus completions,
  frames, and commits checked against the frozen WQE model. This is bounded
  semantic evidence, not cycle or compact-reservation equivalence. Failed
  development logs are preserved. No QPF, Fitter, or fitted result exists.
  `reports/V0_IMPLEMENTATION_GAP.md` records the interface and ownership plan.
- **V1:** Real production compact path; functional PASS, synthesis PASS, and two
  completed Fitter/five-corner STA runs with negative timing as documented below.
- **V2/V3:** Real distinct experiment-local RTL with differential functional PASS.
  Both are exported into Quartus bundles with the identical V1 wrapper and exact
  interface check. V2 long r1 and V3 seed1 long r1 both completed Fitter and
  five-corner STA with negative 400 MHz timing as documented above. No Quartus
  job is currently active.
- **QP/DMA/window/journal scans:** corresponding production constants remain
  hardcoded, and no journal exists in this TX-only top. They remain blocked pending
  real parameterization and differential equivalence.
- **Table mapping:** no register-versus-BRAM equivalence variant is implemented or
  claimed.

See `reports/SCOPE.md` and `reports/RUN_LOG.md` for detailed limitations and every
failure. `results/experiments/E3/implementation-summary.csv/json` contain nine
archived attempts, including four completed Fitter/five-corner STA runs with
negative 400 MHz timing. V3 is terminal `FIT_COMPLETE_TIMING_FAIL`; no Quartus
job is active.
The static figures under `results/experiments/E3/` are generated only
from the saved aggregate rows:
- `fitted-area.svg`: fitted ALMs for the four completed V1/V2/V3 runs.
- `ooc-fmax.svg`: lowest tool-reported OOC Fmax for those same runs.
- `setup-slack.svg`: worst all_internal setup slack for those runs, with the
  400 MHz target (−2.500 ns) stated in the title.
All three embed the derived figure-input filename and SHA-256, which records the
source aggregate hash. They are observation plots, not a fitted Pareto frontier
or scaling law. They include no V0 or incomplete-run points. Labels use variant
and seed; the exact attempt/run directory remains in `figures-input.csv`.

## Continuation commands for the archived Fitter runs

Resume one run at a time to avoid repeating the observed CPU/memory contention:

```bash
ROOT=/home/ziheng/rdma-ji/open-rdma-rtl
Q=/tools/altera_pro/25.1/quartus/bin
RUN=$ROOT/results/experiments/E3/runs/v1-seed1
# Copy to a NEW continuation directory first; never overwrite archived evidence.
cp -a "$RUN/project" "$ROOT/experiments/implementation/E3/work/continue-seed1"
"$Q/quartus_sh" --flow compile \
  "$ROOT/experiments/implementation/E3/work/continue-seed1/e3_v1_seed1" \
  -c "$ROOT/experiments/implementation/E3/work/continue-seed1/e3_v1_seed1.qpf"
"$Q/quartus_sta" -t "$ROOT/experiments/implementation/E3/tools/report_all_corners.tcl" \
  "$ROOT/experiments/implementation/E3/work/continue-seed1/e3_v1_seed1" \
  "$ROOT/experiments/implementation/E3/work/continue-seed1/timing_reports" e3_v1_seed1
```

Seed2 continuation was deliberately NOT started because seed1 did not complete.
If a future run is authorized, repeat for seed 2 using `runs/v1-seed2` and a new
`continue-seed2` directory, one at a time.
Archive the new result with `tools/archive_run.py`, then rerun
`tools/aggregate.py`. If Fitter again exceeds a reasonable wall-time bound, stop
only that task and retain incomplete status rather than changing effort/frequency.

## Exact reproduction commands

```bash
ROOT=/home/ziheng/rdma-ji/open-rdma-rtl
E3=$ROOT/experiments/implementation/E3
BSC=$HOME/.local/opt/bsc-2025.01.1/bin/bsc
Q=/tools/altera_pro/25.1/quartus/bin

python3 "$E3/tools/export_tx.py" --root "$ROOT" --bsc "$BSC" \
  --bdir "$E3/work/new/verilog" --output "$E3/work/new/bundle"

"$Q/quartus_sh" -t "$E3/tools/create_project.tcl" \
  "$E3/work/new/bundle" "$E3/work/new/project" 'Agilex 7' \
  AGIB027R29A1E2VC 400 1 e3_v1_seed1

"$Q/quartus_sh" --flow compile "$E3/work/new/project/e3_v1_seed1" \
  -c "$E3/work/new/project/e3_v1_seed1.qpf"

"$Q/quartus_sta" -t "$E3/tools/report_all_corners.tcl" \
  "$E3/work/new/project/e3_v1_seed1" \
  "$E3/work/new/project/timing_reports" e3_v1_seed1

python3 "$E3/tools/run_functional.py" --root "$ROOT" \
  --output "$ROOT/results/experiments/E3/runs/new-functional"

python3 -m unittest discover -s "$E3/tools" -p 'test_*.py' -v
python3 "$E3/tools/aggregate.py"
```

Do not reuse an existing output/project/report directory; the scripts refuse to
overwrite evidence. To resume the existing Fitter, continue the saved QPF rather
than changing its seed, clock or effort.

## Historical V1 serial plan (subsequently executed)

Archived Fitter evidence is summarized in
`reports/V1_SERIAL_CONTINUATION_PLAN.md`. This plan reflects the pre-launch state:
V1 seed1 had reached placement before its first bound and V2 seed1 had begun
routing before its timeout. At that time no archived run had a final fit
summary or STA. The subsequent serial long runs superseded that status; see
the completed V1 seed1 r2, V1 seed2 r1, V2 r1 and V3 r1 sections above.
The wide OOC wrapper (2,287 input bits / 2,141 output bits, about 180k clock
fanout) is a real implementation cost and plausible contributor, not proven to
be the sole cause. Contention affected early runs, but the later serial V2 run
also timed out.

A guarded launcher `experiments/implementation/E3/tools/run_v1_seed1_long.sh` is
prepared for one serial V1 seed1 continuation with the exact existing
seed/clock/effort/SDC/QIP/RTL, a NEW output directory, a two-hour hard wall bound,
and STA only after a successful final fit summary. At the time this was written
it had NOT been launched; it was subsequently executed as the completed
`v1-seed1-long-r2` run above. No historical archive was overwritten.

## V1 r2 fit succeeded; 400 MHz timing FAILED

The uniquely named `v1-seed1-long-r2` compile completed with return code **0** at
2026-12-23T00:50:51Z after **1:15:17**. Fitter succeeded (0 errors, 4 warnings).
This is a **successful fit with negative timing**, not a timing pass:

- Tool-reported default setup: **WNS -3.699 ns, endpoint TNS -117016.400 ns,
  115,077 failing endpoints**, Slow vid2 100C.
- Tool-reported default hold: **+0.009 ns**, TNS 0, Fast vid2 100C.
- Tool-reported minimum pulse width: **+0.642 ns**, TNS 0, Slow vid2b 100C.
- Tool-reported Fmax Summary: **161.32 MHz / Restricted Fmax 161.32 MHz**,
  `e3_clk`, Slow vid2 100C. This is an OOC tool result, not board Fmax.
- Therefore the **400 MHz / 2.500 ns target FAILS**. Timing Models are Final but
  Device Status is Preliminary; no board signoff is claimed.

Exact tool lines are preserved in
`runs/v1-seed1-long-r2-fit-negative/project/output_files/e3_v1_seed1.sta.rpt`
(Fmax Summary line 264; Setup Summary line 282). Fitter resources are **130,864
ALMs, 205,589 dedicated registers, 390 M20K/RAM blocks, 423,624 block-memory bits,
DSP0, PLL0**; 2,215 ALMs contain virtual pins. These are final Fitter values,
separate from the 133,243-ALM / 155,677-register synthesis estimate.

The authorized all-corner STA follow-up completed successfully in **10:24** with
**5 corners** and **10 negative setup checks**. Worst setup by corner is
-3.699/-3.695/-2.128/-2.548/-2.552 ns; all five tool-reported Fmax values are
below 400 MHz (lowest 161.32 MHz). Hold is nonnegative at every corner (worst
+0.009 ns); minimum pulse width is nonnegative (worst +0.642 ns). Recovery/removal
are N/A.

Corner worst setup/hold intentionally uses `all_internal` rows, while
`core_internal` remains separately preserved. For corner 4 (Fast vid2a 100C), the
all_internal path starts at `boundary_RST_N~SynDup_481` and has **-2.548 ns**;
the core_internal path has **-2.514 ns**. The archived -2.548 ns is therefore the
intentional all_internal worst, not a parser mix-up.

The default endpoint TNS (-117016.400 ns, 115077 failing endpoints) is signed
negative. Scoped path-set TNS is a **positive magnitude** sum of `-slack` over
unique negative endpoint pairs. Every path-set request reached the 100,000-path
cap and is labeled `TRUNCATED_PATH_SET_NOT_FULL_DESIGN`; worst scoped setup
path-set TNS is 648.708 ns and hold path-set TNS is 0. These are not full-design
TNS values. Both definitions are stored per artifact in `timing-summary.json`.
`timing-summary.json` status is scoped as
`COMPLETE_FOR_ARCHIVED_V1_SEED1_R2_ONLY`; **acceptance_complete=false** because
seed2, V2/V3 timing and the section 7.4 scans are not complete in that artifact.
No full-NIC or board-signoff claim is made. Later V1 seed2 and V2 long-r1
negative-timing results are recorded in their own sections below.

## V1 seed2 r1 fit succeeded; 400 MHz timing FAILED

Seed2 compile returned **0** after **1:13:44**. Fitter succeeded; the 400 MHz
target failed. Final Fitter values: **131,007 ALMs, 209,263 registers, 390 M20K,
423,624 block-memory bits, DSP0, PLL0**; 2,215 ALMs contain virtual pins.

Default STA: setup **-4.321 ns**, signed endpoint TNS **-126841.277 ns**, 121,855
failing endpoints; hold **+0.005 ns**; minimum pulse **+0.643 ns**; tool-reported
Fmax/Restricted Fmax **146.61 MHz**, Slow vid2 100C. Device Status Preliminary,
Timing Models Final; not board signoff.

All-corner STA completed in 7:39. All_internal setup WNS by corner is
**-4.321/-4.307/-2.574/-2.989/-3.021 ns**; hold is
**+0.018/+0.021/+0.012/+0.007/+0.005 ns**; tool Fmax is
**146.61/146.91/197.08/182.18/181.13 MHz**. All 10 setup and 10 hold path-set
rows hit the 100,000-path cap and remain `TRUNCATED_PATH_SET_NOT_FULL_DESIGN`.
Worst scoped setup path-set TNS is 219.145 ns (positive magnitude); default
endpoint TNS remains signed negative. `result-pre-all-corner.json` preserves the
initial intermediate; final `result.json` has five corners and 40 path-set rows.
Archive: `runs/v1-seed2-long-r1-fit-negative/`.

## V2 seed1 long r1 fit succeeded; 400 MHz timing FAILED

The serial `v2-seed1-long-r1` compile returned **0** after **1:12:29** and the
all-corner STA returned **0** in **7:23**. Fitter succeeded, but the 400 MHz
target failed. Final Fitter values are **128,594 ALMs, 207,769 registers, 385 M20K,
422,908 block-memory bits, DSP0, PLL0**.

Default STA: setup **-4.165 ns**, signed endpoint TNS **-106522.948 ns**, hold
**+0.001 ns**, minimum pulse **+0.619 ns**, tool-reported Fmax/Restricted Fmax
**150.04 MHz**, Slow vid2 100C. Device Status is Preliminary and Timing Models
are Final; this is not board signoff.

All_internal setup WNS by corner is **-4.165/-4.141/-2.460/-2.852/-2.881 ns**;
hold is **+0.025/+0.024/+0.004/+0.001/+0.001 ns**; tool Fmax is
**150.04/150.58/201.61/186.85/185.84 MHz**. All 10 setup/hold path-set rows hit
the 100,000-path cap and remain `TRUNCATED_PATH_SET_NOT_FULL_DESIGN`. Worst
scoped setup path-set TNS is **246.941 ns** (positive magnitude), separate from
the signed default endpoint TNS. Archive:
`runs/v2-seed1-long-r1-fit-negative/`. Independent hash/raw-report audit:
`../E5/20261223-e3-v2-independent-fit-sta-audit.json`; 343 non-self archive
entries match. The archive index includes an `artifacts.json` self-entry whose
recorded hash is a stale/non-fixed-point value; that self-entry is explicitly
excluded, not silently accepted. Immutable sidecars
`artifacts-self-hash-note.json` now disclose the same defect in V1 seed1 r2,
V1 seed2 r1, and V2 r1 without rewriting those archives.

V3 started only after V2 fit/STA and launcher termination. Its work directory is
`experiments/implementation/E3/work/v3-seed1-long-r1`, start **2026-12-23T03:53:43Z**,
hard two-hour bound, with the exact V3 bundle/QPF/SDC and seed1.

### V3 seed1 long r1 compile/Fitter succeeded; default 400 MHz timing FAILED

The successful compile returned **0** after **1:15:28**, before the two-hour
bound. Fitter succeeded. Final fitted values are **131,205 ALMs, 209,072
registers, 473 M20K, 434,536 block-memory bits, DSP0, PLL0**. Default STA setup
is **-3.758 ns**, signed endpoint TNS **-110678.606 ns²**, with **115,998**
failing endpoints; hold **+0.000 ns**; minimum pulse **+0.624 ns**;
tool-reported Fmax/Restricted Fmax **159.8 MHz** at Slow vid2 100C. These are
OOC results, not board signoff.

Independent default raw-log/fit/STA audit:
`../E5/20261223-e3-v3-default-fit-sta-audit.json`. The subsequent final
five-corner/archive audit is
`../E5/20261223-e3-v3-final-fit-sta-audit.json`: five corners, 40 path-set rows,
370/370 artifact hashes, and all five corners below 400 MHz.
The initial `launcher.rc=4` was a separate pre-launch path-check failure that
started no Quartus process; the successful invocation's `compile.rc=0` is
recorded independently in `launcher-provenance.json`. No V0 Quartus job has
been launched.

## V2 and V3 long implementations completed; 400 MHz timing FAILS

Both real variants completed controlled Fitter and five-corner STA. Neither meets
the 400 MHz target; no board signoff is claimed.

| Variant | ALMs | Registers | M20K | Memory bits | Default setup | Endpoint TNS | Hold | Min pulse | Tool Fmax |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| V2 seed1 | 128,594 | 207,769 | 385 | 422,908 | -4.165 ns | -106522.948 ns | +0.001 ns | +0.619 ns | 150.04 MHz |
| V3 seed1 | 131,205 | 209,072 | 473 | 434,536 | -3.758 ns | -110678.606 ns | 0.000 ns | +0.624 ns | 159.8 MHz |

V2 compile rc0 in 1:12:29; all-corner STA 7:23. V3 compile rc0 in 1:15:28;
all-corner STA 9:04. Both have five corners and ten negative setup checks. V3
all_internal setup WNS by corner is **-3.758/-3.747/-2.178/-2.524/-2.544 ns**;
hold is **+0.021/+0.023/+0.007/+0.007/+0.000 ns**; tool Fmax is
**159.80/160.08/213.77/199.04/198.26 MHz**. Worst
scoped setup path-set TNS is 246.941 ns (V2) and 166.144 ns (V3), positive
magnitude over unique negative endpoint pairs; every request hit the 100,000
path cap and is not full-design TNS. Default endpoint TNS remains signed negative.
Final archives: `runs/v2-seed1-long-r1-fit-negative/` and
`runs/v3-seed1-long-r1-fit-negative/`.

V3's first launcher attempt failed before Quartus because a relative archive ID
resolved to a nonexistent `runs/v3-project/project` path. That rc4 evidence is
preserved separately; the successful absolute-path attempt produced compile rc0.
See `launcher-provenance.json` in the V3 archive. The V3 original work project was
not moved or deleted while STA read it.

## Section 7.4 parameter-scan acceptance audit

The detailed source-evidenced matrix is
`results/experiments/E3/reports/PARAMETER_SCAN_AUDIT.md`. Production QP count,
DMA outstanding, window/journal depth and table RAM mapping are hardcoded, not
top-level synthesis-time parameters. V2/V3 satisfy the requirement for two real
pipeline/query architectures, but QP1/2/4, DMA1/2/4/8, legal window/journal depth
and legal register-versus-BRAM scans remain **BLOCKED/PLANNED**. Genuine existing
parameters (doorbell BAR offset, M3 channel index and M3 FIFO helper depth) are
identified explicitly; they are not misrepresented as the missing scans. No fake
parameterization or new Quartus job was introduced.

## V1 long serial attempt interrupted by session shutdown

The 2-hour V1 seed1 continuation started at 2026-12-22T19:33:33Z and was
interrupted when the coordinator session shut down. On resume no Quartus process
remained. The log ends with `Terminating backend processes...` after preparation
(4:19) and physical synthesis (6:35), during placement preparation. No
`compile.rc` was written, so the exact process return code is unknown; this is
recorded as `INTERRUPTED_SESSION_SHUTDOWN_NO_COMPILE_RC`, not a timing failure.
There is no final `.fit.summary` and no STA report. The complete interrupted
project is archived at `results/experiments/E3/runs/v1-seed1-long-interrupted/`;
raw logs/hashes are in `interruption-evidence.json`. All fitted/Fmax/WNS/TNS
fields remain empty. The original work directory is retained unchanged. The
follow-up r2 run below was explicitly authorized; it was not auto-launched.

## Historical uniquely named V1 r2 run (completed)

A new serial continuation `v1-seed1-long-r2` was launched after the interrupted
attempt was archived. It uses `experiments/implementation/E3/work/v1-seed1-long-r2`
and `results/experiments/E3/logs/v1-seed1-long-r2-*`, with exact archived
seed1/clock/effort/SDC/QIP/RTL/wrapper and a hard 2-hour bound from
2026-12-22T23:35:33Z. Quartus PID at launch was 2437833. The launcher now requires
a unique `E3_RUN_ID` and refuses existing paths. That historical run later
completed Fitter/five-corner STA with negative 400 MHz timing, as recorded in
the V1 seed1 r2 section above.
