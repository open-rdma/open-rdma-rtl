# E1-B: shared-TX RTL comparison

See the [2026-12-29 results](../../../results/experiments/E1-B/REPORT.md). This is a TX experiment, not a GPU, PCIe, RX/CQE or board measurement. The host and GPU full-WQE labels intentionally use the same model schedule. Only one source is driven per reset. No producer time is inferred from RTL simulation wall time.

## Reproduce

From the RTL repository root, use the existing BSC, Verilator 5 and cocotb 2 environment. Choose a **new** output directory; the runner does not overwrite evidence. Use a clean build or rerun `build` after any RTL change. The environment's Verilator Python helper is only for build tools; pass the absolute cocotb interpreter path to make.

```bash
set -e
source ~/.local/share/rdma/env.sh
P=$HOME/.venvs/rdma-cocotb2/bin/python3
E=experiments/submission/e1b
D=$(mktemp -d "$PWD/results/experiments/E1-B/replay-XXXXXXXX")
make preflight PYTHON="$P"
for profile in original stream; do
    make -C "$E" build PROFILE="$profile" PYTHON="$P"
    make -C "$E" run PROFILE="$profile" PYTHON="$P" OUT="$D/$profile" ARGS='--jobs 8'
    make -C "$E" verify PYTHON="$P" OUT="$D/$profile" ARGS="--save $D/$profile/analysis"
    TRACE_ROOT="$D/$profile" make -C "$E" check PYTHON="$P"
done
make -C "$E" compare PYTHON="$P" OUT="$D/paired.csv" \
  ARGS="--original $D/original/analysis --stream $D/stream/analysis"
```

For a pilot add `--only e1-10` to the run arguments. The profile join intentionally requires all 33 groups. `make verify` without `--save` replays existing raw traces read-only. The original campaign stored the two matched groups separately; pass both original analysis directories after `--original`. Python assertions must be enabled.

## Experiment boundaries

- `E1SharedTx.bsv`: V0 or compact M0 feeds a single `M0MessageAdapter` and `DmaPhaseAIntegration`. The request observation FIFO is drained on each ready edge; the probe timestamp is **dequeue**, not internal M0 acceptance. Channels drain independently, without waiting for software to consume a commit.
- `original`: E3 V0 unmodified. `stream`: `derive_stream.py` changes just three explicit FIFO predicates in a private build copy to permit concurrent read issue/dequeue and response intake/capture. Implicit guarded FIFO operations remain. Same 128-byte record, 16 ordered 64-bit reads, one descriptor fetched at a time. Neither variant is a commercial RNIC or a fully pipelined multi-WQE fetcher.
- `run.py`: builds the intersection from the historical E1 CSV and records provenance, per-case configuration, JUnit, and raw edge hashes. `drive.py` emits gzip TSV (`cycle`, port, packed hexadecimal word) for every accepted data-path handshake after configuration. The external DMA service returns at most one 128-byte beat per cycle; latency 0 means next-edge earliest. Reverse mode picks the most recently issued eligible chunk on each beat. Bounded stall blocks one cycle in four. The outstanding limit is the test-side limit before same-edge retirement.
- `saturated` offers the next item after each acceptance. `paced` adds the E1 model's 38 pre-doorbell cycles on the full-WQE path (20 construction + 16 stores + transfer + dbrec); compact has no extra preparation. The simulator precomputes immutable descriptors, not real device instructions. `matched39` requires the actual acceptance cycles to be 0, 39, 78, ... for **all** paths. The producer start in saturated/ paced modes is the first cycle after the previous acceptance, not a common wall-clock release time.
- `check.py`: decodes port words independently of the driver, checks every semantic request and DMA extent, response word, completion beat, commit, done, egress and frame against the project reference models. It checks timestamps and reconstructs message endpoints across all channels. Per-message CSV time is in cycles from the first eligible producer **start** after configuration. `cold_*` and `mean_*` endpoint deltas start at accepted address/token, except `mean_producer_to_eof` and `mean_admission_wait`. `last_eof` is the **maximum** EOF of all packets of that message. The full interval runs from first accepted submission to maximum EOF. Steady throughput counts completed messages in (25th, 75th percentile] of sorted message EOF times, handling ties by actual timestamps. `steady_ii` uses the same rank range on accepted submissions, not completions. Short-window measurements need not be stationary.
- `compare.py` checks the two profiles' analyzed files, normalized generated RTL (ignoring BSC timestamp comments), B0/B1 equality and byte-identical decompressed B2 traces. Each run records the RTL used and a simulator digest; the source snapshots are evidence, not standalone installable packages. `test_check.py` exercises corruption controls. The three-way pairing is not a comparison between real CPU and GPU speeds.
