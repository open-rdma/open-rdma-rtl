"""通过实际综合顶层的窄接口验证完整四 lane 数据可控、可观测。"""
from __future__ import annotations

import random

import cocotb
from cocotb.triggers import RisingEdge, with_timeout

from openrdma_flow_tb.cocotb_bsv import PipeIn, PipeOut
from openrdma_flow_tb.rx.bfm.common import pipe_get, pipe_put, reset_dut
from openrdma_flow_tb.rx.model.types import (
    RxBufferedFrame, RxError, RxPayloadReadRequest, RxPayloadReadResponse,
)
from openrdma_flow_tb.rx.model.wire import wire_beats


class QuartusTB:
    def __init__(self, dut):
        self.clock = dut.CLK
        self.command = PipeIn(dut, "command", self.clock)
        self.response = PipeOut(dut, "response", self.clock)

    async def transaction(self, opcode, lane=0, arguments=(), stall=0):
        await pipe_put(self.command, self.clock, opcode | (lane << 8))
        for word in arguments:
            await pipe_put(self.command, self.clock, word)
        for _ in range(stall):
            await RisingEdge(self.clock)
        header = await pipe_get(self.response, self.clock)
        assert header & 0x3FF == opcode | (lane << 8)
        count = (header >> 10) & 63
        status = header >> 16
        packed = 0
        for index in range(count):
            if stall:
                for _ in range(index % 4):
                    await RisingEdge(self.clock)
            packed |= (await pipe_get(self.response, self.clock)) << (index * 32)
        return status, count, packed

    async def send(self, lane, payload):
        for beat in wire_beats(payload):
            data = int(beat.data)
            args = [(data >> (32 * i)) & 0xFFFFFFFF for i in range(8)]
            args += [int(beat.be), int(beat.sof) | (int(beat.eof) << 1)]
            assert await self.transaction(1, lane, args) == (0, 0, 0)


@cocotb.test()
async def test_all_lanes_headers_payload_and_reuse(dut):
    tb = QuartusTB(dut)
    await reset_dut(dut)
    rng = random.Random(400)
    for lane in range(4):
        payload = rng.randbytes((1, 33, 97, 4138)[lane])
        await tb.send(lane, payload)
        status, count, raw = await tb.transaction(2, lane, stall=20)
        assert (status, count) == (0, 26)
        frame = RxBufferedFrame.unpack(raw)
        assert int(frame.tag.lane) == lane
        assert int(frame.bytes) == len(payload)
        assert int(frame.beats) == (len(payload) + 31) // 32
        for index, header in enumerate((frame.header0, frame.header1, frame.header2)):
            expected = int.from_bytes(payload[index * 32:(index + 1) * 32].ljust(32, b"\0"), "little")
            assert int(header) == expected
        indices = sorted({0, min(1, int(frame.beats) - 1), int(frame.beats) - 1})
        for index in indices:
            request = RxPayloadReadRequest(tag=frame.tag, wordIndex=index)
            assert await tb.transaction(3, lane, [int(request.pack())]) == (0, 0, 0)
            status, count, raw = await tb.transaction(4, lane, stall=25)
            assert (status, count) == (0, 17)
            response = RxPayloadReadResponse.unpack(raw)
            assert int(response.valid) == 1
            assert int(response.tag.pack()) == int(frame.tag.pack())
            assert int(response.wordIndex) == index
            for word, field in ((index, response.low), (index + 1, response.high)):
                expected = int.from_bytes(payload[word * 32:(word + 1) * 32].ljust(32, b"\0"), "little")
                assert int(field) == expected
        assert await tb.transaction(5, lane, [int(frame.tag.pack())]) == (0, 0, 0)
        request = RxPayloadReadRequest(tag=frame.tag, wordIndex=0)
        await tb.transaction(3, lane, [int(request.pack())])
        status, count, raw = await tb.transaction(4, lane)
        invalid = RxPayloadReadResponse.unpack(raw)
        assert int(invalid.valid) == int(invalid.low) == int(invalid.high) == 0
        status, count, raw = await tb.transaction(6, lane)
        assert (status, count) == (0, 2)
        assert int(RxError.unpack(raw).code) == 6
        await tb.send(lane, b"new generation")
        _, _, raw = await tb.transaction(2, lane)
        replacement = RxBufferedFrame.unpack(raw)
        assert int(replacement.tag.slot) == int(frame.tag.slot)
        assert int(replacement.tag.generation) == (int(frame.tag.generation) + 1) & 255


@cocotb.test()
async def test_status_bad_opcode_malformed_and_response_backpressure(dut):
    tb = QuartusTB(dut)
    await reset_dut(dut)
    for lane in range(4):
        status, count, flags = await tb.transaction(0, lane)
        assert (status, count) == (0, 1)
        assert flags & 0x15 == 0x15
        assert flags & 0x2A == 0
    assert await tb.transaction(255, 3) == (1, 0, 0)
    await tb.transaction(1, 2, [0xAA] + [0] * 7 + [5, 3])
    status, count, raw = await tb.transaction(6, 2, stall=30)
    assert (status, count) == (0, 2)
    assert int(RxError.unpack(raw).code) == 0

    async def producer():
        for _ in range(16):
            await pipe_put(tb.command, tb.clock, 0)

    task = cocotb.start_soon(producer())
    for _ in range(100):
        await RisingEdge(tb.clock)
    assert not task.done(), "响应不排空时命令流应最终受到反压"
    for _ in range(16):
        assert await pipe_get(tb.response, tb.clock) == (1 << 10)
        flags = await pipe_get(tb.response, tb.clock)
        assert flags & 0x15 == 0x15
    await with_timeout(task, 10_000, "ns")
