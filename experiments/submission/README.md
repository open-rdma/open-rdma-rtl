# E1 submission-path comparison

## Status and question

This package compares three explicitly different implementations at the same
logical request seam:

| path | implementation | evidence level |
|---|---|---|
| B0 | CPU full-WQE deterministic control/dataflow model | model-only |
| B1 | GPU full-WQE deterministic control/dataflow model | model-only |
| B2 | real M0/M1/M2/M3 RTL, compact raw doorbell | RTL-only |

Question: how many counted producer/NIC control operations are required, and
what model/RTL handshake latencies are observable? This is not a hardware,
PCIe, CUDA, MAC, network, or commercial-RNIC performance comparison.

## Frozen first-party WQE model (not standard IB)

`model_wqe.py` was written and its schema frozen before the matrix. The WQE is
**128 bytes, 8-byte aligned, little endian**, and explicitly *not* an
InfiniBand/RoCE WQE. Eight 64-bit words plus 64 reserved zero bytes contain:
magic/version/flags; QPN/slot/request/debug identity; payload length/PMTU/derived
PSN count; start PSN/remote key; remote/local addresses; truncated control and
payload SHA-256 fingerprints. See the module docstring and `schema()` for exact
offsets, widths, and provenance.

B0 constructs in host memory; B1 constructs in GPU memory. Both then explicitly
transfer the complete 128-byte WQE to a NIC-resident ring, write an 8-byte dbrec
and 8-byte doorbell, and the NIC independently fetches and decodes all 128 bytes.
This avoids a free or arbitrarily favorable full-WQE baseline. Producer
construction is 20 declared abstract instructions/request; digest operands are
workload metadata, not a hidden hash-timing model. These counts are **model
accounting**, not measured CPU/GPU instructions.

All paths use the same `RequestSpec`, `semantic_request()`, and `dma_chunks()`.
The fixed chain lane normalization is recorded in every manifest: `slot_id=0`,
one local lane, one remote lane/key. Therefore slot/MR/PTE lookup diversity is
**not** covered or claimed.

## Event endpoints and units

* `doorbell_accepted`: B2 exact `submissionPipeIn` RDY/EN edge; B0/B1 modeled
  producer-to-NIC doorbell acceptance.
* `request_accepted`: B2 post-M0 `TxDmaReadRequest` tee dequeue, not internal
  decoder state; B0/B1 completion of modeled full-WQE fetch/decode.
* `dma_req_first/last`, `dma_cpl_first/last`: abstract DMA request/completion
  handshakes. B2 uses the real M1 request output and test-side completion input.
* `payload_first/payload_beat/payload_last`: payload-bearing handshakes.
  `payload_last.bytes` is the **whole message** byte count; `last_packet_bytes`
  is separate. `payload_sha256` is the full-message hash.
* `tx_commit`: M3 channel-buffer admission, **not** MAC transmission or ACK.
* `control_operation`: counted instruction/store/read operation with endpoint,
  kind, count, bytes, granularity, request association and index.

Times are integer model cycles; the declared model clock is 2 ns/cycle. They are
not achieved hardware clock or wire goodput. The independent checker recomputes
from `events.jsonl`; it never trusts `summary.json`.

## Matrix and actual coverage

`tools/run_matrix.py` runs a bounded **single-factor** design, not the full
Cartesian product. Base: 32 messages, 1 KiB, QP=1, outstanding=4, latency=20,
in-order, no stall, PMTU code 2. It varies one dimension at a time: messages
32/128; payload 64/1024/4096/16384; QP 1/2/4; outstanding 1/2/4/8; latency
0/20/100; order in-order/reverse-batch; stall none/bounded. It also runs a frozen
NIC full-WQE service sensitivity (fetch 8/16/32/64/128 bytes per cycle × decode
1/4/8 cycles), identical for B0 and B1. Seed is fixed at 0.

The aggregate is `submission-comparison.{csv,json}`. B2 uses only configurations
actually executed; every missing combination must remain explicitly missing.
See `REPORT.md` and `matrix-status.json` for actual pass/fail counts.

## Reproduction

From `/home/ziheng/rdma-ji/open-rdma-rtl`:

```sh
export PATH=/home/ziheng/rdma-ji/open-rdma-rtl/shared/tools/verilator_helpers:/home/ziheng/.local/opt/rdma-sim/bin:$PATH
export PYTHONPATH=/home/ziheng/rdma-ji/open-rdma-rtl/shared/python
PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
BSC=/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc
make preflight PYTHON="$PYTHON" BSC="$BSC"
"$PYTHON" -m unittest discover -s experiments/submission -p 'test_*.py' -v
"$PYTHON" experiments/submission/tools/run_matrix.py
"$PYTHON" experiments/submission/tools/e1.py aggregate --root results/experiments/E1
```

For B2, compile `experiments/submission/tb/E1M0DoorbellChain.bsv` into the
experiment-local build and run `cocotb/test_e1.py` through the existing shared
runner. `tools/run_b2.py` records the exact config-to-environment mapping. The
wrapper instantiates production modules unchanged and adds only observation
FIFOs. The build is expensive (roughly ten minutes for the first full M3 C++
compile in this environment); reuse the same build for subsequent cases.

## Independent checking and negative controls

`tools/e1.py` checks exact message sets, semantic fingerprints, DMA address and
length sequences, whole-message payload hashes, PSN/packet-index sets, control
operation counts, current active-source fingerprint and harness fingerprint.
`test_e1_checker.py` proves it rejects dropped doorbells, dropped DMA events,
modified payload bytes, modified payload fingerprints, wrong request
fingerprints and wrong source fingerprints. It also calls `validate_run` twice
to prove evidence validation is idempotent.

## Supported and unsupported claims

Supported: the frozen model's counted control bytes/operations; deterministic
model sensitivity; real B2 RTL request/DMA/packet behavior for executed cases;
correctness of the evidence checker on the listed negative controls.

Unsupported: real GPU/CPU instruction cost, PCIe transaction timing, physical
NIC latency/throughput, network/RX/ACK behavior, CQE correctness in this wrapper,
standard IB/MRC interoperability, slot/MR/PTE lookup scaling, and general B2
latency superiority from model-only B0/B1 timing. The 100-cycle DMA sweep is
strictly rate-increasing over the legal outstanding 1/2/4/8 points and does not
establish a plateau or distinct BDP boundary. Production FIFO occupancy/stall
reasons remain BLOCKED: the simulator exposes only a subset of M3 occupancy
counters, not complete M0/M1/M2/FIFO state; wrapper ready/notFull counters are
never substituted for FIFO depth. Charts are generated from validated aggregate
JSON with the dataviz workflow; CSV/JSON are the machine-readable evidence.
