"""E3 variant differential equivalence tests against production semantic model.

Each run records raw semantic observations from the real M0-M3 chain. A
separate checker compares V1 reference events with V2/V3 events field-for-field;
timing is recorded but intentionally not required to match across architectures.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

from m0_chain_bfm import M0ChainTB, M0Submission, run_m0_chain_scenario
from m0_chain_model import M0RefModel, make_token
from openrdma_flow_tb.tx.model.m3 import MacIpConfig
from tests.test_m0_chain import bring_up
from openrdma_flow_tb.cocotb_bsv import Struct
from openrdma_flow_tb.tx.model.dma_phasea import DmaReadRequest, DmaMessageDone
from openrdma_flow_tb.tx.bfm.m3 import collect_commit, collect_frame

CFG = MacIpConfig(srcMac=0x020000000001, dstMac=0x020000000002, srcIp=0x0A000001, dstIp=0x0A000002)
OUT = Path(os.environ.get("E3_EVIDENCE_DIR", "."))


def fields(value):
    return {name: int(getattr(value, name)) for name in value._members_def}


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def differential_equivalence(dut):
    suite = os.environ.get("E3_SUITE", "equivalence")
    variant = os.environ.get("E3_VARIANT", "v2")
    seed = int(os.environ.get("E3_SEED", "1"))
    tb = M0ChainTB(dut, doorbell_bar_offset=0x1000)
    await tb.reset()
    model = M0RefModel()
    # PSN starts near wrap so sequential reservations exercise 24-bit wrap.
    starts = {0: 0xFFFFF0, 1: 0xFFFFFF, 2: 0x800000, 3: 0x10}
    await bring_up(tb, model, qps={0: 0, 1: 1, 2: 2, 3: 3},
                   slots={0: (0, 0x8000)}, psn_starts=starts)
    # Multi-slot and cross-page accesses. Legal 4 KiB page translations are
    # configured by bring_up for 32 KiB of physical payload.
    # Deterministic randomized legal traffic. Queue pressure exercises ordered
    # query/response pairing; lengths cross packet, page and 1 KiB DMA bounds.
    import random
    rng = random.Random(seed)
    boundary_lengths = [1, 31, 96, 228, 244, 484, 500, 511, 512, 1012, 1500, 2048, 4095, 4096, 4097, 8192]
    messages = [M0Submission(rng.randrange(4), 0, length, debug_seq=index & 0xF)
                for index, length in enumerate(boundary_lengths)]
    messages += [M0Submission(rng.randrange(4), 0, rng.randrange(1, 8193), debug_seq=(index + 16) & 0xF)
                 for index in range(24)]
    observations = []
    original_submit = model.submit
    expected_requests = []

    def record_submit(qpn, token):
        requests = original_submit(qpn, token)
        expected_requests.extend(requests)
        return requests

    model.submit = record_submit
    # The scenario already compares all requests, completions, frames and commits
    # to the independent production reference model. Here we additionally retain
    # a canonical semantic digest for direct V1/V2/V3 comparison.
    actual_requests = []

    async def record_dma(request, index):
        actual_requests.append(fields(request))
        observations.append({"event": "dma_request", "time_ps": cocotb.utils.get_sim_time("ps"), "fields": fields(request)})

    if suite != "reset":
        await run_m0_chain_scenario(tb, model, messages, CFG, request_latency_cycles=3,
                                    prime_outstanding=4, completion_order="round_robin",
                                    on_dma_request=record_dma, timeout_ns=10_000_000)
    for _ in range(4):
        await RisingEdge(tb.clock)
    # Reset all production state and restart PSN/request identities.
    tb.resetn.value = 0
    for _ in range(4):
        await RisingEdge(tb.clock)
    tb.resetn.value = 1
    for _ in range(4):
        await RisingEdge(tb.clock)
    model = M0RefModel()
    await bring_up(tb, model, qps={0: 0, 1: 1, 2: 2, 3: 3},
                   slots={0: (0, 0x8000)}, psn_starts=starts)
    await run_m0_chain_scenario(tb, model, messages[:8], CFG, request_latency_cycles=1,
                                prime_outstanding=2, completion_order="reverse",
                                timeout_ns=10_000_000)
    semantic = {
        "variant": variant, "seed": seed, "suite": suite,
        "request_count": len(actual_requests),
        "requests": actual_requests,
        "request_sha256": hashlib.sha256(json.dumps(actual_requests, sort_keys=True).encode()).hexdigest(),
        "next_request_id": model.next_request_id,
        "next_psn": {str(k): v for k, v in sorted(model.next_psn.items())},
    }
    (OUT / "semantic.json").write_text(json.dumps(semantic, indent=2, sort_keys=True) + "\n")
    (OUT / "events.jsonl").write_text("".join(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n" for event in observations))
    dut._log.info("E3 semantic digest %s", semantic["request_sha256"])
