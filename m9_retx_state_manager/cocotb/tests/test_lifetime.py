"""F05 sustained lifetime regressions, separate from finite-capacity tests."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles
from openrdma_flow_tb.retx.bfm import call_config, recv, send
from tests.test_state import pack, unpack, reset


@cocotb.test()
async def test_cumulative_lifetimes_exceed_capacity(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    for qp in range(4):
        await call_config(dut, "configureQpAt", qp, pack(
            "qp", qpn=0x20 + qp, qpEpoch=1, initialPsn=0xFFFFF0, enable=1))
    handles = set()
    replays = set()
    for serial in range(320):
        qp = serial % 4
        qpn = 0x20 + qp
        psn = (0xFFFFF0 + serial // 4) & 0xFFFFFF
        request = serial + 1
        await send(dut, "wqeRegisterIn", pack(
            "wqe", qpn=qpn, destQpn=0x70 + qp, qpEpoch=1,
            requestId=request, psnBase=psn, psnCount=1, packetCount=1,
            messageLength=128, remoteAddr=0x1000 + serial * 128,
            remoteKey=0xCAFE, opcode=0x0A))
        raw = await recv(dut, "wqeRegisterRespOut")
        assert raw >> 32 == 1
        handle = raw & 0xFFFFFFFF
        assert handle not in handles, "record identity reused without generation"
        handles.add(handle)
        await send(dut, "packetReserveIn", pack(
            "reserve", qpn=qpn, qpEpoch=1, psn=psn, requestId=request,
            packetCount=1, payloadLength=128, messageLength=128,
            opcode=0x0A, first=1, last=1, recordHandle=handle))
        grant = unpack("grant", await recv(dut, "packetGrantOut"))
        assert grant["ok"] == 1
        replay = grant["replayHandle"]
        assert replay not in replays, "payload identity reused without generation"
        replays.add(replay)
        await send(dut, "sentEventIn", pack(
            "sent", qpn=qpn, qpEpoch=1, psn=psn,
            recordHandle=handle, replayHandle=replay))
        await send(dut, "feedbackIn", pack(
            "feedback", qpn=qpn, qpEpoch=1, ackPsn=psn,
            sackBase=(psn + 1) & 0xFFFFFF))
        release = unpack("terminate", await recv(dut, "releaseOut"))
        assert (release["qpn"], release["psn"], release["recordHandle"]) == (
            qpn, psn, handle)
        await ClockCycles(dut.CLK, 20)
    assert len(handles) == len(replays) == 320


async def register(dut, qpn, epoch, request, psn, count=1):
    await send(dut, "wqeRegisterIn", pack(
        "wqe", qpn=qpn, destQpn=qpn + 1, qpEpoch=epoch, requestId=request,
        psnBase=psn, psnCount=count, packetCount=count,
        messageLength=count * 128, remoteAddr=0x100000 + request * 128,
        opcode=0x0A))
    raw = await recv(dut, "wqeRegisterRespOut")
    assert raw >> 32 == 1
    return raw & 0xFFFFFFFF


async def reserve_sent(dut, qpn, epoch, request, psn, handle, index=0, count=1):
    await send(dut, "packetReserveIn", pack(
        "reserve", qpn=qpn, qpEpoch=epoch, psn=psn, requestId=request,
        packetIndex=index, packetCount=count, messageOffset=index * 128,
        payloadLength=128, messageLength=count * 128, opcode=0x0A,
        first=int(index == 0), last=int(index == count - 1), recordHandle=handle))
    grant = unpack("grant", await recv(dut, "packetGrantOut"))
    assert grant["ok"] == 1, grant
    await send(dut, "sentEventIn", pack(
        "sent", qpn=qpn, qpEpoch=epoch, psn=psn, packetIndex=index,
        recordHandle=handle, replayHandle=grant["replayHandle"]))
    return grant["replayHandle"]


@cocotb.test()
async def test_one_record_outlives_hundreds_of_journal_slots(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await call_config(dut, "configureQpAt", 0, pack(
        "qp", qpn=0x20, qpEpoch=1, initialPsn=0xFFFFF0, enable=1))
    handle = await register(dut, 0x20, 1, 1, 0xFFFFF0, 192)
    seen = set()
    for index in range(192):
        psn = (0xFFFFF0 + index) & 0xFFFFFF
        replay = await reserve_sent(dut, 0x20, 1, 1, psn, handle, index, 192)
        assert replay not in seen
        seen.add(replay)
        await send(dut, "feedbackIn", pack(
            "feedback", qpn=0x20, qpEpoch=1, ackPsn=psn,
            sackBase=(psn + 1) & 0xFFFFFF))
        release = unpack("terminate", await recv(dut, "releaseOut"))
        assert release["recordHandle"] == handle and release["psn"] == psn
    assert len(seen) == 192


@cocotb.test()
async def test_admission_lease_blocks_ack_reuse(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await call_config(dut, "configureQpAt", 0, pack(
        "qp", qpn=0x20, qpEpoch=1, initialPsn=100, enable=1))
    handle = await register(dut, 0x20, 1, 1, 100)
    replay = await reserve_sent(dut, 0x20, 1, 1, 100, handle)
    await ClockCycles(dut.CLK, 20)
    await send(dut, "admissionReqIn", pack(
        "admission", qpn=0x20, qpEpoch=1, psn=100, recordHandle=handle,
        expectedRequestId=1))
    grant = unpack("admgrant", await recv(dut, "admissionGrantOut"))
    assert grant["ok"] == 1 and grant["replayHandle"] == replay
    await send(dut, "feedbackIn", pack(
        "feedback", qpn=0x20, qpEpoch=1, ackPsn=100, sackBase=101))
    await recv(dut, "releaseOut")
    # All remaining WQE slots are active. The old record must remain owned
    # even though its packet was ACKed while its admitted fetch is queued.
    for index in range(63):
        await register(dut, 0x20, 1, index + 2, 101)
    await send(dut, "wqeRegisterIn", pack(
        "wqe", qpn=0x20, qpEpoch=1, psnBase=101, psnCount=1,
        packetCount=1, messageLength=128))
    await send(dut, "retryDoneIn", replay + 64)  # wrong generation
    await ClockCycles(dut.CLK, 100)
    assert not int(dut.wqeRegisterRespOut_notEmpty.value)
    await send(dut, "retryDoneIn", replay)
    raw = await recv(dut, "wqeRegisterRespOut")
    assert raw >> 32 == 1 and (raw & 0xFFFFFFFF) != handle
    await send(dut, "packetReserveIn", pack(
        "reserve", qpn=0x20, qpEpoch=1, psn=101, requestId=1,
        packetCount=1, payloadLength=128, messageLength=128,
        recordHandle=handle))
    stale = unpack("grant", await recv(dut, "packetGrantOut"))
    assert stale["ok"] == 0


@cocotb.test()
async def test_retry_done_generation_qualified_handle_releases_correct_slot(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await call_config(dut, "configureQpAt", 0, pack(
        "qp", qpn=0x20, qpEpoch=1, initialPsn=100, enable=1))
    handle = await register(dut, 0x20, 1, 1, 100, 2)
    replay0 = await reserve_sent(dut, 0x20, 1, 1, 100, handle, 0, 2)
    await send(dut, "feedbackIn", pack(
        "feedback", qpn=0x20, qpEpoch=1, ackPsn=100, sackBase=101))
    await recv(dut, "releaseOut")
    await ClockCycles(dut.CLK, 100)

    # Slot 0 is reusable now; its new replay handle includes generation 1.
    replay1 = await reserve_sent(dut, 0x20, 1, 1, 101, handle, 1, 2)
    assert replay1 > 63 and replay1 & 63 == 0, (replay0, replay1)
    await ClockCycles(dut.CLK, 20)

    async def admit():
        await send(dut, "admissionReqIn", pack(
            "admission", qpn=0x20, qpEpoch=1, psn=101, recordHandle=handle,
            expectedRequestId=1, expectedPacketIndex=1))
        return unpack("admgrant", await recv(dut, "admissionGrantOut"))

    assert (await admit())["ok"] == 1
    await send(dut, "retryDoneIn", replay1 + 64)  # wrong generation
    await ClockCycles(dut.CLK, 100)
    denied = await admit()
    assert denied["ok"] == 0 and denied["status"] == 4, denied
    await send(dut, "retryDoneIn", replay1)
    await ClockCycles(dut.CLK, 100)
    granted = await admit()
    assert granted["ok"] == 1, granted
    await send(dut, "retryDoneIn", granted["replayHandle"])


@cocotb.test()
async def test_repeated_qp_reset_preserves_generations(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    seen = set()
    for epoch in range(1, 81):
        await call_config(dut, "configureQpAt", 0, pack(
            "qp", qpn=0x20, qpEpoch=epoch, initialPsn=100, enable=1))
        handle = await register(dut, 0x20, epoch, epoch, 100)
        assert handle not in seen
        seen.add(handle)
        await reserve_sent(dut, 0x20, epoch, epoch, 100, handle)
        dut.resetQp_qpn.value = 0x20
        dut.EN_resetQp.value = 1
        await ClockCycles(dut.CLK, 1)
        dut.EN_resetQp.value = 0
        release = unpack("terminate", await recv(dut, "releaseOut"))
        assert (release["qpn"], release["psn"], release["recordHandle"]) == (0x20, 100, handle)
        dut.resetComplete_qpn.value = 0x20
        for _ in range(300):
            await ClockCycles(dut.CLK, 1)
            if int(dut.resetComplete.value):
                break
        else:
            raise AssertionError("QP reset did not retire its resources")
        await send(dut, "admissionReqIn", pack(
            "admission", qpn=0x20, qpEpoch=epoch, psn=100,
            recordHandle=handle, expectedRequestId=epoch))
        stale = unpack("admgrant", await recv(dut, "admissionGrantOut"))
        assert stale["ok"] == 0 and stale["status"] == 6


async def request_reset(dut, qpn):
    dut.resetQp_qpn.value = qpn
    dut.EN_resetQp.value = 1
    await ClockCycles(dut.CLK, 1)
    dut.EN_resetQp.value = 0
    await ClockCycles(dut.CLK, 1)


async def wait_reset(dut, qpn, budget_cycles=300):
    dut.resetComplete_qpn.value = qpn
    for _ in range(budget_cycles):
        await ClockCycles(dut.CLK, 1)
        if int(dut.resetComplete.value):
            return
    raise AssertionError("QP reset did not drain within the bounded legal scenario")


@cocotb.test()
async def test_reset_waits_for_lease_and_other_qp_continues(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    for qi in range(2):
        await call_config(dut, "configureQpAt", qi, pack(
            "qp", qpn=0x20 + qi, qpEpoch=1, initialPsn=100, enable=1))
    handle = await register(dut, 0x20, 1, 1, 100)
    replay = await reserve_sent(dut, 0x20, 1, 1, 100, handle)
    await ClockCycles(dut.CLK, 20)
    await send(dut, "admissionReqIn", pack(
        "admission", qpn=0x20, qpEpoch=1, psn=100, recordHandle=handle,
        expectedRequestId=1))
    grant = unpack("admgrant", await recv(dut, "admissionGrantOut"))
    assert grant["ok"] == 1
    await request_reset(dut, 0x20)
    cancelled = unpack("terminate", await recv(dut, "releaseOut"))
    assert cancelled["recordHandle"] == handle and cancelled["qpn"] == 0x20
    dut.resetComplete_qpn.value = 0x20
    await ClockCycles(dut.CLK, 100)
    assert not int(dut.resetComplete.value), "reset reused an admitted replay lease"
    other = await register(dut, 0x21, 1, 2, 100)
    await reserve_sent(dut, 0x21, 1, 2, 100, other)
    await send(dut, "feedbackIn", pack(
        "feedback", qpn=0x21, qpEpoch=1, ackPsn=100, sackBase=101))
    released = unpack("terminate", await recv(dut, "releaseOut"))
    assert released["qpn"] == 0x21 and released["recordHandle"] == other
    await send(dut, "retryDoneIn", replay)
    await wait_reset(dut, 0x20)
    await call_config(dut, "configureQpAt", 0, pack(
        "qp", qpn=0x20, qpEpoch=2, initialPsn=100, enable=1))
    current = await register(dut, 0x20, 2, 3, 100)
    assert current != handle
    await reserve_sent(dut, 0x20, 2, 3, 100, current)
    # Old epoch events may arrive after reuse but cannot ACK the new packet.
    await send(dut, "feedbackIn", pack(
        "feedback", qpn=0x20, qpEpoch=1, ackPsn=100, sackBase=101))
    await send(dut, "snapshotReqIn", pack("snapreq", qpn=0x20, qpEpoch=2))
    header = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert (header["ackPsn"], header["holeCount"]) == (99, 1)
    entry = unpack("hole", await recv(dut, "snapshotEntryOut"))
    assert entry["record_handle"] == current and entry["psn"] == 100
    await send(dut, "admissionReqIn", pack(
        "admission", qpn=0x20, qpEpoch=1, psn=100, recordHandle=handle,
        expectedRequestId=1))
    stale = unpack("admgrant", await recv(dut, "admissionGrantOut"))
    assert stale["ok"] == 0 and stale["status"] == 6


@cocotb.test()
async def test_blocked_snapshot_ack_reset_and_reuse(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    base = 0xFFFFF8
    await call_config(dut, "configureQpAt", 0, pack(
        "qp", qpn=0x20, qpEpoch=1, initialPsn=base, enable=1))
    handle = await register(dut, 0x20, 1, 1, base, 16)
    for index in range(16):
        await reserve_sent(dut, 0x20, 1, 1, (base + index) & 0xFFFFFF,
                           handle, index, 16)
    await send(dut, "snapshotReqIn", pack("snapreq", qpn=0x20, qpEpoch=1))
    first_header = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert first_header["holeCount"] == first_header["entryCount"] == 16
    await ClockCycles(dut.CLK, 200)
    # Drain one promised entry so the first scan can finish its empty rows;
    # otherwise waiting for a second header would deadlock this test driver
    # against the documented bounded entry FIFO's legitimate backpressure.
    first_entry = unpack("hole", await recv(dut, "snapshotEntryOut"))
    assert (first_entry["psn"], first_entry["record_handle"],
            first_entry["packet_index"], first_entry["message_offset"],
            first_entry["remote_addr"]) == (base, handle, 0, 0, 0x100080)
    await ClockCycles(dut.CLK, 200)
    await send(dut, "snapshotReqIn", pack("snapreq", qpn=0x20, qpEpoch=1))
    second_header = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert second_header["holeCount"] == second_header["entryCount"] == 16
    await ClockCycles(dut.CLK, 200)
    # Fifteen old entries plus the second scan's first entry fill the FIFO.
    # ACK must progress without destroying either snapshot's promised rows.
    await request_reset(dut, 0x20)
    await send(dut, "feedbackIn", pack(
        "feedback", qpn=0x20, qpEpoch=1, ackPsn=7, sackBase=8))
    releases = [unpack("terminate", await recv(dut, "releaseOut")) for _ in range(16)]
    assert {r["psn"] for r in releases} == {(base + i) & 0xFFFFFF for i in range(16)}
    dut.resetComplete_qpn.value = 0x20
    assert not int(dut.resetComplete.value)
    for first_index in (1, 0):
        for index in range(first_index, 16):
            entry = unpack("hole", await recv(dut, "snapshotEntryOut"))
            assert (entry["psn"], entry["record_handle"], entry["packet_index"],
                    entry["message_offset"], entry["remote_addr"]) == (
                (base + index) & 0xFFFFFF, handle, index, index * 128, 0x100080)
    # Worst legal drain work: remaining scan (3 cycles/row), one journal
    # cursor sweep, 16 bounded owner handshakes (<=8 cycles each), one record
    # sweep and control stages. This is not the CPU retry timeout policy.
    drain_budget = 3 * 64 + 64 + 8 * 16 + 64 + 16
    await wait_reset(dut, 0x20, budget_cycles=drain_budget)
    await ClockCycles(dut.CLK, 20)
    assert not int(dut.releaseOut_notEmpty.value), "ACK plus reset duplicated a release"
    await call_config(dut, "configureQpAt", 0, pack(
        "qp", qpn=0x20, qpEpoch=2, initialPsn=100, enable=1))
    current = await register(dut, 0x20, 2, 2, 100)
    assert current != handle
    await reserve_sent(dut, 0x20, 2, 2, 100, current)
