# E2 narrow diagnosis: local `RX_PENDING_TIMEOUT` (code 17)

Date: 2026-12-23. Scope: read-only causal comparison of existing raw evidence and RTL.
No production RTL, timeout, assertion, or checker was changed. No new simulation was run.

## Conclusion

The observed code 17 is **M6 pending-buffer timeout**, not parser/header rejection and not
an M10 report-generation error. Two distinct causes are visible:

1. **True burst (`20261223-burst-loss-real3-4`, `...-r2`)**: the first three packets of
   msg3 (PSN258/259/260) were dropped. Later continuation packets PSN261/262 and the next
   message PSN263/264 arrived, but msg3's receive context was never established. M6 stored
   them as pending and timed them out after `rxPendingMaxAge = RxWindowSize - 1 = 15`
   scan visits. The CPU/M9 recovery path did not deliver a retry before that deadline.
2. **Local QP11 (`20261223-qpn11-layout-2msg`)**: raw wire bytes are valid and QPN/PSN decode
   correctly. QP7 completes through the small-message path; QP11 produces a SACK/NACK at
   cycle 4061 and code 17 at 4062, with no DMA request/CQE. Existing external events do not
   expose enough M6 internal state to decide whether QP11 was misclassified into pending,
   blocked behind the global small-message owner, or timed out during context setup. This
   remains a localized unknown, not a proven parser or QPN-table failure.

## Authoritative code path

- `shared/bsv/rx/RxTypes.bsv:110-129`: enum code 17 is `RX_PENDING_TIMEOUT`;
  `RX_BAD_HEADER` is code 1. Earlier development labels saying code17 was BAD_HEADER were
  incorrect and have been corrected in reports.
- `m6_rx_rq_bitmap/src/RxRqBitmapManager.bsv:19`:
  `Integer rxPendingMaxAge = valueOf(RxWindowSize) - 1;` (`RxWindowSize=16`).
- `RxRqBitmapManager.bsv:374-425`: window/duplicate/pending classification. A continuation
  with no valid context does not take the small-message fast path.
- `RxRqBitmapManager.bsv:513`: `prepareCount` is guarded by `!smallInFlight`.
- `RxRqBitmapManager.bsv:572-585`: context last PSN is built only when `establishingReg`;
  `checkContext` sends a packet to `RQ_PENDING` when it does not belong.
- `RxRqBitmapManager.bsv:735,746`: pending insertion initializes age to zero.
- `RxRqBitmapManager.bsv:769-821`: pending scan loads age, requeues only if the packet
  belongs or starts a valid context, otherwise increments age; at age 15 it emits
  `RX_PENDING_TIMEOUT` and NAK feedback.
- `RxRqBitmapManager.bsv:302-306`: one global scanner advances PSN ring index 0..15 and QP
  index; timeout age is per pending entry, not per wall-clock nanosecond.

## Working single-loss timeline

Run `20261223-single-loss-4-r13` (all times are 2 ns model cycles):

| Cycle | Event |
|---:|---|
| 86 | msg1 PSN256 original M3 commit |
| 99 | test wire drops PSN256 |
| 260 | first CPU report: hole [256] |
| 1056 | runtime emits retry request; `retry_fetch` |
| 1076 | M11 SENT result |
| 1081 | M3 RETRY commit |
| 1101 | retry wire arrival |
| 1126 | RX ACK feedback |
| 1137 | M9 release |
| 1145-1146 | RX DMA request/completion |
| 1155 | CQE |

No packet entered M6 pending, so the 15-scan timeout was irrelevant. Recovery completed
in 45 cycles from retry fetch to ACK.

## True burst timeline

Run `20261223-burst-loss-real3-4-r2`:

| Cycle | Event |
|---:|---|
| 115 | msg3 PSN258 first-packet M3 commit |
| 131 | PSN258 dropped |
| 147 | PSN259 dropped |
| 164 | PSN260 dropped |
| 164-179 | continuation PSN261/262 commit |
| 190/193 | PSN261/262 arrive at test wire/RX |
| 194/210 | msg4 PSN263/264 commit |
| 220/236 | PSN263/264 arrive |
| 4098 | M6 NAK feedback for PSN261 |
| 4099 | `RxError(qpn=7, psn=261, code=17)` |
| 4102-4103 | PSN262 NAK + code17 |
| 4106-4107 | PSN263 NAK + code17 |
| 4110-4111 | PSN264 NAK + code17 |

There are **no `endpoint=cpu_report_observer`, `runtime_service`, `retry_fetch`,
`retry_commit`, or `retry_sent` events** before the timeout. RX feedback observer events do
exist at cycles 127/145 and NAKs at 4098/4102/4106/4110; they are not CPU report snapshots.
Thus the failure is not a bad retry frame or M11 result. The first three packets never established msg3's context; later packets could
not satisfy `belongs || starts` in `checkPending` and aged to timeout.

The harness submits msg3 and msg4 payloads before entering its recovery section
(`test_continuous.py:617-636`), then requests reports (`:651-657`). M9 must process the normal
sent/feedback stream while the CPU waits for a snapshot. In this run no CPU report was
observed before M6's independent pending deadline. Therefore the immediate cause is a
**race between late CPU/runtime recovery and M6 pending timeout**, not report-hole corruption.
A report may still have been requested but not published; raw evidence cannot distinguish
queueing from snapshot arbitration without internal observation.

The earlier `20261223-burst-loss-real3-4` shows the same pattern with additional duplicate
wire arrivals and code17 at cycles 4109/4113/4117/4121.

## Local QP11 timeline

Run `20261223-qpn11-layout-2msg`:

| Cycle | Event |
|---:|---|
| 88 | QP7 msg1 PSN256 M3 commit |
| 102 | QP11 msg2 PSN257 M3 commit |
| 108/115 | QP7 frame arrives twice (old harness duplicate) |
| 122/129 | QP11 frame arrives twice (old harness duplicate) |
| 133/137 | QP7 ACK feedback |
| 144 | QP7 M9 release |
| 152-153 | QP7 DMA request/completion |
| 162 | QP7 CQE |
| 4061 | QP11 NAK/SACK feedback |
| 4062 | `RxError(qpn=0xb, psn=0x101, code=17)` |

Raw BTH witnesses:

- QP7: `0900ffff0000070000010000`, opcode 9, QPN7, PSN256.
- QP11: `0900ffff00000b0000010100`, opcode 9, QPN11, PSN257.
- Both IPv4 headers: `450000b800004000401126330a0000010a000002`.

The earlier `wire_dest_qpn=0xA40000` was from an obsolete byte-offset decoder. Current bytes
match production `buildLegacyBth` and M5 offsets: opcode@42, QPN@46:49, PSN@50:53.
There is no evidence of payload corruption or wrong QPN configuration. QP11 simply never
reaches DMA/CQE and its pending entry times out.

## What is not yet proven

- Whether QP11 entered `RQ_PENDING` because context setup was blocked by the global
  `smallInFlight` owner, or because the old duplicate arrival replaced/aged a pending entry.
- Whether M9 snapshot request processing was starved in the burst case, or the CPU simply
  reached recovery after M6 timeout.
- Whether the pending scanner visited other QPs/rings often enough; age is counted in scan
  visits, so internal `pendingScanQp`, `pendingScanIndex`, `scanAgeReg`, `pendingValid_*`,
  `smallBusy_*`, `stateReg`, `contextLastReg`, and `establishingReg` are required.

Generated Verilator exposes these internal signals (for read-only diagnostics only), e.g.
`mkTestE2e__DOT__dut__DOT__rx__DOT__window_pendingScanQp`,
`...window_pendingScanIndex`, `...window_scanAgeReg`, `...window_pendingValid_0..3`,
`...window_smallBusy_0..3`, `...window_stateReg`, `...window_contextLastReg`, and
`...window_establishingReg`.

## Proposed harness-only successor (not run)

Before another functional run, add an opt-in read-only trace in the experiment harness that
samples the above internal signals on every clock and writes a separate `m6-internal.jsonl`.
Run only the two-message QP7/QP11 no-loss case with **duplicate injection disabled**, then a
single controlled multi-packet first-packet-loss case with retry submission issued immediately
after the first real hole report (no five-poll delay). Do not change timeout values, assertions,
PSNs, or RTL. This would separate:

- QP11 context/small-path arbitration from duplicate-side effects;
- report publication time from CPU service time;
- pending age/scan position from actual recovery issue time.

No such successor was launched in this diagnosis task.

## 2026-12-26 successor: valid stimulus and actual instance/edge trace

The historical failures above remain unchanged. New experiment-local evidence
resolves two harness defects rather than demonstrating a production defect:

- QP11's old first PSN257 was invalid stimulus for a QP initialized at256. The
  old test advanced one global PSN across all QPs. Each QP now advances its own
  packet PSNs; four-QP mixed32 and single-loss320 both independently PASS.
- A later cleanup edit accidentally started **two DMA consumers per lane**.
  This explains the descriptor/payload attribution failures in mixed no-loss
  and burst controls. Removing the second consumer restores both uniform and
  mixed controls without changing expected payloads or production RTL. The
  previous constant-byte-difference/header-offset hypothesis is withdrawn.

`20261226-burst3-mixed4-edge-observed` actually drops PSN258/259/260, then uses
five genuine M11/M3 retries for258..262 and completes all four mixed messages.
The extra two retries correspond to genuinely arrived but still pending
continuations, not additional network loss. Its no-observer control reproduces
all109 selected external handshake events with exactly equal cycles/identities.

The C++ observer reads the `rootp` of the exact `Vtop*` evaluated by its local
main. It samples unique pre-rising-edge FIFO handshake controls and post-edge
state, converting ps/2000 to model cycles. The independent checker binds raw
QPN/PSN registers and cumulative ACKs to external wire/CQE witnesses. It does
not accept the earlier VPI-name handles or deduplicate repeated level samples.

Direct M6 scan states from the successful three-drop run show:

| Pending original | First valid scan | Initial state | Maximum observed age | Requeue |
|---|---:|---|---:|---:|
| PSN261 |2384|context invalid, ACK257|4|3485, context258..262, ACK260|
| PSN262 |2651|context invalid, ACK257|3|3505, context258..262, ACK261|

Both requeue after a genuine first-packet retry establishes the context, well
before production age15 timeout. There is no code17 in this successor. This
is not a claim that every historical interrupted run has been reproduced or
that changing production timeout would be correct.

Raw source/transaction hashes, source snapshots, checker controls, unique
physical handle ledger and scan rows are preserved in
`results/experiments/E2/20261226-local-revalidation/` and the named run. The
complete E2 acceptance still requires the live, reset-inflight, stale-session
and other matrix items outside this bounded local result.
