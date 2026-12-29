#!/usr/bin/env python3
"""Verify that N is a real DMA transaction capacity, not just a BFM setting.

For each variant, submit N single-window messages without consuming their
requests. After N requests are visible, the (N+1)th request must remain absent.
Then complete/consume those N, and verify the next request can be admitted.
"""
from __future__ import annotations
import json, os
from pathlib import Path
import cocotb
from cocotb.triggers import RisingEdge
from bfm.dma import DmaTB, run_dma_scenario
from model.dma import completion_beats, expected_done, expected_payload, make_message, DmaScoreboard

OUT = Path(os.environ["E3_EVIDENCE_DIR"])


async def drain_one(tb, message, request=None):
    if request is None:
        request = await tb.get_request()
    for beat in completion_beats(request):
        await tb.put_completion(beat)
    for expected in expected_payload([message]):
        actual = await tb.get_payload()
        DmaScoreboard.compare_struct(expected, actual, "capacity.payload", 0)
    actual_done = await tb.get_done()
    DmaScoreboard.compare_struct(expected_done([message])[0], actual_done, "capacity.done", 0)


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def outstanding_capacity_and_reuse(dut):
    n = int(os.environ["E3_DMA_OUTSTANDING"])
    tb = DmaTB(dut)
    await tb.reset()
    messages = [make_message(0x900+i, i, 0x1000000+i*0x2000, 128) for i in range(n+1)]
    async def submit_all():
        for message in messages:
            await tb.put_message(message)
    cocotb.start_soon(submit_all())
    observed = []
    requests = []
    for i in range(n):
        request = await tb.get_request()
        requests.append(request)
        observed.append(int(request.tag))
    assert len(set(observed)) == n, {"expected_distinct_live_slots": n, "tags": observed}
    # The extra message has entered normalizer/registration state, but no more
    # than N transaction slots may expose a request.
    for _ in range(100):
        assert not await tb.dma_request.not_empty(), "request beyond configured DMA outstanding capacity"
        await RisingEdge(tb.clock)
    for message, request in zip(messages[:n], requests):
        await drain_one(tb, message, request)
    await drain_one(tb, messages[n])
    for _ in range(16):
        assert not await tb.dma_request.not_empty()
        assert not await tb.payload.not_empty()
        assert not await tb.done.not_empty()
        await RisingEdge(tb.clock)
    (OUT/"capacity-result.json").write_text(json.dumps({
        "outstanding":n,"observed_live_tags":observed,"status":"PASS",
        "checks":["N distinct live requests","N+1 request blocked for 100 cycles",
                  "all payload/done matched","slot reuse after retirement","no trailing events"]
    },indent=2,sort_keys=True)+"\n")


@cocotb.test(timeout_time=10_000_000, timeout_unit="ns")
async def bounded_reset_after_inflight_request(dut):
    n = int(os.environ["E3_DMA_OUTSTANDING"])
    tb = DmaTB(dut)
    await tb.reset()
    message = make_message(0xB00, 1, 0x2000000, 128)
    async def submit_one():
        await tb.put_message(message)
    submit_task = cocotb.start_soon(submit_one())
    request = await tb.get_request()
    await submit_task
    assert int(request.tag) < (1 << max(1, (n-1).bit_length()))
    # Reset with a live request and no completion: no stale payload/done may
    # survive, and new messages must be accepted by the reset generation.
    # Hold reset without starting a second clock coroutine.
    tb.resetn.value = 0
    for _ in range(4):
        await RisingEdge(tb.clock)
    tb.resetn.value = 1
    for _ in range(4):
        await RisingEdge(tb.clock)
    messages = [make_message(0xB01+i, i, 0x3000000+i*0x2000, 256) for i in range(max(2,n))]
    await run_dma_scenario(tb, messages, completion_order="reverse",
                           prime_outstanding=n, event="post-reset")
    for _ in range(16):
        assert not await tb.dma_request.not_empty()
        assert not await tb.payload.not_empty()
        assert not await tb.done.not_empty()
        await RisingEdge(tb.clock)
    # Recycle each physical slot many times; generation must not become a slot
    # bit, especially for N=1/2. Every request, payload and done is scorechecked.
    reuse_messages = [make_message(0xC00+i, i, 0x4000000+i*0x2000, 129+(i%3)) for i in range(64)]
    reused = await run_dma_scenario(tb, reuse_messages, completion_order="round_robin",
                                    prime_outstanding=n, event="generation-reuse")
    tags = [int(r.tag) for r in reused]
    assert all((tag & 7) < n for tag in tags)
    assert max(tag >> 3 for tag in tags) >= 7
    (OUT/"reuse-result.json").write_text(json.dumps({"outstanding":n,"status":"PASS",
        "messages":64,"tags":tags,"generation_max":max(tag >> 3 for tag in tags)},indent=2,sort_keys=True)+"\n")
    (OUT/"reset-result.json").write_text(json.dumps({
        "outstanding":n,"status":"PASS","live_tag_before_reset":int(request.tag),
        "checks":["inflight request discarded by reset","post-reset payload/done differential","no trailing events"]
    },indent=2,sort_keys=True)+"\n")
