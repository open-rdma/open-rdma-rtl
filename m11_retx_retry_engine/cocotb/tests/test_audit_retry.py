"""Opt-in F06 negative controls: malformed replay must not report SENT.

These are deliberately ordinary failing assertions, not expected-failure passes.
Run with an audit-only runner config; do not interpret baseline suite PASS as
coverage of this untrusted replay/host boundary.
"""
from __future__ import annotations

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge
from openrdma_flow_tb.retx.bfm import recv, reset, send
from openrdma_flow_tb.retx.layouts import pack, unpack
from tests.test_retry import BEAT, FETCH, GRANT, M3BEAT, RESULT, retry_entry


async def begin_fetch(dut, host_session=0x1234, payload_length=32):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    dut.configure_hostSession.value = 0x1234
    dut.configure_nicSession.value = 0x0BAD
    dut.EN_configure.value = 1
    await RisingEdge(dut.CLK)
    dut.EN_configure.value = 0
    await RisingEdge(dut.CLK)
    await send(dut, "retryIn", retry_entry(host_session_id=host_session))
    await recv(dut, "admissionReqOut")
    await send(dut, "admissionGrantIn", pack(GRANT, dict(
        ok=1, status=1, replayHandle=0x99, recordHandle=7, requestId=42,
        packetIndex=1, packetCount=2, psn=101, destQpn=0x11,
        opcode=0x0A, pmtu=1, payloadLength=payload_length, messageLength=payload_length,
        first=0, last=1)))
    accepted = unpack(RESULT, await recv(dut, "resultOut"))
    assert accepted["status"] == 1
    return unpack(FETCH, await recv(dut, "fetchReqOut"))


async def reject_malformed(dut, **overrides):
    fetch = await begin_fetch(dut)
    beat = dict(fetchId=fetch["fetchId"], data=0xBAD,
                keep=(1 << 32) - 1, sop=1, eop=1, valid=1, last=1)
    beat.update(overrides)
    if overrides.get("fetchId") == -1:
        beat["fetchId"] = (fetch["fetchId"] - 1) & 0xFFFF
    await send(dut, "fetchBeatIn", pack(BEAT, beat))
    # Rejection must consume the bad beat, emit terminal FETCH_ERROR, release
    # the replay lease, and create no partial M3 descriptor/beat.
    result = unpack(RESULT, await recv(dut, "resultOut"))
    assert result["status"] == 4, (overrides, result)
    expected_reason = 2 if overrides.get("fetchId") == -1 else (
        1 if overrides.get("valid") == 0 else 3 if overrides.get("sop") == 0 else 4)
    assert result["reason"] == expected_reason, (overrides, result)
    assert result["resultSequence"] == 1, result
    assert await recv(dut, "retryDoneOut") == 0x99
    assert not int(dut.m3DescOut_notEmpty.value), overrides
    assert not int(dut.m3BeatOut_notEmpty.value), overrides
    assert not int(dut.resultOut_notEmpty.value), overrides
    assert int(dut.busy.value) == 0


@cocotb.test()
async def test_f06_stale_fetch_id_is_not_success(dut):
    await reject_malformed(dut, fetchId=-1)


@cocotb.test()
async def test_f06_invalid_beat_is_not_success(dut):
    await reject_malformed(dut, valid=0)


@cocotb.test()
async def test_f06_short_eop_is_not_success(dut):
    await reject_malformed(dut, keep=1)


@cocotb.test()
async def test_f06_missing_sop_is_not_success(dut):
    await reject_malformed(dut, sop=0)


@cocotb.test()
async def test_f06_overlength_eop_is_not_success(dut):
    await reject_malformed(dut, keep=(1 << 128) - 1)


@cocotb.test()
async def test_f06_foreign_host_session_is_rejected_before_admission(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    dut.configure_hostSession.value = 0x1234
    dut.configure_nicSession.value = 0x0BAD
    dut.EN_configure.value = 1
    await RisingEdge(dut.CLK)
    dut.EN_configure.value = 0
    await RisingEdge(dut.CLK)
    await send(dut, "retryIn", retry_entry(host_session_id=0x9999))
    result = unpack(RESULT, await recv(dut, "resultOut"))
    assert result["status"] == 3 and result["reason"] == 1, result
    assert result["hostSessionId"] == 0x9999, result
    assert not int(dut.admissionReqOut_notEmpty.value)
    assert not int(dut.fetchReqOut_notEmpty.value)
    assert not int(dut.retryDoneOut_notEmpty.value)
    assert int(dut.busy.value) == 0


@cocotb.test()
async def test_f06_bad_later_eop_is_not_forwarded(dut):
    fetch = await begin_fetch(dut)
    first = pack(BEAT, dict(fetchId=fetch["fetchId"], data=0x11,
                            keep=(1 << 16) - 1, sop=1, eop=0, valid=1, last=0))
    await send(dut, "fetchBeatIn", first)
    assert unpack(M3BEAT, await recv(dut, "m3BeatOut"))["eop"] == 0
    await recv(dut, "m3DescOut")
    # The first beat was valid, but this later EOP claims only 8 of the 16
    # remaining bytes. It must not become a second M3 beat or a SENT result.
    bad_eop = pack(BEAT, dict(fetchId=fetch["fetchId"], data=0x22,
                              keep=(1 << 8) - 1, sop=0, eop=1, valid=1, last=1))
    await send(dut, "fetchBeatIn", bad_eop)
    result = unpack(RESULT, await recv(dut, "resultOut"))
    assert result["status"] == 4 and result["reason"] == 4, result
    for _ in range(16):
        await RisingEdge(dut.CLK)
        assert not int(dut.m3BeatOut_notEmpty.value)
        assert not int(dut.resultOut_notEmpty.value)
    assert await recv(dut, "retryDoneOut") == 0x99


@cocotb.test()
async def test_f06_multibeat_eop_uses_cumulative_remaining_length(dut):
    fetch = await begin_fetch(dut, payload_length=1500)
    total = 1500
    for index in range(total // 128):
        beat = pack(BEAT, dict(fetchId=fetch["fetchId"], data=index + 1,
                               keep=(1 << 128) - 1, sop=int(index == 0),
                               eop=0, valid=1, last=0))
        await send(dut, "fetchBeatIn", beat)
        forwarded = unpack(M3BEAT, await recv(dut, "m3BeatOut"))
        assert forwarded["data"] == index + 1 and forwarded["eop"] == 0
        if index == 0:
            assert int(dut.m3DescOut_notEmpty.value)
            await recv(dut, "m3DescOut")
    remaining = total - (total // 128) * 128
    assert remaining == 92
    await send(dut, "fetchBeatIn", pack(BEAT, dict(
        fetchId=fetch["fetchId"], data=0x5A, keep=(1 << remaining) - 1,
        sop=0, eop=1, valid=1, last=1)))
    assert unpack(M3BEAT, await recv(dut, "m3BeatOut"))["eop"] == 1
    result = unpack(RESULT, await recv(dut, "resultOut"))
    assert result["status"] == 2 and result["resultSequence"] == 1, result
    assert await recv(dut, "retryDoneOut") == 0x99
