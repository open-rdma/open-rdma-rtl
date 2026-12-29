"""Byte-exact M5 decode of the experimental local MRC data profile.

This profile is WIRE_MRC_IPV4_ECMP_NO_ICRC data-plane only.  The active TX
emits Ethernet+IPv4+UDP+BTH+METH+RETH (74 bytes) for every MRC opcode, with
RETH order ADDR/RKEY/MSGLEN.  It is not a claim of standard MRC continuation
framing or of on-wire ACK/SACK/NACK/ICRC support.
"""
from __future__ import annotations

import cocotb

from openrdma_flow_tb.rx.bfm.common import assert_pipe_empty, pipe_get, pipe_put, reset_dut
from openrdma_flow_tb.rx.model.types import RxBufferRelease, RxError, RxParsedPacket, tag
from openrdma_flow_tb.rx.model.wire import buffered_frame, ipv4_checksum
from openrdma_flow_tb.tx.model.m2 import (
    MessageContext,
    WIRE_MRC_IPV4_ECMP_NO_ICRC,
    packetize,
)
from openrdma_flow_tb.tx.model.m3 import MacIpConfig, expected_frame, mrc_header_bytes
from tests.m5.test_packet_parser import ParserTB


CFG = MacIpConfig(
    srcMac=0x66778899AABB,
    dstMac=0x112233445566,
    srcIp=0x0A000001,
    dstIp=0x0A000002,
)
ADDR = 0x1122334455667788
RKEY = 0x89ABCDEF
MSN = 0x3456


def mrc_frames(payload: bytes, pmtu: int, start_psn: int):
    """Generate stimulus from the TX model, never from DUT output."""
    context = MessageContext(
        requestId=3,
        qpn=99,
        destQpn=7,
        slotId=2,
        debugSeq=1,
        pmtu=pmtu,
        startPsn=start_psn,
        psnCount=0,
        remoteAddr=ADDR,
        remoteKey=RKEY,
        len=len(payload),
        wireProfile=WIRE_MRC_IPV4_ECMP_NO_ICRC,
        evProfileId=0,
        mrcMsn=MSN,
        mrcMsnValid=1,
    )
    frames = []
    for index, packet in enumerate(packetize(context, payload)):
        frame = expected_frame(
            packet.descriptor,
            packet.payload,
            CFG,
            entropy=0xBEEF + index,
            outer_dst_ip=0x0A640001 + index,
        )
        frames.append((packet, frame))
    return frames


async def _drain_one(pipe, clock):
    while True:
        try:
            await pipe_get(pipe, clock, cycles=1_000_000)
        except Exception:
            return


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def test_mrc_oracle_has_literal_distinct_reth_bytes(dut):
    # Distinct ADDR=0x1122334455667788, RKEY=0x89ABCDEF, MSGLEN=7.
    # The real exported 64-path frame independently confirms wire order:
    # 0000000000000200 / 00000000 / 55667788 / 00000001.
    packet, frame = mrc_frames(b"literal", 0, 0)[0]
    raw = mrc_header_bytes(
        packet.descriptor, CFG, entropy=0xBEEF, outer_dst_ip=0x0A640001
    )
    assert len(raw) == 74
    assert raw[42:54] == bytes((0xCA, 0x10, 0xFF, 0xFF, 0x00,
                                0x00, 0x00, 0x07, 0x80, 0x00, 0x00, 0x00))
    assert raw[54:58] == b"\x00\x00" + MSN.to_bytes(2, "big")
    assert raw[58:66] == ADDR.to_bytes(8, "big")
    assert raw[66:70] == RKEY.to_bytes(4, "big")
    assert raw[70:74] == (7).to_bytes(4, "big")
    # Separate message length from packet payload length: use a 12-byte
    # message, whose first packet contains 7 bytes.
    larger = MessageContext(
        requestId=4, qpn=99, destQpn=8, slotId=3, debugSeq=2, pmtu=0,
        startPsn=0x123456, psnCount=2, remoteAddr=ADDR, remoteKey=RKEY,
        len=12, wireProfile=WIRE_MRC_IPV4_ECMP_NO_ICRC, evProfileId=0,
        mrcMsn=MSN, mrcMsnValid=1,
    )
    first = packetize(larger, b"A" * 12)[0]
    distinct_packet = expected_frame(first.descriptor, first.payload, CFG, 0xBEEF, 0x0A640009)
    assert distinct_packet.data[58:66] == ADDR.to_bytes(8, "big")
    assert distinct_packet.data[66:70] == RKEY.to_bytes(4, "big")
    assert distinct_packet.data[70:74] == (12).to_bytes(4, "big")
    assert distinct_packet.data[74:] == b"A" * 12
    for opcode in (0xC6, 0xC7, 0xC8, 0xCA):
        raw = mrc_header_bytes(
            packet.descriptor, CFG, entropy=0xBEEF, outer_dst_ip=0x0A640001
        )
        raw = raw[:42] + bytes((opcode,)) + raw[43:]
        assert len(raw) == 74
        assert raw[42] == opcode
        assert raw[43] & 0xCF == 0x00  # reserved/version bits, pad is separate
        assert raw[44:47] == b"\xff\xff\x00"
        assert raw[47:50] == (7).to_bytes(3, "big")
        assert raw[50] == 0x80  # LAST/ACK flag in this literal ONLY descriptor
        assert raw[51:54] == (0).to_bytes(3, "big")


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def test_mrc_first_middle_last_only_padding_routes_and_psn_wrap(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    feedback_events = []
    ecn_events = []
    async def drain_feedback():
        while True:
            event = await pipe_get(tb.feedback, tb.clock)
            feedback_events.append(event)
    async def drain_ecn():
        while True:
            event = await pipe_get(tb.ecn, tb.clock)
            ecn_events.append(event)
    drains = [cocotb.start_soon(drain_feedback()), cocotb.start_soon(drain_ecn())]
    cases = [
        (bytes((i * 37 + 11) & 0xFF for i in range(2048 + 3)), 2, 0xFFFFFE),
        (b"x", 0, 0xFFFFFF),
        (b"xy", 0, 0),
        (b"xyz", 0, 1),
        (b"wxyz", 0, 2),
    ]
    # There are four lanes; the zero-pad case shares lane zero after the
    # three-packet message has fully drained.
    assignments = [(0, cases[0]), (1, cases[1]), (2, cases[2]), (3, cases[3]), (0, cases[4])]
    for lane, (payload, pmtu, start_psn) in assignments:
        opcodes = set()
        for index, (packet, frame) in enumerate(mrc_frames(payload, pmtu, start_psn)):
            opcodes.add(int(packet.descriptor.opcode))
            descriptor = buffered_frame(frame.data, tag(lane, index, index + 1))
            await pipe_put(tb.inputs[lane], tb.clock, descriptor)
            try:
                parsed = await pipe_get(tb.packets[lane], tb.clock, RxParsedPacket, cycles=100)
            except Exception as exc:
                raise AssertionError(
                    f"lane={lane} frame={index} op={int(packet.descriptor.opcode):#x} "
                    f"len={len(frame.data)} payload={len(packet.payload)} "
                    f"pad={frame.data[43]:#x}: {type(exc).__name__}"
                ) from None
            assert int(parsed.opcode) == int(packet.descriptor.opcode)
            assert int(parsed.qpn) == int(packet.descriptor.destQpn)
            assert int(parsed.psn) == int(packet.descriptor.psn)
            assert int(parsed.ecn) == 0
            assert int(parsed.first) == int(packet.descriptor.isFirst)
            assert int(parsed.last) == int(packet.descriptor.isLast)
            assert int(parsed.payloadStart) == 74
            assert int(parsed.payloadBytes) == len(packet.payload)
            assert int(parsed.messageBytes) == (
                len(payload) if int(packet.descriptor.isFirst) else 0
            )
            assert int(parsed.remoteAddr) == (
                int(packet.descriptor.remoteAddr)
                if int(packet.descriptor.isFirst) else 0
            )
            assert int(parsed.rkey) == (
                int(packet.descriptor.remoteKey)
                if int(packet.descriptor.isFirst) else 0
            )
        if lane == 0 and len(payload) > 1024:
            assert opcodes == {0xC6, 0xC7, 0xC8}
        else:
            assert opcodes == {0xCA}
    await assert_pipe_empty(tb.error, tb.clock)
    for drain in drains:
        drain.kill()
    assert len(feedback_events) == 0
    assert len(ecn_events) == 0
    for lane in range(4):
        await assert_pipe_empty(tb.releases[lane], tb.clock)


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def test_mrc_pmtu_max_frame_boundary_and_malformed_short(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    drains = [
        cocotb.start_soon(_drain_one(tb.feedback, tb.clock)),
        cocotb.start_soon(_drain_one(tb.ecn, tb.clock)),
    ]
    try:
        payload = bytes((index * 37 + 11) & 0xFF for index in range(4096))
        generated = mrc_frames(payload, 4, 0x3456)
        assert len(generated) == 1
        packet, emitted = generated[0]
        assert int(packet.descriptor.payloadLength) == 4096
        assert len(emitted.data) == 4170  # actual full-PMTU TX has zero pad bytes
        assert emitted.data[58:66] == ADDR.to_bytes(8, "big")
        assert emitted.data[66:70] == RKEY.to_bytes(4, "big")
        assert emitted.data[70:74] == (4096).to_bytes(4, "big")
        assert emitted.data[43] >> 4 == 0

        # Actual full-PMTU TX frame: 74 + 4096 + zero BTH pad = 4170.
        # This exercises the enlarged MRC frame envelope while preserving the
        # oracle's pad-count consistency.
        valid_tag = tag(0, 6, 3)
        await pipe_put(tb.inputs[0], tb.clock, buffered_frame(emitted.data, valid_tag))
        parsed = await pipe_get(tb.packets[0], tb.clock, RxParsedPacket, cycles=100)
        assert int(parsed.opcode) == int(packet.descriptor.opcode)
        assert int(parsed.qpn) == int(packet.descriptor.destQpn)
        assert int(parsed.psn) == int(packet.descriptor.psn)
        assert int(parsed.payloadStart) == 74
        assert int(parsed.payloadBytes) == 4096
        assert int(parsed.messageBytes) == 4096
        assert int(parsed.remoteAddr) == ADDR
        assert int(parsed.rkey) == RKEY
        assert int(parsed.first) == int(parsed.last) == 1

        # M4 reserves 74 + 4096 + 3 = 4173 physical bytes. However, a
        # 4096-byte payload is already aligned and the actual oracle requires
        # pad=0; a synthetic pad=3 declaration at this payload size is invalid
        # and must not be accepted merely because it fits M4's physical budget.
        maximum = bytearray(emitted.data + b"\x00" * 3)
        maximum[43] = (maximum[43] & 0xCF) | 0x30
        maximum[16:18] = (len(maximum) - 14).to_bytes(2, "big")
        maximum[38:40] = (len(maximum) - 34).to_bytes(2, "big")
        maximum[24:26] = b"\x00\x00"
        maximum[24:26] = ipv4_checksum(bytes(maximum[14:34])).to_bytes(2, "big")
        maximum = bytes(maximum)
        assert len(maximum) == 4173
        maximum_tag = tag(0, 7, 3)
        await pipe_put(tb.inputs[0], tb.clock, buffered_frame(maximum, maximum_tag))
        error = await pipe_get(tb.error, tb.clock, RxError, cycles=100)
        assert int(error.code) == 1
        assert int(error.psn) == int(packet.descriptor.psn)
        release = await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
        assert int(release.tag.pack()) == int(maximum_tag.pack())
        await assert_pipe_empty(tb.packets[0], tb.clock)

        # Exactly one byte beyond the physical envelope must fail length/checksum
        # or physical validation even if the payload count is otherwise plausible.
        too_long = bytearray(maximum + b"\x00")
        too_long[16:18] = (len(too_long) - 14).to_bytes(2, "big")
        too_long[38:40] = (len(too_long) - 34).to_bytes(2, "big")
        too_long[24:26] = b"\x00\x00"
        too_long[24:26] = ipv4_checksum(bytes(too_long[14:34])).to_bytes(2, "big")
        too_long_tag = tag(0, 8, 3)
        await pipe_put(tb.inputs[0], tb.clock, buffered_frame(bytes(too_long), too_long_tag))
        error = await pipe_get(tb.error, tb.clock, RxError, cycles=100)
        assert int(error.code) == 1
        assert int(error.psn) == int(packet.descriptor.psn)
        release = await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
        assert int(release.tag.pack()) == int(too_long_tag.pack())
        await assert_pipe_empty(tb.packets[0], tb.clock)

        # Truncating the valid MRC frame to 73 bytes must remain malformed,
        # regardless of the enlarged physical-frame capacity.
        short = bytearray(maximum[:73])
        short[16:18] = (len(short) - 14).to_bytes(2, "big")
        short[38:40] = (len(short) - 34).to_bytes(2, "big")
        short[24:26] = b"\x00\x00"
        short[24:26] = ipv4_checksum(bytes(short[14:34])).to_bytes(2, "big")
        short_tag = tag(0, 9, 3)
        await pipe_put(tb.inputs[0], tb.clock, buffered_frame(bytes(short), short_tag))
        error = await pipe_get(tb.error, tb.clock, RxError, cycles=100)
        assert int(error.code) == 1
        assert int(error.psn) == int(packet.descriptor.psn)
        release = await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
        assert int(release.tag.pack()) == int(short_tag.pack())
        await assert_pipe_empty(tb.packets[0], tb.clock)
        await assert_pipe_empty(tb.error, tb.clock)
    finally:
        for drain in drains:
            drain.kill()


@cocotb.test(timeout_time=500_000, timeout_unit="ns")
async def test_mrc_rejects_bad_pad_source_mac_port_and_checksum(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    packet, frame = mrc_frames(b"abcde", 0, 0xFFFFFF)[0]
    drains = [
        cocotb.start_soon(_drain_one(tb.feedback, tb.clock)),
        cocotb.start_soon(_drain_one(tb.ecn, tb.clock)),
    ]
    bad_frames = []
    bad_kinds = []

    # Declared pad count exceeds the bytes available after the 74-byte header.
    # Keep IPv4/UDP lengths and checksum consistent so only pad validation fails.
    bad_pad = bytearray(frame.data[:-1])
    bad_pad[16:18] = (int.from_bytes(bad_pad[16:18], "big") - 1).to_bytes(2, "big")
    bad_pad[38:40] = (int.from_bytes(bad_pad[38:40], "big") - 1).to_bytes(2, "big")
    bad_pad[24:26] = b"\x00\x00"
    bad_pad[24:26] = ipv4_checksum(bytes(bad_pad[14:34])).to_bytes(2, "big")
    bad_frames.append(bytes(bad_pad))
    bad_kinds.append("pad")

    # Dynamic outer destination is accepted, but source IP/MAC remain owned.
    bad_source = bytearray(frame.data)
    bad_source[26:30] = (0x0A000002).to_bytes(4, "big")
    bad_source[24:26] = b"\x00\x00"
    bad_source[24:26] = ipv4_checksum(bytes(bad_source[14:34])).to_bytes(2, "big")
    bad_frames.append(bytes(bad_source))
    bad_kinds.append("source")

    bad_mac = bytearray(frame.data)
    bad_mac[6:12] = (0x112233445566).to_bytes(6, "big")
    bad_frames.append(bytes(bad_mac))
    bad_kinds.append("mac")

    bad_port = bytearray(frame.data)
    bad_port[36:38] = (4790).to_bytes(2, "big")
    bad_frames.append(bytes(bad_port))
    bad_kinds.append("port")

    bad_checksum = bytearray(frame.data)
    bad_checksum[24] ^= 1
    bad_frames.append(bytes(bad_checksum))
    bad_kinds.append("checksum")

    bad_meth = bytearray(frame.data)
    bad_meth[54] = 1
    bad_frames.append(bytes(bad_meth))
    bad_kinds.append("meth")

    bad_pad_byte = bytearray(frame.data)
    bad_pad_byte[-1] = 0x7E
    bad_frames.append(bytes(bad_pad_byte))
    bad_kinds.append("pad-byte")

    for index, raw in enumerate(bad_frames):
        lane = index % 4
        descriptor = buffered_frame(raw, tag(lane, index + 8, 3))
        await pipe_put(tb.inputs[lane], tb.clock, descriptor)
        try:
            error = await pipe_get(tb.error, tb.clock, RxError, cycles=100)
        except Exception as exc:
            raise AssertionError(f"bad frame {bad_kinds[index]} was accepted or stalled: {type(exc).__name__}") from None
        assert int(error.qpn) == int(packet.descriptor.destQpn)
        assert int(error.psn) == int(packet.descriptor.psn)
        release = await pipe_get(tb.releases[lane], tb.clock, RxBufferRelease)
        assert int(release.tag.pack()) == int(descriptor.tag.pack())
    for drain in drains:
        drain.kill()
