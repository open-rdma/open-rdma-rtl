# M3 packet boundary experiment (2026-12-29)

The two patches are alternatives against the unmodified MrcTxScheduler.bsv (SHA-256 `1fb6f81ca08667970fce6dc2253d35a3b7c78ebf8a911d5983b07d460d1bace8`). Neither was applied to the production tree. No new Quartus, board or end-to-end timing result.

- `m3-prefetch.patch` (r1): stage the header and use the existing BRAM read port when the current tail is resident. 25 short + 1 long M3 tests and 21 E1-B cases passed. For 1 KiB short runs e1-09/e1-11 the middle-window rate dropped 6.16%/7.01% respectively.
- `first-beat-cache.patch` (r2): mirror beat zero at ingress, two 1024-bit words per channel, plus staged headers. Keep slot release at actual EOF dequeue. 25 short + 1 long M3 tests and 33 E1-B cases passed. `test_gap.py` holds output until two packets commit, then drains without stalls. Nine pairs on channel 0: 4 idle cycles each originally, 0 each for r2. The default assertion targets r2; set EXPECTED_GAP=4 for the original. See the two *-gap.log files.

E1-B results use the stream profile, not the isolated M3 test. See `gaps-r1.json` and `gaps-r2.json` for before/after counts. Measure same-channel `next SOF - prior EOF - 1`, with SOF in the middle completion window (lo, hi]. Idle channel-cycles are counted directly in that interval. The histograms classify late commits by the externally observed TxCommit handshake, not internal rule firing. Inputs, semantic requests, DMA chunk hashes and frame hashes matched the corresponding archived E1-B cases.

| B2 group | Original bits/cycle | r2 bits/cycle | r2 vs original |
|---|---:|---:|---:|
| long-128-saturated | 128.00 | 128.00 | unchanged |
| long-1024-saturated | 631.48 | 662.50 | +4.91% |
| e1-18 (4 KiB) | 789.59 | 840.21 | +6.41% |
| e1-17 (16 KiB) | 842.91 | 891.65 | +5.78% |
| size-65536 (64 KiB) | 851.46 | 897.75 | +5.44% |

64 KiB, 32 messages, 1 QP, DMA latency 20 cycles, outstanding 4, no imposed stall: baseline 1040 gaps of 4 cycles; r2 64/960/16 gaps of 1/2/9 cycles. All r2 SOFs were 2 cycles after their observed commit. Most commits on the same channel were separated by 36 cycles vs 34 beats per full frame. No intra-frame bubbles. Stream B1 reached the same 897.75 bits/cycle. In e1-13 (100-cycle DMA, outstanding 8), r2 B2 middle rate was unchanged but full-window rate fell from 349.06 to 344.02 bits/cycle.

Reproduction: in a separate copy of the RTL tree apply just one patch and follow `experiments/submission/e1b/README.md` with PROFILE=stream. For r2 use `--only size-65536 e1-17 e1-18 long-1024-saturated long-128-saturated e1-09 e1-11 e1-10 matched-128 matched-1024 e1-13` (r1: first seven), save verification to `analysis`, then run `gaps.py results/experiments/E1-B/stream-20261229-r1 NEW_RUN` with shared/python on PYTHONPATH. This folder retains summaries, source manifests, M3 JUnit, and the raw 64 KiB B2 case for each variant, not the entire run trees.
