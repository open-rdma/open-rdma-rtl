# E2 reset and physical reclamation, 2026-12-26

**Scope.** `20261226-lease-reset-r1` connects unmodified `mkRetxTop` (M9/M10/M11) and `mkRetxReplayStore` in `mkLifecycle`. This is a resource-lifetime test, not a network experiment. A test host presents the WQE, packet reserve, capture writes and retry ABI. The sink ends at M11's M3-facing outputs, not an M3 commit. A delayed `retiredOut -> replayRetiredIn` acknowledgment is not interchangeable with an M9 `releaseOut` notification. No live TX, RX or external DMA drain is implied by `resetComplete`.

- Clock 2 ns/model cycle, seed 1234, QP 7, PSN 100 reused across four **distinct** epochs, a 256 B capture in two beats. BSC `-check-assert`, Verilator 5.048 and cocotb 2.1.0. Exact files and hashes: `results/experiments/E2/20261226-lease-reset-r1/{start.json,manifest.json,snapshot/}`.
- Epoch 1: reset with a partial write and no SENT. Epochs 2 and 4: successful M11 admission and a blocked response, reset, release, hold the lease for at least 100 cycles, resume fetch and verify both 128 B beats. Epoch 3: reset after M10 header and before the consumer takes the entry/notification. This establishes the consumer-visible report overlap, not a particular invisible write cycle. On reuse inject a late old-handle writer and prior-epoch ACK. For every epoch withhold the physical acknowledgment and require reset to remain incomplete.
- The BSC simulation `$display` lines mark `WILL_FIRE` on the falling edge. The checker converts those ps timestamps to the following rising edge (+1 ns); host events are stamped at method completion. No phase samples or level counts are counted as transfers. The unused external manager ownership enables remain deasserted.

| Epoch | Replay handle | Allocate | Reset request | Release | Retire request | Physical ACK | Reset complete |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 64 | 62 | 68 | 80 | 160 | 284 | 394 |
| 2 | 128 | 472 | 604 | 948 | 1240 | 1372 | 1418 |
| 3 | 192 | 1496 | 1594 | 1972 | 2068 | 2180 | 2186 |
| 4 | 256 | 2264 | 2396 | 2740 | 3008 | 3164 | 3210 |

Times in model ns, from `validation.json:ledger`. Single physical slot, three reuses, four generations, **not** generation wrap. Production exhausts the finite generation field rather than wrapping. One positive JUnit test and independent raw event, log, source and artifact checks passed. Twelve semantic/physical trace mutations rejected; log `results/experiments/E5/20261226-cross-check/lifecycle-negative.log`. BSC-only pilot `lifecycle-build-r1` is not a test result.

```sh
export BSC=$HOME/.local/opt/bsc-2025.01.1/bin/bsc
export PATH=$PWD/shared/tools/verilator_helpers:$HOME/.local/opt/rdma-sim/bin:$PATH
export PYTHONPATH=$PWD/shared/python:$PWD/shared/generated/retx/python
export MAKEFLAGS='OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0 CXX=/usr/bin/g++'
PY=$HOME/.venvs/rdma-cocotb2/bin/python3
timeout -k 10s 12m "$PY" experiments/lifecycle/run.py new-lease-reset
export LIFECYCLE_RUN=$PWD/results/experiments/E2/new-lease-reset
"$PY" experiments/lifecycle/check.py "$LIFECYCLE_RUN"
"$PY" -m unittest discover -s experiments/lifecycle -v
```
