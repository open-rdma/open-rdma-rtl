"""Behavioral tests of the exact M2 Quartus bundle and FIFO boundary."""
import random
from types import SimpleNamespace

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge
from openrdma_flow_tb.cocotb_bsv import PipeIn, PipeOut
from openrdma_flow_tb.tx.bfm.m2 import (
    assert_packets_equal, collect_packets, drive_message,
    make_message_context, payload_bytes,
)
from openrdma_flow_tb.tx.model.m2 import PacketDescriptor, packetize


async def setup(dut):
    tb = SimpleNamespace(
        clock=dut.CLK,
        context=PipeIn(dut, "contextPipeIn", dut.CLK),
        message_payload=PipeIn(dut, "messagePayloadPipeIn", dut.CLK),
        descriptor=PipeOut(dut, "descriptorPipeOut", dut.CLK),
        packet_payload=PipeOut(dut, "packetPayloadPipeOut", dut.CLK),
    )
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    dut.RST_N.value = 0
    for _ in range(8):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(8):
        await RisingEdge(dut.CLK)
    return tb


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def boundary_profiles_and_backpressure(dut):
    tb = await setup(dut)
    rng = random.Random(450)
    for profile in (0, 1):
        for pmtu in range(5):
            for length in (1, 127, 128, 129, 255, 256, 257, 1023, 4097, 8193):
                ctx = make_message_context(length=length, pmtu=pmtu,
                    wire_profile=profile, request_id=rng.randrange(256),
                    start_psn=0xFFFFFC, remote_addr=0x200000000123)
                data = payload_bytes(length, rng.randrange(1 << 32))
                expected = packetize(ctx, data)
                producer = cocotb.start_soon(drive_message(tb, ctx, data, stride=1))
                # Fill output FIFOs before allowing the consumer to run.
                for _ in range(20):
                    await RisingEdge(tb.clock)
                consumer = cocotb.start_soon(collect_packets(tb, len(expected), stall=3))
                await producer
                actual = await consumer
                assert_packets_equal(expected, actual)


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def queued_messages(dut):
    tb = await setup(dut)
    rng = random.Random(451)
    messages = []
    for index in range(32):
        length = rng.randrange(1, 12000)
        ctx = make_message_context(length=length, pmtu=index % 5,
            wire_profile=index % 2, request_id=index % 4, start_psn=index * 100)
        messages.append((ctx, payload_bytes(length, index)))
    expected = [p for ctx, data in messages for p in packetize(ctx, data)]

    async def send():
        for ctx, data in messages:
            await drive_message(tb, ctx, data)

    producer = cocotb.start_soon(send())
    consumer = cocotb.start_soon(collect_packets(tb, len(expected), stall=2))
    await producer
    actual = await consumer
    assert_packets_equal(expected, actual)


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def full_width_descriptor_counts(dut):
    tb = await setup(dut)
    for profile in (0, 1):
        for pmtu in range(5):
            mtu = 256 << pmtu
            lengths = {1, mtu - 28, mtu - 27, mtu, mtu + 1,
                       (1 << 25) - 1, (1 << 24) - 1, 1 << 24}
            for multiple in (1, 17, 1023, 8191):
                boundary = multiple * (mtu - 12) - 15
                lengths.update(n for n in (boundary - 1, boundary, boundary + 1)
                               if 0 < n < (1 << 25))
            for length in sorted(lengths):
                dut.RST_N.value = 0
                for _ in range(8):
                    await RisingEdge(tb.clock)
                dut.RST_N.value = 1
                for _ in range(8):
                    await RisingEdge(tb.clock)
                ctx = make_message_context(length=length, pmtu=pmtu,
                    wire_profile=profile, request_id=17)
                await tb.context.enq(ctx.pack())
                desc = PacketDescriptor.unpack(await tb.descriptor.first())
                await tb.descriptor.deq()
                expected = ((length + mtu - 1) // mtu if profile else
                            1 + (length + 15) // (mtu - 12))
                assert int(desc.packetCount) == expected, (profile, pmtu, length)
                assert int(desc.payloadLength) == min(length, mtu if profile else mtu - 28)
