# Bounded RTL formal evidence

These proofs use Yosys internal SAT against Verilog regenerated from the active
local BSV sources. They are bounded proofs, not unbounded verification and not
proofs of the complete OpenRDMA system.

## Raw doorbell decoder

Run:

```bash
cd /home/ziheng/rdma-ji/open-rdma-rtl/m0_doorbell_analysis/formal
DEPTH=12 ./run_formal.sh
```

The harness instantiates the actual `mkTestDoorbellDecoder` and BSC `FIFO2.v`.
It assumes an initial reset and legal aligned 8-byte, full-byte-enable writes to
QP0-QP3 doorbell addresses, with enqueue/dequeue only when ready. Independent
queue and output checks cover QPN/token conservation, ordering, no unsolicited
output (including while an output remains stalled), output stability under
stall, and bounded queue depth.

The decoder proof assumes legal inputs. Separate Icarus negative gates exercise
invalid doorbell writes: the decoder gate covers out-of-window/unaligned
addresses, wrong store sizes and partial byte enables; the M0 token gate drives
the real raw doorbell and checks fail-stop for nonzero flags and nonzero opcode.
Neither gate is an exhaustive proof of every invalid input.

The implemented GPU ABI has one accepted submission semantic: an aligned 8-byte,
full-byte-enable write with `flags[7:0] == 0` and `opcode[59:58] == 0`
(`WRITE_RELAXED`). Nonzero flags and the other three opcode encodings are invalid,
not alternate GPU modes. The decoded-submission Python/test seam is not a second
hardware ABI.

The Icarus `test-token-negative` gate drives the real raw doorbell through M0 and
checks the exact fail-stop assertions for nonzero flags and nonzero opcode:

```bash
make -C m0_doorbell_analysis test-token-negative TARGET=doorbell SIM=icarus \
  PYTHON=/home/ziheng/.venvs/rdma-cocotb2/bin/python3 \
  BSC=/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc
```

These are two focused invalid-token cases, not exhaustive formal verification of
all M0 configuration errors or all token-bit combinations.

## MRC packet-count pipeline

Run:

```bash
cd /home/ziheng/rdma-ji/open-rdma-rtl/m0_doorbell_analysis/formal
DEPTH=60 ./run_formal_packet_count.sh
```

The harness instantiates the actual `mkTestQpPacketCountPipeline` and BSC FIFO
primitives. For legal nonzero MRC lengths, PMTU codes 0-4, and `mrcProfile=1`, an
independent request queue checks the response count against
`1 + floor((len - 1) / (256 << pmtu))`, QPN/PMTU preservation, response ordering,
no unsolicited output, and output stability under stall.

Current results:

- `proof-packet-count-mrc-depth40.log`: SAT success.
- `proof-packet-count-mrc-depth60.log`: SAT success.

Legacy-profile counting, invalid PMTU codes, queue liveness under arbitrary
fairness, and full M0/M1/M2/M3 behavior are outside this proof. The separate
cocotb profile regression checks 2622 exact legacy/MRC vectors, including maximum
`TxLength`; it is randomized/bounded testing, not a formal proof.
