import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge
from openrdma_flow_tb.cocotb_bsv import PipeIn, PipeOut
from bfm.tx import pipe_get


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def packet_count_boundaries_random_and_stalled_output(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    dut.RST_N.value = 0
    requests = PipeIn(dut, "request", dut.CLK)
    responses = PipeOut(dut, "response", dut.CLK)
    for _ in range(4):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(dut.CLK)
    rng = random.Random(450)
    vectors = []
    for pmtu in range(8):
        divisor = (256 << pmtu) - 12 if pmtu <= 4 else 8180
        lengths = {0, 1, 0x1000000, 0xFFFFFF, 0x1FFFFFF}
        for q in (1, 2, 3, 7, 31, 127, 1023, 4095, 16383, 65535):
            for delta in (-1, 0, 1):
                length = q * divisor - 15 + delta
                if 0 <= length < (1 << 25):
                    lengths.add(length)
        lengths.update(rng.randrange(1 << 25) for _ in range(256))
        for length in sorted(lengths):
            qpn = rng.randrange(4)
            count = 0 if length == 0 else (1 + (length + 15) // divisor) & 0x3FFFF
            # QpCountReq is {TxQpn qpn; Bit#(3) pmtu; TxLength len;
            # Bool mrcProfile}: flag[0], len[25:1], pmtu[28:26], qpn[52:29].
            packed = ((qpn << 29) | (pmtu << 26) | (length << 1))
            vectors.append((packed,
                            (qpn << 21) | (pmtu << 18) | count))

    async def produce():
        for packed, _ in vectors:
            await requests.enq(packed)

    producer = cocotb.start_soon(produce())
    while not await responses.not_empty():
        await RisingEdge(dut.CLK)
    held = await responses.first()
    for _ in range(100):
        await RisingEdge(dut.CLK)
        assert await responses.first() == held
    for i, (_, expected) in enumerate(vectors):
        if i % 7 == 0:
            for _ in range(rng.randrange(1, 8)):
                await RisingEdge(dut.CLK)
        actual = await pipe_get(responses, dut.CLK)
        assert actual == expected, f"vector={i}: expected={expected:x}, actual={actual:x}"
    await producer
    for _ in range(40):
        await RisingEdge(dut.CLK)
        assert not await responses.not_empty()
    dut._log.info("Checked %d exact division vectors with backpressure", len(vectors))
