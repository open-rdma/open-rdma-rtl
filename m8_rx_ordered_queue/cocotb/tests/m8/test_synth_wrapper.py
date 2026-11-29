"""直接驱动生产窄接口，验证字段守恒、拒绝路径和响应背压。"""
from __future__ import annotations

import cocotb
from cocotb.triggers import Timer
from openrdma_flow_tb.rx.model.types import (
    RxCompletion, RxError, RxFlagDmaRequest, RxFlagDmaResponse, RxOrderedCredit,
    RxOrderedFlagIngress,
)
from tests.m8.test_ordered_queue import qp_config, retired, RKEY

WORDS = {0: 0, 1: 1, 2: 0, **dict.fromkeys(range(0x10, 0x14), 9),
         0x20: 6, 0x21: 6, 0x22: 3, **dict.fromkeys(range(0x30, 0x34), 0),
         **dict.fromkeys(range(0x40, 0x44), 0)}


class SynthTB:
    def __init__(self, dut):
        self.dut = dut

    async def tick(self):
        d = self.dut
        d.CLK.value = 0
        await Timer(1.25, unit="ns")
        sample = (int(d.cmd_ready.value), int(d.rsp_valid.value), int(d.rsp_data.value))
        d.CLK.value = 1
        await Timer(1.25, unit="ns")
        return sample

    async def reset(self):
        d = self.dut
        d.RST_N.value = 0
        d.cmd_valid.value = 0
        d.cmd_data.value = 0
        d.rsp_ready.value = 0
        for _ in range(4):
            await self.tick()
        d.RST_N.value = 1
        for _ in range(4):
            await self.tick()

    async def send_word(self, word):
        self.dut.cmd_data.value = word
        self.dut.cmd_valid.value = 1
        for _ in range(120):
            ready, _, _ = await self.tick()
            if ready:
                self.dut.cmd_valid.value = 0
                return
        raise AssertionError("命令接收超时")

    async def read_word(self, stall=0):
        d = self.dut
        d.rsp_ready.value = 0
        # 响应期间持续尝试发送另一命令，检查不会偷接收。
        d.cmd_valid.value = 1
        d.cmd_data.value = 0x4D000000
        for _ in range(120):
            ready, valid, word = await self.tick()
            if valid:
                break
        else:
            raise AssertionError("响应超时，可能存在错误的隐式 guard")
        assert ready == 0
        for _ in range(stall):
            assert await self.tick() == (0, 1, word), "响应背压时不稳定"
        d.rsp_ready.value = 1
        assert await self.tick() == (0, 1, word)
        d.rsp_ready.value = 0
        d.cmd_valid.value = 0
        return word

    async def response(self, op, stall=0):
        header = await self.read_word(stall)
        assert header >> 24 == 0x52
        assert (header >> 16) & 0xFF == op
        count = (header >> 8) & 0xFF
        assert count in (0, 1, 2, 3, 7)
        value = 0
        for _ in range(count):
            value = (value << 32) | await self.read_word(stall)
        return header & 0xFF, value, count

    async def command(self, op, payload=0, stall=0):
        raw = payload.pack() if hasattr(payload, "pack") else payload
        count = WORDS[op]
        await self.send_word(0x4D000000 | (op << 16) | (count << 8))
        for i in reversed(range(count)):
            await self.send_word((raw >> (32 * i)) & 0xFFFFFFFF)
        return await self.response(op, stall)

    async def accepted(self, op, payload=0):
        assert await self.command(op, payload) == (0, 0, 0)

    async def get(self, op, value_type):
        for _ in range(80):
            status, raw, count = await self.command(op, stall=2)
            if status == 1:
                assert (raw, count) == (0, 0)
                continue
            assert status == 0
            assert count == (value_type.width() + 31) // 32
            return value_type.unpack(raw)
        raise AssertionError("输出持续为空")


@cocotb.test()
async def test_full_width_commands_and_backpressure(dut):
    tb = SynthTB(dut)
    await tb.reset()
    assert len(dut.cmd_data) == len(dut.rsp_data) == 32
    assert await tb.command(2) == (3, 0, 0), "缺少 epoch 的 START 应拒绝"
    for op in range(0x30, 0x34):
        assert await tb.command(op) == (1, 0, 0), "空 GET 必须立即回复"
    await tb.accepted(1, 0xA55A)
    cfgs = []
    for bank in range(4):
        cfg = qp_config(0x812345 + bank, 0x123450 + bank,
            virtualBase=0x1210000000 + bank * 0x100000,
            physicalBase=0x34A0000000 + bank * 0x100000,
            regionBytes=0x200004000)
        cfgs.append(cfg)
        await tb.accepted(0x10 + bank, cfg)
    await tb.accepted(2)
    assert await tb.command(1, 3) == (3, 0, 0)
    assert await tb.command(2) == (3, 0, 0)
    for bank, cfg in enumerate(cfgs):
        assert await tb.command(0x10 + bank, cfg) == (3, 0, 0)
        assert await tb.command(0x40 + bank) == (0, int(cfg.initialPsn) - 1, 1)
        flag = RxOrderedFlagIngress(qpn=int(cfg.qpn), barrierPsn=int(cfg.initialPsn),
            flagAddr=int(cfg.virtualBase) + 0x100000100, rkey=RKEY,
            value=0xD5A500FF + bank)
        await tb.accepted(0x21, flag)
        assert await tb.command(0x30) == (1, 0, 0), "barrier 未到不得发送"
        await tb.accepted(0x20, retired(bank, bank, int(cfg.qpn), int(cfg.initialPsn),
            int(cfg.initialPsn), complete=1, message_bytes=0x1000011 + bank))
        cqe = await tb.get(0x32, RxCompletion)
        assert (int(cqe.qpn), int(cqe.bytes)) == (int(cfg.qpn), 0x1000011 + bank)
        assert await tb.command(0x31) == (1, 0, 0), "GET request 前不得增加 credit"
        request = await tb.get(0x30, RxFlagDmaRequest)
        assert (int(request.qpn), int(request.orderedSeq), int(request.epoch)) == (int(cfg.qpn), bank, 0xA55A)
        assert int(request.addr) == int(cfg.physicalBase) + 0x100000100
        assert int(request.value) == int(flag.value)
        credit = await tb.get(0x31, RxOrderedCredit)
        assert (int(credit.qpn), int(credit.orderedGrantLimit)) == (int(cfg.qpn), 5)
        await tb.accepted(0x22, RxFlagDmaResponse(orderedSeq=bank, epoch=0xA55A, success=1))
    status, value, count = await tb.command(0, stall=8)
    assert (status, count, value & 7) == (0, 1, 6)
    assert int(dut.faulted.value) == 0
    # 非 outstanding response 进入核心，应产生可读错误而不是被封装吞掉。
    await tb.accepted(0x22, RxFlagDmaResponse(orderedSeq=99, epoch=0xA55A, success=1))
    error = await tb.get(0x33, RxError)
    assert int(error.code) == 15
    assert int(dut.faulted.value) == 1


@cocotb.test()
async def test_invalid_headers_padding_and_reset(dut):
    tb = SynthTB(dut)
    await tb.reset()
    for header, op in ((0, 0), (0x4DFF0000, 0xFF), (0x4D010000, 1), (0x4D000001, 0)):
        await tb.send_word(header)
        assert await tb.response(op, stall=3) == (2, 0, 0)
    # EPOCH 只有16-bit；非零 padding 不得静默截断。
    assert await tb.command(1, 0x10000) == (2, 0, 0)
    assert await tb.command(2) == (3, 0, 0)
    await tb.accepted(1, 7)
    await tb.accepted(2)
    # 响应尚未消费时复位，必须清除所有配置/故障/部分命令。
    await tb.send_word(0x4D000000)
    for _ in range(8):
        await tb.tick()
    await tb.reset()
    assert await tb.command(0) == (0, 1 << 9, 1)
    for op in range(0x30, 0x34):
        assert await tb.command(op) == (1, 0, 0)
