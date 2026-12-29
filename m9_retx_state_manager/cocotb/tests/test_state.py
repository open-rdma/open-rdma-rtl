"""m9 RetxStateManager unit tests."""
from __future__ import annotations

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from openrdma_flow_tb.retx.bfm import call, call_config as call_cfg, recv, reset as reset_hw, send
from openrdma_flow_tb.retx.layouts import pack_named, unpack_named

W = {
    "qp": [("qpn", 24), ("qpEpoch", 16), ("initialPsn", 24), ("enable", 1)],
    "wqe": [("qpn", 24), ("destQpn", 24), ("qpEpoch", 16), ("requestId", 16),
            ("psnBase", 24), ("psnCount", 18), ("packetCount", 18), ("pmtu", 3),
            ("messageLength", 25), ("remoteAddr", 64), ("remoteKey", 32),
            ("opcode", 8), ("slotId", 18), ("wireProfile", 2), ("evProfile", 2),
            ("mrcMsn", 16), ("msnValid", 1)],
    "reserve": [("qpn", 24), ("qpEpoch", 16), ("psn", 24), ("requestId", 16),
                ("packetIndex", 18), ("packetCount", 18), ("messageOffset", 25),
                ("payloadLength", 13), ("messageLength", 25), ("opcode", 8),
                ("first", 1), ("last", 1), ("recordHandle", 32),
                ("replayHandle", 32)],
    "sent": [("qpn", 24), ("qpEpoch", 16), ("psn", 24), ("packetIndex", 18),
             ("recordHandle", 32), ("replayHandle", 32), ("commitToken", 32)],
    "feedback": [("qpn", 24), ("qpEpoch", 16), ("kind", 2), ("ackPsn", 24),
                 ("sackBase", 24), ("sackBitmap", 128), ("sackValidBits", 16),
                 ("nakValid", 1), ("nakCode", 7), ("nakPsn", 24),
                 ("oooCount", 16), ("triggerPsn", 24)],
    "snapreq": [("qpn", 24), ("qpEpoch", 16), ("onDemand", 1), ("requestId", 32)],
    "snaphdr": [("qpn", 24), ("qpEpoch", 16), ("scoreboardGeneration", 32),
                ("ackPsn", 24), ("sackBase", 24), ("outstandingCount", 16),
                ("holeCount", 16), ("sackValidBits", 16), ("nakValid", 1),
                ("nakCode", 7), ("nakPsn", 24), ("oooCount", 16),
                ("bitmap", 128), ("flags", 8), ("entryCount", 8)],
    "hole": [("psn", 24), ("record_handle", 32), ("request_id", 16),
             ("packet_index", 18), ("packet_count", 18), ("message_offset", 25),
             ("payload_length", 13), ("remote_addr", 64), ("remote_key", 32),
             ("opcode", 8), ("pmtu", 3), ("slot_id", 18), ("wire_profile", 2),
             ("ev_profile", 2), ("mrc_msn", 16), ("msn_valid", 1),
             ("is_first", 1), ("is_last", 1), ("reserved0", 26)],
    "admission": [("retryRequestId", 32), ("hostSessionId", 32), ("nicSessionId", 32),
                  ("qpn", 24), ("qpEpoch", 16), ("psn", 24), ("recordHandle", 32),
                  ("expectedRequestId", 16), ("expectedPacketIndex", 18),
                  ("reportGeneration", 32), ("triggerReason", 4), ("retryAttempt", 8)],
    "grant": [("ok", 1), ("reason", 8), ("replayHandle", 32)],
    "admgrant": [("ok", 1), ("status", 4), ("reason", 8), ("recordHandle", 32),
                 ("replayHandle", 32), ("requestId", 16), ("packetIndex", 18),
                 ("packetCount", 18), ("psn", 24), ("destQpn", 24),
                 ("opcode", 8), ("pmtu", 3),
                 ("remoteAddr", 64), ("remoteKey", 32), ("messageOffset", 25),
                 ("payloadLength", 13), ("messageLength", 25),
                 ("first", 1), ("last", 1),
                 ("wireProfile", 2), ("evProfile", 2), ("mrcMsn", 16)],
    "terminate": [("qpn", 24), ("qpEpoch", 16), ("psn", 24), ("recordHandle", 32)],
}


def pack(kind_name: str, **values) -> int:
    return pack_named(W, kind_name, values)


def unpack(kind: str, packed: int) -> dict:
    return unpack_named(W, kind, packed)












async def reset(dut):
    for task in getattr(dut, "_lifetime_tasks", []):
        task.cancel()
    await reset_hw(dut)

    async def allocations():
        while True:
            while not int(dut.replayAllocateOut_notEmpty.value):
                await RisingEdge(dut.CLK)
            dut.EN_replayAllocateOut_deq.value = 1
            await RisingEdge(dut.CLK)
            dut.EN_replayAllocateOut_deq.value = 0
            await RisingEdge(dut.CLK)

    async def retirements():
        while True:
            handle = await recv(dut, "replayRetireOut", timeout_cycles=100000)
            await send(dut, "replayRetiredIn", handle)

    # Abstract payload owner for M9 unit tests; real store lifetime is tested
    # independently in the E2E replay-store harness.
    dut._lifetime_tasks = [cocotb.start_soon(allocations()),
                           cocotb.start_soon(retirements())]


@cocotb.test()
async def test_lifecycle_and_snapshot(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    dut.debugAckQp_idx.value = 0
    cfg = pack("qp", qpn=0x11, qpEpoch=1, initialPsn=100, enable=1)
    await call_cfg(dut, "configureQpAt", 0, cfg)
    await send(dut, "wqeRegisterIn", pack(
        "wqe", qpn=0x11, destQpn=0x22, qpEpoch=1, requestId=42, psnBase=100, psnCount=4,
        packetCount=4, pmtu=2, messageLength=1024, remoteAddr=0x1122334455667788,
        remoteKey=0xCAFEBABE, opcode=0x0A, slotId=3, msnValid=0))
    resp = unpack("wqe", 0)  # placeholder
    raw = await recv(dut, "wqeRegisterRespOut")
    handle = raw & 0xFFFFFFFF
    dut._log.info(f"wqe raw={raw:#x} handle={handle:#x} ack={int(dut.debugAckQp.value):#x}")
    assert (raw >> 32) & 1 == 1
    await send(dut, "packetReserveIn", pack(
        "reserve", qpn=0x11, qpEpoch=1, psn=100, requestId=42,
        packetIndex=0, packetCount=4, messageOffset=0, payloadLength=256,
        messageLength=1024, opcode=0x0A, first=1, last=0, recordHandle=handle))
    graw = await recv(dut, "packetGrantOut")
    grant = unpack("grant", graw)
    dut._log.info(f"grant raw={graw:#x} {grant} ack={int(dut.debugAckQp.value):#x}")
    assert grant["ok"] == 1 and grant["replayHandle"] != 0, grant
    await send(dut, "sentEventIn", pack(
        "sent", qpn=0x11, qpEpoch=1, psn=100, packetIndex=0,
        recordHandle=handle, replayHandle=grant["replayHandle"]))
    await send(dut, "snapshotReqIn", pack(
        "snapreq", qpn=0x11, qpEpoch=1, onDemand=0, requestId=1))
    hdr = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert hdr["qpn"] == 0x11 and hdr["holeCount"] == 1, hdr
    hole = unpack("hole", await recv(dut, "snapshotEntryOut"))
    assert hole["psn"] == 100 and hole["remote_addr"] == 0x1122334455667788
    assert hole["message_offset"] == 0 and hole["payload_length"] == 256
    assert hole["packet_index"] == 0 and hole["packet_count"] == 4
    assert hole["is_first"] == 1 and hole["is_last"] == 0
    assert hole["opcode"] == 0x0A and hole["pmtu"] == 2
    await send(dut, "feedbackIn", pack(
        "feedback", qpn=0x11, qpEpoch=1, kind=1, ackPsn=100, sackBase=101,
        sackBitmap=0, sackValidBits=0, nakValid=0))
    rel = unpack("terminate", await recv(dut, "releaseOut"))
    assert rel["psn"] == 100 and rel["recordHandle"] == handle
    await send(dut, "snapshotReqIn", pack(
        "snapreq", qpn=0x11, qpEpoch=1, onDemand=1, requestId=2))
    hdr2 = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert hdr2["holeCount"] == 0, hdr2


@cocotb.test()
async def test_admission_rejects_stale(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    cfg = pack("qp", qpn=0x22, qpEpoch=2, initialPsn=200, enable=1)
    await call_cfg(dut, "configureQpAt", 1, cfg)
    await send(dut, "wqeRegisterIn", pack(
        "wqe", qpn=0x22, destQpn=0x33, qpEpoch=2, requestId=7, psnBase=200, psnCount=1,
        packetCount=1, pmtu=1, messageLength=256, opcode=0x09))
    raw = await recv(dut, "wqeRegisterRespOut")
    handle = raw & 0xFFFFFFFF
    await send(dut, "packetReserveIn", pack(
        "reserve", qpn=0x22, qpEpoch=2, psn=200, requestId=7,
        packetIndex=0, packetCount=1, messageOffset=0, payloadLength=256,
        messageLength=256, opcode=0x09, first=1, last=1, recordHandle=handle))
    assert unpack("grant", await recv(dut, "packetGrantOut"))["ok"] == 1
    # PSN is reserved but not SENT yet -> stale.
    await send(dut, "admissionReqIn", pack(
        "admission", retryRequestId=1, hostSessionId=1, nicSessionId=1,
        qpn=0x22, qpEpoch=2, psn=200, recordHandle=handle,
        expectedRequestId=7, expectedPacketIndex=0))
    g = unpack("admgrant", await recv(dut, "admissionGrantOut"))
    assert g["ok"] == 0 and g["status"] == 3, g

@cocotb.test()
async def test_sack_marks_entry(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    cfg = pack("qp", qpn=0x33, qpEpoch=3, initialPsn=300, enable=1)
    await call_cfg(dut, "configureQpAt", 2, cfg)
    await send(dut, "wqeRegisterIn", pack(
        "wqe", qpn=0x33, qpEpoch=3, requestId=9, psnBase=300, psnCount=2,
        packetCount=2, pmtu=1, opcode=0x0A))
    raw = await recv(dut, "wqeRegisterRespOut")
    handle = raw & 0xFFFFFFFF
    for psn, idx in ((300, 0), (301, 1)):
        await send(dut, "packetReserveIn", pack(
            "reserve", qpn=0x33, qpEpoch=3, psn=psn, requestId=9,
            packetIndex=idx, packetCount=2, messageOffset=idx * 256,
            payloadLength=256, messageLength=512, opcode=0x07,
            first=idx == 0, last=idx == 1, recordHandle=handle))
        g = unpack("grant", await recv(dut, "packetGrantOut"))
        await send(dut, "sentEventIn", pack(
            "sent", qpn=0x33, qpEpoch=3, psn=psn, packetIndex=idx,
            recordHandle=handle, replayHandle=g["replayHandle"]))
    # SACK PSN 301 while 300 remains a hole.
    await send(dut, "feedbackIn", pack(
        "feedback", qpn=0x33, qpEpoch=3, kind=2, ackPsn=299, sackBase=300,
        sackBitmap=0b10, sackValidBits=2, nakValid=0))
    await send(dut, "snapshotReqIn", pack(
        "snapreq", qpn=0x33, qpEpoch=3, onDemand=0, requestId=3))
    hdr = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert hdr["holeCount"] == 1, hdr
    assert hdr["bitmap"] & 0b10, hdr
    hole = unpack("hole", await recv(dut, "snapshotEntryOut"))
    assert hole["psn"] == 300, hole


@cocotb.test()
async def test_full_tables_multi_qp_and_psn_wrap(dut):
    """Exercise every record/journal index, including wrap and stale admission."""
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    qpns = [0x10, 0x21, 0x32, 0x43]
    bases = [0xFFFFF8, 100, 500, 1000]
    for qi, qpn in enumerate(qpns):
        await call_cfg(dut, "configureQpAt", qi, pack(
            "qp", qpn=qpn, qpEpoch=qi + 1, initialPsn=bases[qi], enable=1))
    entries = []
    for index in range(64):
        qi = index % 4
        packet = index // 4
        psn = (bases[qi] + packet) & 0xFFFFFF
        addr = 0x1234567800000000 + index * 4096
        await send(dut, "wqeRegisterIn", pack(
            "wqe", qpn=qpns[qi], destQpn=0x100 + qi, qpEpoch=qi + 1,
            requestId=0x1000 + index, psnBase=psn, psnCount=1, packetCount=1,
            pmtu=2, messageLength=128, remoteAddr=addr, remoteKey=0xCAFE0000 + index,
            opcode=0x0A, slotId=index, wireProfile=1, evProfile=2,
            mrcMsn=0x2000 + index, msnValid=1))
        raw = await recv(dut, "wqeRegisterRespOut")
        assert raw >> 32 == 1
        handle = raw & 0xFFFFFFFF
        assert handle & 63 == index
        await send(dut, "packetReserveIn", pack(
            "reserve", qpn=qpns[qi], qpEpoch=qi + 1, psn=psn,
            requestId=0x1000 + index, packetIndex=0, packetCount=1,
            messageOffset=0, payloadLength=128, messageLength=128,
            opcode=0x0A, first=1, last=1, recordHandle=handle))
        grant = unpack("grant", await recv(dut, "packetGrantOut"))
        assert grant["ok"] == 1
        assert grant["replayHandle"] & 63 == index
        await send(dut, "sentEventIn", pack(
            "sent", qpn=qpns[qi], qpEpoch=qi + 1, psn=psn, packetIndex=0,
            recordHandle=handle, replayHandle=grant["replayHandle"]))
        entries.append(dict(qi=qi, psn=psn, handle=handle, addr=addr))
    for qi, qpn in enumerate(qpns):
        await send(dut, "snapshotReqIn", pack("snapreq", qpn=qpn, qpEpoch=qi + 1))
        hdr = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
        assert hdr["qpn"] == qpn and hdr["holeCount"] == 16, hdr
        assert hdr["outstandingCount"] == 16 and hdr["bitmap"] == 0, hdr
        for index in range(qi, 64, 4):
            hole = unpack("hole", await recv(dut, "snapshotEntryOut"))
            expected = entries[index]
            assert hole["psn"] == expected["psn"], (index, hole)
            assert hole["record_handle"] == expected["handle"]
            assert hole["remote_addr"] == expected["addr"]
            assert hole["remote_key"] == 0xCAFE0000 + index
            assert hole["request_id"] == 0x1000 + index
    # A high-index admission exercises all fields of the selected journal.
    for index in (0, 31, 32, 63):
        e = entries[index]
        qi = e["qi"]
        await send(dut, "admissionReqIn", pack(
            "admission", qpn=qpns[qi], qpEpoch=qi + 1, psn=e["psn"],
            recordHandle=e["handle"], expectedRequestId=0x1000 + index,
            expectedPacketIndex=0))
        grant = unpack("admgrant", await recv(dut, "admissionGrantOut"))
        assert grant["ok"] == 1, (index, grant)
        assert grant["remoteAddr"] == e["addr"]
        assert grant["destQpn"] == 0x100 + qi
        assert grant["mrcMsn"] == 0x2000 + index
        await send(dut, "retryDoneIn", grant["replayHandle"])
    released = set()
    for qi, qpn in enumerate(qpns):
        await send(dut, "feedbackIn", pack(
            "feedback", qpn=qpn, qpEpoch=qi + 1, kind=2,
            ackPsn=(bases[qi] - 1) & 0xFFFFFF, sackBase=bases[qi],
            sackBitmap=0xAAAA, sackValidBits=16))
    for _ in range(32):
        release = unpack("terminate", await recv(dut, "releaseOut"))
        key = (release["qpn"], release["psn"], release["recordHandle"])
        assert key not in released
        released.add(key)
    # SACK and hole reduction cover all eight physical groups and PSN wrap.
    for qi in (0, 3):
        await send(dut, "snapshotReqIn", pack("snapreq", qpn=qpns[qi], qpEpoch=qi + 1))
        hdr = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
        assert hdr["holeCount"] == 8 and hdr["bitmap"] == 0xAAAA, hdr
        assert hdr["sackValidBits"] == 16 and hdr["entryCount"] == 8, hdr
        for packet in range(0, 16, 2):
            hole = unpack("hole", await recv(dut, "snapshotEntryOut"))
            expected = entries[packet * 4 + qi]
            assert hole["psn"] == expected["psn"], hole
            assert hole["record_handle"] == expected["handle"]
            assert hole["remote_addr"] == expected["addr"]
    for qi, qpn in enumerate(qpns):
        await send(dut, "feedbackIn", pack(
            "feedback", qpn=qpn, qpEpoch=qi + 1,
            ackPsn=(bases[qi] + 15) & 0xFFFFFF, sackBase=0, sackValidBits=0))
    for _ in range(32):
        release = unpack("terminate", await recv(dut, "releaseOut"))
        key = (release["qpn"], release["psn"], release["recordHandle"])
        assert key not in released
        released.add(key)
    assert released == {(qpns[e["qi"]], e["psn"], e["handle"]) for e in entries}
    e = entries[63]
    await send(dut, "admissionReqIn", pack(
        "admission", qpn=qpns[3], qpEpoch=4, psn=e["psn"],
        recordHandle=e["handle"], expectedRequestId=0x103F))
    grant = unpack("admgrant", await recv(dut, "admissionGrantOut"))
    assert grant["ok"] == 0 and grant["status"] == 3, grant
    # Cumulative ACK permits physical reuse, but never reuse of an old identity.
    await send(dut, "wqeRegisterIn", pack(
        "wqe", qpn=qpns[0], qpEpoch=1, psnBase=8, psnCount=1, packetCount=1))
    raw = await recv(dut, "wqeRegisterRespOut")
    assert raw >> 32 == 1
    assert (raw & 0xFFFFFFFF) not in {entry["handle"] for entry in entries}


@cocotb.test()
async def test_snapshot_remains_coherent_during_ack(dut):
    """An ACK during the scan must not remove entries promised by the header."""
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await call_cfg(dut, "configureQpAt", 3, pack(
        "qp", qpn=0x55, qpEpoch=7, initialPsn=100, enable=1))
    await send(dut, "wqeRegisterIn", pack(
        "wqe", qpn=0x55, destQpn=0x66, qpEpoch=7, requestId=123,
        psnBase=100, psnCount=4, packetCount=4, pmtu=1,
        messageLength=512, remoteAddr=0x12345678, remoteKey=0xAABB,
        opcode=0x0A))
    handle = (await recv(dut, "wqeRegisterRespOut")) & 0xFFFFFFFF
    for packet in range(4):
        await send(dut, "packetReserveIn", pack(
            "reserve", qpn=0x55, qpEpoch=7, psn=100 + packet,
            requestId=123, packetIndex=packet, packetCount=4,
            messageOffset=128 * packet, payloadLength=128, messageLength=512,
            opcode=0x0A, first=int(packet == 0), last=int(packet == 3),
            recordHandle=handle))
        grant = unpack("grant", await recv(dut, "packetGrantOut"))
        assert grant["ok"] == 1
        await send(dut, "sentEventIn", pack(
            "sent", qpn=0x55, qpEpoch=7, psn=100 + packet, packetIndex=packet,
            recordHandle=handle, replayHandle=grant["replayHandle"]))
    await send(dut, "snapshotReqIn", pack("snapreq", qpn=0x55, qpEpoch=7))
    header = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert header["holeCount"] == 4 and header["entryCount"] == 4, header
    await send(dut, "feedbackIn", pack(
        "feedback", qpn=0x55, qpEpoch=7, ackPsn=103, sackBase=104, sackValidBits=0))
    # Reading releases first proves ACK committed while the snapshot is active.
    releases = [unpack("terminate", await recv(dut, "releaseOut")) for _ in range(4)]
    assert {release["psn"] for release in releases} == {100, 101, 102, 103}
    holes = [unpack("hole", await recv(dut, "snapshotEntryOut")) for _ in range(4)]
    assert [hole["psn"] for hole in holes] == [100, 101, 102, 103], holes
    assert all(hole["record_handle"] == handle for hole in holes)
    await send(dut, "snapshotReqIn", pack("snapreq", qpn=0x55, qpEpoch=7))
    final = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert final["ackPsn"] == 103 and final["holeCount"] == 0, final


@cocotb.test()
async def test_reset_invalidates_unreset_metadata(dut):
    """Reset must hide retained table bits, including identical QP/epoch/PSN tags."""
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    cfg = pack("qp", qpn=0x77, qpEpoch=9, initialPsn=120, enable=1)
    for pass_index, addr in enumerate((0x1111222233334444, 0xAAAABBBBCCCCDDDD)):
        await call_cfg(dut, "configureQpAt", 1, cfg)
        if pass_index:
            await send(dut, "snapshotReqIn", pack("snapreq", qpn=0x77, qpEpoch=9))
            empty = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
            assert empty["holeCount"] == 0 and empty["entryCount"] == 0, empty
            assert empty["bitmap"] == 0 and empty["outstandingCount"] == 0, empty
        await send(dut, "wqeRegisterIn", pack(
            "wqe", qpn=0x77, destQpn=0x88, qpEpoch=9, requestId=321,
            psnBase=120, psnCount=1, packetCount=1, pmtu=1,
            messageLength=256, remoteAddr=addr, remoteKey=0xAB00 + pass_index,
            opcode=0x0A))
        handle = (await recv(dut, "wqeRegisterRespOut")) & 0xFFFFFFFF
        assert handle == 0
        await send(dut, "packetReserveIn", pack(
            "reserve", qpn=0x77, qpEpoch=9, psn=120, requestId=321,
            packetCount=1, payloadLength=256, messageLength=256,
            opcode=0x0A, first=1, last=1, recordHandle=handle))
        grant = unpack("grant", await recv(dut, "packetGrantOut"))
        assert grant["ok"] == 1 and grant["replayHandle"] == 64, grant
        await send(dut, "sentEventIn", pack(
            "sent", qpn=0x77, qpEpoch=9, psn=120,
            recordHandle=handle, replayHandle=grant["replayHandle"]))
        await send(dut, "snapshotReqIn", pack("snapreq", qpn=0x77, qpEpoch=9))
        header = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
        assert header["holeCount"] == 1 and header["entryCount"] == 1, header
        hole = unpack("hole", await recv(dut, "snapshotEntryOut"))
        assert hole["remote_addr"] == addr and hole["remote_key"] == 0xAB00 + pass_index, hole
        if not pass_index:
            # Interrupt an active scan; its payload registers deliberately retain bits.
            await reset(dut)


@cocotb.test()
async def test_wqe_response_backpressure_recovers(dut):
    """Fill both WQE FIFOs, then drain without losing or reordering handles."""
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await call_cfg(dut, "configureQpAt", 2, pack(
        "qp", qpn=0x66, qpEpoch=3, initialPsn=100, enable=1))

    async def produce():
        for index in range(9):
            dut.wqeRegisterIn_enq_value.value = pack(
                "wqe", qpn=0x66, destQpn=0x88, qpEpoch=3, requestId=100 + index,
                psnBase=100 + index, psnCount=1, packetCount=1, pmtu=1,
                messageLength=128, remoteAddr=0x100000 + 4096 * index,
                remoteKey=0xAA00 + index, opcode=0x0A)
            for _ in range(300):
                await FallingEdge(dut.CLK)
                if (int(dut.wqeRegisterIn_notFull.value)
                        and int(dut.RDY_wqeRegisterIn_enq.value)):
                    dut.EN_wqeRegisterIn_enq.value = 1
                    await RisingEdge(dut.CLK)
                    await FallingEdge(dut.CLK)
                    dut.EN_wqeRegisterIn_enq.value = 0
                    break
            else:
                raise AssertionError("WQE producer did not recover from backpressure")

    sender = cocotb.start_soon(produce())
    await ClockCycles(dut.CLK, 80)
    assert int(dut.wqeRegisterRespOut_notEmpty.value) == 1
    assert int(dut.wqeRegisterIn_notFull.value) == 0
    assert not sender.done()
    handles = []
    for _ in range(9):
        raw = await recv(dut, "wqeRegisterRespOut")
        assert raw >> 32 == 1
        handles.append(raw & 0xFFFFFFFF)
    await sender
    assert handles == list(range(9)), handles
    await send(dut, "packetReserveIn", pack(
        "reserve", qpn=0x66, qpEpoch=3, psn=108, requestId=108,
        packetCount=1, payloadLength=128, messageLength=128,
        opcode=0x0A, first=1, last=1, recordHandle=handles[-1]))
    grant = unpack("grant", await recv(dut, "packetGrantOut"))
    assert grant["ok"] == 1, grant
    await send(dut, "sentEventIn", pack(
        "sent", qpn=0x66, qpEpoch=3, psn=108,
        recordHandle=handles[-1], replayHandle=grant["replayHandle"]))
    await send(dut, "snapshotReqIn", pack("snapreq", qpn=0x66, qpEpoch=3))
    header = unpack("snaphdr", await recv(dut, "snapshotHdrOut"))
    assert header["holeCount"] == 1, header
    hole = unpack("hole", await recv(dut, "snapshotEntryOut"))
    assert hole["psn"] == 108 and hole["record_handle"] == 8, hole
    assert hole["remote_addr"] == 0x108000 and hole["remote_key"] == 0xAA08, hole


@cocotb.test()
async def test_missing_admission_masks_invalid_index(dut):
    """No matching journal may expose retained or undefined metadata."""
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await call_cfg(dut, "configureQpAt", 0, pack(
        "qp", qpn=0xAB, qpEpoch=5, initialPsn=123, enable=1))
    for qpn, epoch, status, reason in ((0xAB, 5, 3, 1), (0xAB, 6, 6, 9), (0xAC, 5, 6, 9)):
        await send(dut, "admissionReqIn", pack(
            "admission", qpn=qpn, qpEpoch=epoch, psn=123,
            recordHandle=0x12345678, expectedRequestId=7, expectedPacketIndex=3))
        grant = unpack("admgrant", await recv(dut, "admissionGrantOut"))
        assert grant["ok"] == 0 and grant["status"] == status and grant["reason"] == reason, grant
        assert all(value == 0 for key, value in grant.items() if key not in {"status", "reason"}), grant


@cocotb.test()
async def test_snapshot_header_backpressure_holds_state(dut):
    """A full header FIFO and dequeue arbitration must not drop reports."""
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    await reset(dut)
    await call_cfg(dut, "configureQpAt", 0, pack(
        "qp", qpn=0x99, qpEpoch=2, initialPsn=200, enable=1))
    qpns = [0x99 if i == 4 else 0xA000 + i for i in range(9)]

    async def produce():
        for index, qpn in enumerate(qpns):
            dut.snapshotReqIn_enq_value.value = pack(
                "snapreq", qpn=qpn, qpEpoch=2, requestId=index + 1)
            for _ in range(300):
                await FallingEdge(dut.CLK)
                if int(dut.snapshotReqIn_notFull.value) and int(dut.RDY_snapshotReqIn_enq.value):
                    dut.EN_snapshotReqIn_enq.value = 1
                    await RisingEdge(dut.CLK)
                    await FallingEdge(dut.CLK)
                    dut.EN_snapshotReqIn_enq.value = 0
                    break
            else:
                raise AssertionError("Snapshot producer did not recover from backpressure")

    sender = cocotb.start_soon(produce())
    await ClockCycles(dut.CLK, 80)
    assert int(dut.snapshotHdrOut_notEmpty.value) == 1
    for index in range(9):
        raw = await recv(dut, "snapshotHdrOut")
        if index == 4:
            header = unpack("snaphdr", raw)
            assert header["qpn"] == 0x99 and header["qpEpoch"] == 2, header
            assert header["ackPsn"] == 199 and header["holeCount"] == 0, header
        else:
            assert raw == 0, (index, raw)
        # Four-cycle dequeue spacing overlaps both FIFO-facing FSM phases.
        await ClockCycles(dut.CLK, 2)
    await sender
    await ClockCycles(dut.CLK, 60)
    assert int(dut.snapshotHdrOut_notEmpty.value) == 0
    assert int(dut.snapshotEntryOut_notEmpty.value) == 0
