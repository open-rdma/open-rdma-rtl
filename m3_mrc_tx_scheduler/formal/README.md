# Bounded EV/Path Table proof

Run:

```bash
cd /home/ziheng/rdma-ji/open-rdma-rtl/m3_mrc_tx_scheduler/formal
DEPTH=10 ./run_formal_path64.sh
```

The proof rebuilds `mkTestEvPathTable` from the active BSV. It configures one
EV slot and one Path Table entry with symbolic `pathId` in `0..63` and a
symbolic IPv4 destination. After the resolver cache-refresh prefix it checks
that the selected path ID and destination are preserved without truncation and
that the path remains usable.

This is bounded SAT evidence for the resolver's address/decode behavior. It is
not a proof of the full 8x8 ns-3 fabric, packet transport, congestion control,
queue behavior, EV fairness/liveness, or complete OpenRDMA correctness.

## EV feedback safety

```bash
DEPTH=32 ./run_formal_ev_feedback.sh
```

This proof configures path 63, injects stale-generation ECN followed by
current-generation ECN, and checks that stale feedback is ignored, current ECN
suppresses selection during the cooldown, and the path becomes usable again
after the configured hold. It is bounded state-machine evidence, not proof of
an on-wire ECN/CNP protocol, a sender rate controller, or network convergence.
