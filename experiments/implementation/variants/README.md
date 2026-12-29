# E3 V2/V3 architecture variants

## Scope and provenance

These are real experiment-local derivations of the production compact M0
frontend. They are **not** wrapper registers, disconnected tables, or software
models. Each generated tree contains the complete production M0-M3 TX:

- raw `GdrpDoorbellWrite` decoder and all external configuration/DMA interfaces;
- 4 QPs, 16 payload slots, 16 MRs, 128 PTEs;
- production packet-count/PSN reservation pipeline and fail-stop assertions;
- unchanged production `M0MessageAdapter`, `DmaPhaseAIntegration`, M1, M2, M3.

`derive_sources.py` records the exact production input SHA-256 values in
`provenance.json`, then emits literal `v2/src` and `v3/src` trees. Literal
elaboration is intentional: BSC 2025.01 rejects `Integer` value parameters for
these synthesizable FIFO/table modules, and a runtime mux would not represent a
controlled implementation variant.

## Actual architecture differences

| Parameter | V2 | V3 |
|---|---:|---:|
| Slot/MR/PGT/QP request + response FIFO depth | 1 | 4 |
| Frontend pending/context FIFO depth | 1 query / 2 elastic | 4 query / 4 elastic |
| Indexed Slot/MR/PGT read | production direct response | two extra full-response registered snapshot stages |
| Tables | same 16/16/128 register state | same 16/16/128 register state |
| QP PSN divider | unchanged production 25-stage pipeline | unchanged production 25-stage pipeline |

V3's additional stages carry the complete response (including the indexed table
entry), not merely a tag. They are placed after the real indexed read. No
external request fields, ordering rules, assertions, backpressure semantics,
QPN/token handling, or PSN accounting were removed or weakened.

## Reproduce

```sh
python3 experiments/implementation/variants/derive_sources.py
python3 experiments/implementation/variants/tools/check_evidence.py
```

The runner `run_sim.py` is experiment-local and writes only below
`results/experiments/E3-variants/`. Successful simulation requires the matching
Python 3.13/cocotb 2/Verilator 5 installation; Python 3.10 cocotb has an ABI
mismatch with this Verilator build. Compiler/toolchain failures are retained in
the raw logs, not hidden.

## Evidence

See `results/experiments/E3-variants/REPORT.md` and
`results/experiments/E3-variants/independent-check.json`. Equivalence is
semantic, not cycle-identical. Random simulation is not a formal proof. This is
M0-M3 TX scope, not full-NIC or board signoff. V0 remains BLOCKED for end-to-end
equivalence: an experiment-local full-WQE fetch/decode/split frontend exists and
compiles, but its multi-WQE differential tests still expose state bugs. See
`../../E3/reports/V0_IMPLEMENTATION_GAP.md` for the exact ownership contract and
preserved failures.
