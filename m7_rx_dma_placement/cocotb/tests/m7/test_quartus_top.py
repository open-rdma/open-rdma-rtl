"""分字诊断口的端到端测试，复用权威 RX packed types。"""
from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge, with_timeout

from openrdma_flow_tb.cocotb_bsv import ActionMethod, ValueMethod
from openrdma_flow_tb.rx.bfm.common import reset_dut
from openrdma_flow_tb.rx.model.types import (
    RxDmaCompletion, RxDmaPayloadBeat, RxDmaRetire, RxDmaWriteRequest,
    RxPayloadReadRequest, RxPayloadReadResponse, RxBufferRelease, RxError,
)
from .test_dma_placement import admitted_packet


class DiagnosticTB:
    def __init__(self, dut):
        self.dut = dut
        self.clock = dut.CLK
        self.shift = ActionMethod(dut, "shiftIn", self.clock)
        self.execute = ActionMethod(dut, "execute", self.clock)
        self.word = ValueMethod(dut, "responseWord", self.clock)
        self.advance = ActionMethod(dut, "advanceResponse", self.clock)
        self.count = ValueMethod(dut, "responseWords", self.clock)

    async def command(self, op, lane=0, value=0, words=0, stall=0):
        for index in reversed(range(words)):
            await self.shift(word=(int(value) >> (32 * index)) & 0xFFFFFFFF)
        await self.execute(operation=op, lane=lane)

        async def wait_reply():
            while int(await self.count()) == 0:
                await RisingEdge(self.clock)
        await with_timeout(wait_reply(), 10000, "ns")
        count = int(await self.count())
        first = int(await self.word())
        for _ in range(stall):
            await RisingEdge(self.clock)
            assert int(await self.word()) == first
            assert int(await self.count()) == count
            assert int(self.dut.RDY_execute.value) == 0
            assert int(self.dut.RDY_shiftIn.value) == 0
        result = 0
        for index in range(count):
            result |= int(await self.word()) << (32 * index)
            await self.advance()
        return result


@cocotb.test()
async def test_diagnostic_all_lanes_and_retire(dut):
    tb = DiagnosticTB(dut)
    await reset_dut(dut)
    assert await tb.command(0, value=23, words=1) == 0
    packets = []
    for lane in range(4):
        payload = bytes((lane * 47 + i * 11) & 255 for i in range(35 + lane))
        start = 61 + lane
        packet = admitted_packet(lane, lane, 123 + lane, start, len(payload))
        packets.append(packet)
        assert await tb.command(1, lane, packet.pack(), 10) == 0
        status = await tb.command(10)
        assert status >> (66 + lane * 8) & 1
        request = RxDmaWriteRequest.unpack(await tb.command(4, lane, stall=5))
        assert int(request.globalSeq) == lane
        assert int(request.epoch) == 23
        assert int(request.bytes) == len(payload)
        frame = bytes(start) + payload
        rebuilt = bytearray()
        while len(rebuilt) < len(payload):
            read = RxPayloadReadRequest.unpack(await tb.command(6, lane))
            word = int(read.wordIndex)
            response = RxPayloadReadResponse(
                tag=read.tag, wordIndex=word, valid=1,
                low=int.from_bytes(frame[word*32:word*32+32].ljust(32, b"\0"), "little"),
                high=int.from_bytes(frame[word*32+32:word*32+64].ljust(32, b"\0"), "little"),
            )
            assert await tb.command(3, lane, response.pack(), 17) == 0
            beat = RxDmaPayloadBeat.unpack(await tb.command(5, lane, stall=5))
            assert int(beat.globalSeq) == lane and int(beat.epoch) == 23
            take = min(32, len(payload) - len(rebuilt))
            assert int(beat.be) == (1 << take) - 1
            assert int(beat.sop) == int(not rebuilt)
            assert int(beat.eop) == int(len(rebuilt) + take == len(payload))
            rebuilt += int(beat.data).to_bytes(32, "little")[:take]
        assert rebuilt == payload
    for lane in (3, 2, 1, 0):
        completion = RxDmaCompletion(globalSeq=lane, epoch=23, lane=lane, success=1)
        assert await tb.command(2, lane, completion.pack(), 3) == 0
        release = RxBufferRelease.unpack(await tb.command(7, lane))
        assert release.tag.pack() == packets[lane].payloadTag.pack()
    for seq in range(4):
        retired = RxDmaRetire.unpack(await tb.command(9, stall=3))
        assert int(retired.globalSeq) == seq
    status = await tb.command(10)
    assert status & ((1 << 64) - 1) == 4
    assert status >> 64 & 3 == 0
    assert int(dut.faulted.value) == 0


@cocotb.test()
async def test_diagnostic_bad_command_and_error_readback(dut):
    tb = DiagnosticTB(dut)
    await reset_dut(dut)
    assert await tb.command(15) == 0xBAD00001
    assert await tb.command(1) == 0xBAD00001  # 缺少 input staging words
    assert await tb.command(0, value=7, words=1) == 0
    packet = admitted_packet(0, 0, 88, 63, 32)
    assert await tb.command(1, 0, packet.pack(), 10) == 0
    await tb.command(4, 0)
    read = RxPayloadReadRequest.unpack(await tb.command(6, 0))
    response = RxPayloadReadResponse(tag=read.tag, wordIndex=int(read.wordIndex),
                                     valid=0, low=0, high=0)
    assert await tb.command(3, 0, response.pack(), 17) == 0
    error = RxError.unpack(await tb.command(8, 0, stall=10))
    assert int(error.code) == 10
    release = RxBufferRelease.unpack(await tb.command(7, 0))
    assert release.tag.pack() == packet.payloadTag.pack()
    status = await tb.command(10)
    assert status >> 64 & 1 == 1
    assert status & ((1 << 64) - 1) == 0
    assert int(dut.faulted.value) == 1
