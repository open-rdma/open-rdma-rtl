"""Retirement pipeline checks: full output queue, pending token, sticky fault."""
import cocotb
from cocotb.triggers import RisingEdge

from openrdma_flow_tb.rx.bfm.common import assert_pipe_empty, pipe_get, pipe_put, reset_dut
from openrdma_flow_tb.rx.model.types import RxBufferRelease, RxDmaCompletion, RxDmaRetire, RxError
from tests.m7.test_dma_placement import DmaTB, admitted_packet


async def submit_completed(tb, seq):
    lane = seq % 4
    packet = admitted_packet(lane, seq, 100 + seq, 0, 1)
    payload = bytes([seq & 255])
    await pipe_put(tb.admitted[lane], tb.clock, packet)
    await tb.service_packet(lane, payload, payload)
    await pipe_put(tb.completions[lane], tb.clock,
                   RxDmaCompletion(globalSeq=seq, epoch=1, lane=lane, success=1))
    released = await pipe_get(tb.releases[lane], tb.clock, RxBufferRelease)
    assert released.tag.pack() == packet.payloadTag.pack()
    for _ in range(8):
        await RisingEdge(tb.clock)


@cocotb.test()
async def test_retire_full_queue_preserves_pending_and_order(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    await tb.initialize()
    for seq in range(12):
        await submit_completed(tb, seq)
    assert int(await tb.head()) == 8, "head advanced without retire FIFO capacity"
    first = await tb.retire.first()
    for _ in range(32):
        await RisingEdge(tb.clock)
        assert await tb.retire.first() == first
        assert int(await tb.head()) == 8
        assert not int(await tb.fault())
    values = [await pipe_get(tb.retire, tb.clock, RxDmaRetire) for _ in range(12)]
    assert [int(item.globalSeq) for item in values] == list(range(12))
    assert int(await tb.head()) == 12
    await assert_pipe_empty(tb.retire, tb.clock, cycles=32)
    for errors in tb.errors:
        await assert_pipe_empty(errors, tb.clock, cycles=2)


@cocotb.test()
async def test_fault_freezes_selected_retire_token(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    await tb.initialize()
    for seq in range(9):
        await submit_completed(tb, seq)
    assert int(await tb.head()) == 8
    await pipe_put(tb.completions[3], tb.clock,
                   RxDmaCompletion(globalSeq=999, epoch=1, lane=3, success=1))
    error = await pipe_get(tb.errors[3], tb.clock, RxError)
    assert int(error.code) == 9
    assert int(await tb.fault()) == 1
    values = [await pipe_get(tb.retire, tb.clock, RxDmaRetire) for _ in range(8)]
    assert [int(item.globalSeq) for item in values] == list(range(8))
    await assert_pipe_empty(tb.retire, tb.clock, cycles=32)
    assert int(await tb.head()) == 8, "pending token committed after a sticky fault"
    for admitted in tb.admitted:
        assert not await admitted.not_full()
