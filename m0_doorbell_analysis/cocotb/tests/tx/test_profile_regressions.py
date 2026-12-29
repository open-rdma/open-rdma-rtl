import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge
from openrdma_flow_tb.cocotb_bsv import PipeIn, PipeOut

from bfm.tx import configure, pipe_get
from model.tx import QpCfgReq, QpEntry


def pack_count_req(*, qpn, pmtu, length, mrc_profile):
    # Actual BSC packing of {TxQpn qpn; Bit#(3) pmtu; TxLength len; Bool flag}:
    # flag[0], len[25:1], pmtu[28:26], qpn[52:29].
    assert 0 <= qpn < 4 and 0 <= pmtu < 8 and 0 <= length < (1 << 25)
    return (qpn << 29) | (pmtu << 26) | (length << 1) | int(mrc_profile)


def pack_count_resp(qpn, pmtu, count):
    # TxPsnCount is 18 bits. Generated response_first is 45 bits:
    # qpn[43:21], pmtu[20:18], count[17:0], verified from mkTestQpPacketCount.v.
    return (qpn << 21) | (pmtu << 18) | count


def expected_count(length, pmtu, mrc_profile):
    if length == 0:
        return 0
    # Match the RTL's 24-bit dividend and 18-bit result width explicitly.
    if mrc_profile:
        # MRC unsupported PMTU 5..7 currently falls back to divisor64 in RTL.
        # Keep it visible rather than silently excluding it from the regression.
        if pmtu > 4:
            return (1 + ((((length - 1) >> 2) & 0xFFFFFF) // 64)) & 0x3FFFF
        return 1 + (((length - 1) >> (8 + pmtu)) & 0x3FFFF)
    divisor = (256 << pmtu) // 4 - 3 if pmtu <= 4 else 2045
    # The pipeline computes floor(((len+15)>>2) mod 2^24 / divisor)+1.
    return (1 + (((length + 15) >> 2) & 0xFFFFFF) // divisor) & 0x3FFFF


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def packet_count_both_profiles_boundaries_random_and_backpressure(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    dut.RST_N.value = 0
    requests = PipeIn(dut, "request", dut.CLK)
    responses = PipeOut(dut, "response", dut.CLK)
    for _ in range(4):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(dut.CLK)
    rng = random.Random(451)
    vectors = []
    # Includes zero, zero-encoded 16 MiB sentinel, 16MiB-1 and max TxLength.
    for mrc_profile in (False, True):
        for pmtu in range(8):
            lengths = {0, 1, 2, 3, 255, 256, 257, 0xFFFFFF, 0x1000000, 0x1FFFFFF}
            for q in (1, 2, 3, 7, 31, 127, 1023, 4095, 16383, 65535):
                for delta in (-1, 0, 1):
                    length = q * (1 << (8 + min(pmtu, 4))) + delta
                    if 0 <= length < (1 << 25):
                        lengths.add(length)
            lengths.update(rng.randrange(1 << 25) for _ in range(128))
            for length in sorted(lengths):
                qpn = rng.randrange(4)
                vectors.append((
                    pack_count_req(qpn=qpn, pmtu=pmtu, length=length,
                                   mrc_profile=mrc_profile),
                    pack_count_resp(qpn, pmtu,
                                    expected_count(length, pmtu, mrc_profile)),
                ))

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
    for index, (_, expected) in enumerate(vectors):
        if index % 7 == 0:
            for _ in range(rng.randrange(1, 8)):
                await RisingEdge(dut.CLK)
        actual = await pipe_get(responses, dut.CLK)
        assert actual == expected, (
            f"vector={index}: expected={expected:#x}, actual={actual:#x}"
        )
    await producer
    for _ in range(40):
        await RisingEdge(dut.CLK)
        assert not await responses.not_empty()
    dut._log.info("Checked %d exact vectors across legacy/MRC profiles", len(vectors))


@cocotb.test(timeout_time=100_000, timeout_unit="ns")
async def qp_legacy_reconfiguration_waits_for_stalled_reservations(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    dut.RST_N.value = 0
    req = PipeIn(dut, "reserve_request", dut.CLK)
    resp = PipeOut(dut, "reserve_response", dut.CLK)
    cfg_req = PipeIn(dut, "cfg_request", dut.CLK)
    cfg_resp = PipeOut(dut, "cfg_response", dut.CLK)
    for _ in range(4):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(dut.CLK)
    await configure(
        cfg_req, cfg_resp,
        QpCfgReq(index=0, entry=QpEntry(valid=1, pmtu=0, initialPsn=0xFFFFF8)).pack(),
        dut.CLK,
    )

    def reserve(length):
        # QpReserveReq: flag[0], len[25:1], qpn[49:26].
        return (length << 1)  # QP0, legacy profile

    for _ in range(4):
        await req.enq(reserve(1024))
    for _ in range(16):
        await RisingEdge(dut.CLK)
    await cfg_req.enq(
        QpCfgReq(index=0, entry=QpEntry(valid=1, pmtu=4, initialPsn=123)).pack()
    )
    for _ in range(100):
        await RisingEdge(dut.CLK)
        assert not await cfg_resp.not_empty(), "config overtook blocked reservations"
    psn = 0xFFFFF8
    for _ in range(4):
        actual = await pipe_get(resp, dut.CLK)
        expected = (psn << 18) | 5
        assert actual == expected, f"expected={expected:#x}, actual={actual:#x}"
        psn = (psn + 5) & 0xFFFFFF
    assert await pipe_get(cfg_resp, dut.CLK) == 1
    await req.enq(reserve(1024))
    expected = (4 << 42) | (123 << 18) | 1
    assert await pipe_get(resp, dut.CLK) == expected
