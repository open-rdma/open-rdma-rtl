from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge, with_timeout

from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeOut
from openrdma_flow_tb.rx.bfm.common import pipe_get, reset_dut
from openrdma_flow_tb.rx.model.types import (
    RxNetworkConfig, RxParsedPacket, RxBufferRelease, RxTxFeedback, RxEcnEvent,
    RxError, tag,
)
from openrdma_flow_tb.rx.model.wire import (
    NetworkConfig, OP_WRITE_ONLY, buffered_frame, build_frame, build_ack_frame,
)


class TimingTB:
    def __init__(self, dut):
        self.dut = dut
        self.command = ActionMethod(dut, "command", dut.CLK)
        self.response = PipeOut(dut, "response", dut.CLK)

    async def transact(self, op, data=0):
        await with_timeout(self.command(op=op, data=data), 40, "us")
        return await pipe_get(self.response, self.dut.CLK)

    async def load(self, begin, shift, value, words):
        assert await self.transact(begin) == 0
        for index in range(words):
            assert await self.transact(shift, (value >> (index * 32)) & 0xFFFFFFFF) == 0

    async def configure(self):
        cfg = NetworkConfig()
        packed = RxNetworkConfig(
            localMac=cfg.local_mac, localIp=cfg.local_ip,
            peerMac=cfg.peer_mac, peerIp=cfg.peer_ip,
        ).pack()
        await self.load(0x10, 0x20, packed, 5)
        assert await self.transact(0x30) == 0

    async def submit(self, frame, lane, slot=1):
        descriptor = buffered_frame(frame, tag(lane, slot, 42))
        await self.load(0x40, 0x50, descriptor.pack(), 26)
        assert await self.transact(0x60 | lane) == 0
        return descriptor

    async def select(self, channel):
        for _ in range(200):
            result = await self.transact(0x70, channel)
            if result != 0xE0000004:
                return result
        raise AssertionError(f"输出 {channel} 长期为空")

    async def collect(self, channel, struct_type, width):
        header = await self.select(channel)
        words = (width + 31) // 32
        assert header == 0x80000000 | (width << 8) | words
        value = 0
        for index in range(words):
            value |= (await self.transact(0x80)) << (32 * index)
        assert value >> width == 0
        return struct_type.unpack(value)


@cocotb.test()
async def test_narrow_commands_preserve_all_lanes_and_all_output_bits(dut):
    tb = TimingTB(dut)
    await reset_dut(dut)
    await tb.configure()
    for lane in range(4):
        addr = 0xF123456789ABCDE0 + lane
        key = 0x89ABCDEF - lane
        frame = build_frame(
            opcode=OP_WRITE_ONLY, qpn=0xABCD, psn=0xFFFFF0 + lane,
            payload=bytes([lane]) * (lane + 1), remote_addr=addr,
            rkey=key, message_bytes=lane + 1, ecn=3,
        )
        descriptor = await tb.submit(frame, lane)
        packet = await tb.collect(lane, RxParsedPacket, 217)
        assert int(packet.payloadTag.pack()) == int(descriptor.tag.pack())
        assert int(packet.remoteAddr) == addr
        assert int(packet.rkey) == key
        assert int(packet.psn) == 0xFFFFF0 + lane
        assert int(packet.messageBytes) == lane + 1
        event = await tb.collect(9, RxEcnEvent, 52)
        assert int(event.lane) == lane and int(event.ecn) == 3

        ack = build_ack_frame(qpn=0xFEDCBA, psn=lane, aeth=0xA1B2C3D4, ecn=3)
        descriptor = await tb.submit(ack, lane, 2)
        feedback = await tb.collect(8, RxTxFeedback, 80)
        assert (int(feedback.qpn), int(feedback.psn), int(feedback.aeth)) == (
            0xFEDCBA, lane, 0xA1B2C3D4,
        )
        release = await tb.collect(4 + lane, RxBufferRelease, 14)
        assert int(release.tag.pack()) == int(descriptor.tag.pack())
        assert int((await tb.collect(9, RxEcnEvent, 52)).lane) == lane

        bad = bytearray(frame)
        bad[24] ^= 1
        descriptor = await tb.submit(bytes(bad), lane, 3)
        error = await tb.collect(10, RxError, 53)
        assert int(error.code) == 1 and int(error.psn) == 0xFFFFF0 + lane
        release = await tb.collect(4 + lane, RxBufferRelease, 14)
        assert int(release.tag.pack()) == int(descriptor.tag.pack())
    assert await tb.transact(0x90, 0) == 12
    assert await tb.transact(0x90, 1) == 28
    assert (await tb.transact(0)) >> 16 == 0x4D35


@cocotb.test()
async def test_narrow_protocol_rejects_partial_or_overwritten_records(dut):
    tb = TimingTB(dut)
    await reset_dut(dut)
    assert await tb.transact(0xA0) == 0xE0000001
    for channel in (11, 0x10000000, 0xFFFFFFFF):
        assert await tb.transact(0x70, channel) == 0xE0000001
    assert await tb.transact(0x30) == 0xE0000002
    assert await tb.transact(0x60) == 0xE0000002
    assert await tb.transact(0x80) == 0xE0000002
    await tb.configure()
    frame = build_frame(opcode=OP_WRITE_ONLY, qpn=3, psn=7, payload=b"abc",
                        remote_addr=0x123456789ABCDEF0, rkey=0xFEDCBA98, message_bytes=3)
    descriptor = buffered_frame(frame, tag(2, 1, 42))
    await tb.load(0x40, 0x50, descriptor.pack(), 26)
    assert await tb.transact(0x60) == 0xE0000005
    assert await tb.transact(0x62) == 0
    assert await tb.select(2) == 0x8000D907
    assert await tb.transact(0x70, 2) == 0xE0000003
    raw = 0
    for index in range(7):
        raw |= (await tb.transact(0x80)) << (32 * index)
    packet = RxParsedPacket.unpack(raw)
    assert int(packet.remoteAddr) == 0x123456789ABCDEF0
    assert int(packet.rkey) == 0xFEDCBA98
    assert await tb.transact(0x70, 2) == 0xE0000004
    assert (await tb.transact(0x90)) == 1


@cocotb.test()
async def test_command_response_backpressure_is_lossless(dut):
    tb = TimingTB(dut)
    await reset_dut(dut)
    # command、预解码和 response 各有两个存储位置。
    for _ in range(6):
        await tb.command(op=0, data=0)
    for _ in range(12):
        await RisingEdge(dut.CLK)
    assert not int(dut.RDY_command.value)
    for _ in range(6):
        assert (await pipe_get(tb.response, dut.CLK)) >> 16 == 0x4D35
    assert (await tb.transact(0)) >> 16 == 0x4D35


@cocotb.test()
async def test_busy_submit_does_not_block_commands_needed_to_drain_outputs(dut):
    tb = TimingTB(dut)
    await reset_dut(dut)
    await tb.configure()
    accepted = 0
    for psn in range(64):
        raw = build_frame(opcode=OP_WRITE_ONLY, qpn=7, psn=psn,
                          payload=b"x", message_bytes=1)
        descriptor = buffered_frame(raw, tag(0, psn % 16))
        await tb.load(0x40, 0x50, descriptor.pack(), 26)
        result = await tb.transact(0x60)
        if result == 0xE0000003:
            break
        assert result == 0
        accepted += 1
    else:
        raise AssertionError("未消费 packet 却始终未形成输入反压")
    assert (await tb.transact(0x90, 0)) == accepted
    for psn in range(accepted):
        packet = await tb.collect(0, RxParsedPacket, 217)
        assert int(packet.psn) == psn
    # BUSY 不丢弃已装载的 frame，可在读输出后直接重试。
    assert await tb.transact(0x60) == 0
    assert int((await tb.collect(0, RxParsedPacket, 217)).psn) == accepted
