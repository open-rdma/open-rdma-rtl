"""32-bit 窄测试口的协议、快照与输出反压回归。"""
from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge, with_timeout

from openrdma_flow_tb.cocotb_bsv import ActionMethod, ActionValueMethod
from openrdma_flow_tb.rx.bfm.common import reset_dut
from openrdma_flow_tb.rx.model.types import RxAdmittedPacket, RxBufferRelease, RxFeedback, RxReceiveProgress
from openrdma_flow_tb.rx.model.wire import OP_WRITE_FIRST, OP_WRITE_LAST, OP_WRITE_MIDDLE, OP_WRITE_ONLY
from tests.m6.test_rq_bitmap import RKEY, parsed, qp_config


class NarrowTB:
    def __init__(self, dut):
        self.dut = dut
        self.request = ActionMethod(dut, "request", dut.CLK)
        self.response = ActionValueMethod(dut, "response", dut.CLK)

    async def command(self, opcode, index=0, data=0):
        async def transaction():
            await self.request(word=(opcode << 24) | (index << 16))
            await self.request(word=data)
            return int(await self.response())
        return await with_timeout(transaction(), 10_000, "ns")

    async def stage(self, value):
        raw = int(value.pack())
        for i in range(10):
            assert await self.command(1, i, (raw >> (32 * i)) & 0xFFFFFFFF) == 0

    async def snapshot(self, kind, index=0):
        assert await self.command(kind, index) == 0
        return await self.read_snapshot()

    async def read_snapshot(self):
        result = 0
        for i in range(10):
            result |= (await self.command(2, i)) << (32 * i)
        return result

    async def initialize(self):
        for i in range(4):
            await self.stage(qp_config(7 + i, 100 + 100 * i, i))
            assert await self.command(0x10, i) == 0
        assert await self.command(0x11) == 0


@cocotb.test()
async def test_narrow_all_lanes_config_outputs_snapshot_reset(dut):
    tb = NarrowTB(dut)
    await reset_dut(dut)
    assert await tb.command(0) == 0x4D360001
    assert await tb.command(0x20) == 1  # 未 start，BUSY 不能阻塞后续命令。
    assert await tb.command(0x30) == 2
    assert await tb.command(0xFF) == 3
    assert await tb.command(1, 10) == 3
    await tb.initialize()
    assert await tb.command(0x11) == 3
    for lane in range(4):
        packet = parsed(lane, 100 + 100 * lane, OP_WRITE_ONLY, 4, qpn=7 + lane,
                        remote_addr=0x2000, rkey=RKEY, message_bytes=4)
        await tb.stage(packet)
        assert await tb.command(0x20, lane) == 0
        for _ in range(80):
            await RisingEdge(dut.CLK)
        admitted = RxAdmittedPacket.unpack(await tb.snapshot(0x30, lane))
        assert int(admitted.globalSeq) == lane
        assert int(admitted.qp) == lane
        assert int(admitted.dmaAddr) == 0x9000
        assert int(admitted.messageComplete) == 1
        feedback = RxFeedback.unpack(await tb.snapshot(0x32))
        assert int(feedback.ackPsn) == 100 + 100 * lane
        progress = RxReceiveProgress.unpack(await tb.snapshot(0x34, lane))
        assert int(progress.ackPsn) == int(feedback.ackPsn)
        assert await tb.command(0x30, lane) == 2
        assert await tb.command(0x31, lane) == 2
    status = await tb.snapshot(0x35)
    assert status & ((1 << 64) - 1) == 4
    assert (status >> 64) & 3 == 2
    # 普通读取不刷新快照；即使核心有其它状态活动，逐 word 读仍为同一份值。
    assert await tb.read_snapshot() == status
    assert await tb.command(0x33) == 2
    bad = parsed(0, 101, OP_WRITE_ONLY, 4, remote_addr=0x2000,
                 rkey=0xDEADBEEF, message_bytes=4)
    await tb.stage(bad)
    assert await tb.command(0x20) == 0
    for _ in range(80):
        await RisingEdge(dut.CLK)
    assert (await tb.snapshot(0x35) >> 64) & 1 == 1
    assert await tb.command(0x20) == 4
    assert await tb.command(0x33) == 0
    assert await tb.command(0x31) == 0
    # reset 必须清除 fail-stop、start 和半帧命令，允许重新配置。
    await tb.request(word=0x01000000)
    dut.RST_N.value = 0
    for _ in range(4):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(dut.CLK)
    assert await tb.command(0) == 0x4D360001
    assert await tb.snapshot(0x35) == 0
    await tb.initialize()


@cocotb.test()
async def test_narrow_full_core_input_busy_can_still_drain(dut):
    tb = NarrowTB(dut)
    await reset_dut(dut)
    await tb.initialize()
    accepted = 0
    for n in range(80):
        packet = parsed(0, 100 + n, OP_WRITE_ONLY, 1, remote_addr=0x2000 + n,
                        rkey=RKEY, message_bytes=1, generation=n)
        await tb.stage(packet)
        status = await tb.command(0x20)
        if status == 1:
            break
        assert status == 0
        accepted += 1
    else:
        assert False, "必须实际填满 core/FIFO，而非只测少量缓冲"
    status = await tb.snapshot(0x35)
    committed = status & ((1 << 64) - 1)
    assert committed == 32
    assert accepted > committed
    # BUSY 后仍能通过同一个口排空反馈和 admitted，恢复进度，无自锁。
    for n in range(accepted):
        for opcode in (0x30, 0x32):
            async def get_one():
                while True:
                    result = await tb.command(opcode)
                    if result == 0:
                        return
                    assert result == 2
            await with_timeout(get_one(), 20_000, "ns")
        packet = RxFeedback.unpack(await tb.read_snapshot())
        assert int(packet.ackPsn) == 100 + n
    assert (await tb.snapshot(0x35) & ((1 << 64) - 1)) == accepted
    assert await tb.command(0x30) == 2
    assert await tb.command(0x32) == 2


@cocotb.test()
async def test_narrow_pending_ram_requeue_and_replacement(dut):
    """Exercise actual pending RAM writes/reads, not just empty-RAM lookups."""
    tb = NarrowTB(dut)
    await reset_dut(dut)
    await tb.initialize()

    async def inject(packet):
        await tb.stage(packet)
        assert await tb.command(0x20, int(packet.lane)) == 0

    async def pop(opcode, lane=0):
        async def wait_item():
            while True:
                status = await tb.command(opcode, lane)
                if status == 0:
                    return await tb.read_snapshot()
                assert status == 2
        return await with_timeout(wait_item(), 20_000, "ns")

    middle = parsed(1, 101, OP_WRITE_MIDDLE, 244, generation=3)
    last = parsed(2, 102, OP_WRITE_LAST, 28, generation=4)
    await inject(middle)
    await inject(last)
    assert await tb.command(0x30, 1) == 2
    assert await tb.command(0x30, 2) == 2
    first = parsed(0, 100, OP_WRITE_FIRST, 228, remote_addr=0x2000,
                   rkey=RKEY, message_bytes=500, generation=2)
    await inject(first)
    admitted = [RxAdmittedPacket.unpack(await pop(0x30, lane)) for lane in range(3)]
    for packet, original, address in zip(admitted, (first, middle, last), (0x9000, 0x90E4, 0x91D8)):
        assert int(packet.psn) == int(original.psn)
        assert int(packet.payloadTag.pack()) == int(original.payloadTag.pack())
        assert int(packet.payloadBytes) == int(original.payloadBytes)
        assert int(packet.dmaAddr) == address
    assert {int(packet.globalSeq) for packet in admitted} == {0, 1, 2}
    feedback = [RxFeedback.unpack(await pop(0x32)) for _ in range(3)]
    assert int(feedback[-1].ackPsn) == 102
    assert await tb.command(0x33) == 2
    assert (await tb.snapshot(0x35) & ((1 << 64) - 1)) == 3

    # Reset leaves RAM contents intact: valid bits must hide every old slot.
    dut.RST_N.value = 0
    for _ in range(4):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(dut.CLK)
    await tb.initialize()
    poison = parsed(1, 100, OP_WRITE_MIDDLE, 244, generation=7)
    await inject(poison)
    for _ in range(16):
        await RisingEdge(dut.CLK)
    replacement = parsed(0, 100, OP_WRITE_FIRST, 228, remote_addr=0x2000,
                         rkey=RKEY, message_bytes=500, generation=8)
    await inject(replacement)
    release = RxBufferRelease.unpack(await pop(0x31, 1))
    assert int(release.tag.pack()) == int(poison.payloadTag.pack())
    admitted_first = RxAdmittedPacket.unpack(await pop(0x30))
    assert int(admitted_first.payloadTag.pack()) == int(replacement.payloadTag.pack())
    assert int(admitted_first.globalSeq) == 0
    assert int(admitted_first.psn) == 100
    assert int(admitted_first.dmaAddr) == 0x9000
    assert await tb.command(0x33) == 2
    assert ((await tb.snapshot(0x35) >> 64) & 1) == 0
