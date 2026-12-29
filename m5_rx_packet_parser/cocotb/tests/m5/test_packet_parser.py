from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut
from openrdma_flow_tb.rx.bfm.common import assert_pipe_empty, pipe_get, pipe_put, reset_dut
from openrdma_flow_tb.rx.model.types import (
    RxBufferRelease,
    RxBufferedFrame,
    RxEcnEvent,
    RxError,
    RxNetworkConfig,
    RxParsedPacket,
    RxTxFeedback,
    tag,
)
from openrdma_flow_tb.rx.model.wire import (
    NetworkConfig,
    OP_WRITE_FIRST,
    OP_WRITE_LAST,
    OP_WRITE_MIDDLE,
    OP_WRITE_ONLY,
    buffered_frame,
    build_ack_frame,
    build_frame,
)


CFG = NetworkConfig()


class ParserTB:
    def __init__(self, dut) -> None:
        self.dut = dut
        self.clock = dut.CLK
        self.configure_method = ActionMethod(dut, "configure", self.clock)
        self.inputs = [PipeIn(dut, f"lane{i}FrameIn", self.clock) for i in range(4)]
        self.packets = [PipeOut(dut, f"lane{i}PacketOut", self.clock) for i in range(4)]
        self.releases = [PipeOut(dut, f"lane{i}ReleaseOut", self.clock) for i in range(4)]
        self.feedback = PipeOut(dut, "feedbackOut", self.clock)
        self.ecn = PipeOut(dut, "ecnOut", self.clock)
        self.error = PipeOut(dut, "errorOut", self.clock)

    async def configure(self) -> None:
        value = RxNetworkConfig(
            localMac=CFG.local_mac,
            localIp=CFG.local_ip,
            peerMac=CFG.peer_mac,
            peerIp=CFG.peer_ip,
        )
        await self.configure_method(cfg=value.pack())


@cocotb.test()
async def test_all_write_opcodes_decode_on_independent_lanes(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    cases = [
        (OP_WRITE_FIRST, 0, 100, b"first", 0x2000, 0x12345678, 500, 1, 0, 70),
        (OP_WRITE_MIDDLE, 1, 101, b"middle", 0, 0, 0, 0, 0, 54),
        (OP_WRITE_LAST, 2, 102, b"last", 0, 0, 0, 0, 1, 54),
        (OP_WRITE_ONLY, 3, 200, b"only", 0x2800, 0x12345678, 4, 1, 1, 70),
    ]
    for opcode, lane, psn, payload, addr, rkey, message_bytes, *_ in cases:
        frame = build_frame(
            opcode=opcode,
            qpn=7,
            psn=psn,
            payload=payload,
            remote_addr=addr,
            rkey=rkey,
            message_bytes=message_bytes,
        )
        if opcode == OP_WRITE_LAST:
            frame = frame.ljust(60, b"\x00")
        await pipe_put(
            tb.inputs[lane], tb.clock, buffered_frame(frame, tag(lane, lane, 9))
        )

    for opcode, lane, psn, payload, addr, rkey, message_bytes, first, last, start in cases:
        packet = await pipe_get(tb.packets[lane], tb.clock, RxParsedPacket)
        assert int(packet.lane) == lane
        assert int(packet.qpn) == 7
        assert int(packet.psn) == psn
        assert int(packet.opcode) == opcode
        assert int(packet.payloadStart) == start
        assert int(packet.payloadBytes) == len(payload)
        assert int(packet.remoteAddr) == addr
        assert int(packet.rkey) == rkey
        assert int(packet.messageBytes) == message_bytes
        assert int(packet.first) == first
        assert int(packet.last) == last
    await assert_pipe_empty(tb.error, tb.clock)
    for release in tb.releases:
        await assert_pipe_empty(release, tb.clock)


@cocotb.test()
async def test_ecn_ce_is_forwarded_without_dropping_data_or_ack(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    frame = build_frame(
        opcode=OP_WRITE_ONLY,
        qpn=9,
        psn=0xFFFFFE,
        payload=b"ecn-data",
        remote_addr=0x3000,
        rkey=0xAABBCCDD,
        message_bytes=8,
        ecn=3,
    )
    await pipe_put(tb.inputs[3], tb.clock, buffered_frame(frame, tag(3, 1)))
    packet = await pipe_get(tb.packets[3], tb.clock, RxParsedPacket)
    event = await pipe_get(tb.ecn, tb.clock, RxEcnEvent)
    assert int(packet.ecn) == 3
    assert (int(event.lane), int(event.qpn), int(event.psn), int(event.ecn)) == (
        3,
        9,
        0xFFFFFE,
        3,
    )

    ack = build_ack_frame(qpn=9, psn=5, aeth=0x11223344, ecn=3).ljust(
        60, b"\x00"
    )
    await pipe_put(tb.inputs[1], tb.clock, buffered_frame(ack, tag(1, 4, 2)))
    feedback = await pipe_get(tb.feedback, tb.clock, RxTxFeedback)
    ack_ecn = await pipe_get(tb.ecn, tb.clock, RxEcnEvent)
    release = await pipe_get(tb.releases[1], tb.clock, RxBufferRelease)
    assert (int(feedback.qpn), int(feedback.psn), int(feedback.aeth)) == (
        9,
        5,
        0x11223344,
    )
    assert int(ack_ecn.lane) == 1
    assert int(release.tag.slot) == 4


@cocotb.test()
async def test_invalid_header_releases_slot_and_reports_exact_error(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    good = bytearray(
        build_frame(
            opcode=OP_WRITE_ONLY,
            qpn=7,
            psn=1,
            payload=b"payload",
            remote_addr=0x2000,
            rkey=0x12345678,
            message_bytes=7,
        )
    )
    good[24] ^= 0x01
    descriptor = buffered_frame(bytes(good), tag(2, 6, 3))
    await pipe_put(tb.inputs[2], tb.clock, descriptor)
    error = await pipe_get(tb.error, tb.clock, RxError)
    release = await pipe_get(tb.releases[2], tb.clock, RxBufferRelease)
    assert int(error.code) == 1
    assert int(error.qpn) == 7
    assert int(release.tag.pack()) == int(descriptor.tag.pack())
    await assert_pipe_empty(tb.packets[2], tb.clock)

    # An ECT-marked packet is not CE and must not create a congestion event.
    ect = build_frame(
        opcode=OP_WRITE_ONLY,
        qpn=7,
        psn=2,
        payload=b"x",
        remote_addr=0x2100,
        rkey=0x12345678,
        message_bytes=1,
        ecn=1,
    )
    await pipe_put(tb.inputs[0], tb.clock, buffered_frame(ect, tag(0, 1)))
    await pipe_get(tb.packets[0], tb.clock, RxParsedPacket)
    for _ in range(8):
        await RisingEdge(tb.clock)
    assert not await tb.ecn.not_empty()

    oversized = build_frame(
        opcode=OP_WRITE_FIRST,
        qpn=7,
        psn=3,
        payload=b"x",
        remote_addr=0x2100,
        rkey=0x12345678,
        message_bytes=0x01000001,
    )
    await pipe_put(tb.inputs[0], tb.clock, buffered_frame(oversized, tag(0, 2)))
    oversized_error = await pipe_get(tb.error, tb.clock, RxError)
    await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
    assert int(oversized_error.code) == 1


@cocotb.test()
async def test_pipelined_checksum_matches_independent_model(dut):
    import random
    from openrdma_flow_tb.rx.model.wire import ipv4_checksum

    rng = random.Random(0x5400)
    tb = ParserTB(dut)
    await reset_dut(dut)
    for index in range(128):
        # 高位 IPv4 地址与 ID/TTL 变化覆盖多次进位，不仅翻转 checksum 一位。
        cfg = NetworkConfig(
            local_ip=rng.getrandbits(32) if index % 8 else 0xFFFFFFFF,
            peer_ip=rng.getrandbits(32) if index % 8 else 0xFFFFFFFF,
        )
        await tb.configure_method(cfg=RxNetworkConfig(
            localMac=cfg.local_mac, localIp=cfg.local_ip,
            peerMac=cfg.peer_mac, peerIp=cfg.peer_ip,
        ).pack())
        raw = bytearray(build_frame(
            opcode=OP_WRITE_ONLY, qpn=0x123456, psn=index, payload=b"checksum",
            remote_addr=rng.getrandbits(64), rkey=rng.getrandbits(32),
            message_bytes=8, config=cfg,
        ))
        raw[18:20] = rng.getrandbits(16).to_bytes(2, "big")
        raw[22] = rng.getrandbits(8)
        raw[24:26] = bytes(2)
        raw[24:26] = ipv4_checksum(bytes(raw[14:34])).to_bytes(2, "big")
        bad = index % 3 == 0
        if bad:
            raw[24:26] = ((int.from_bytes(raw[24:26], "big") + 1) & 0xFFFF).to_bytes(2, "big")
        assert (ipv4_checksum(bytes(raw[14:34])) != 0) == bad
        lane = index % 4
        descriptor = buffered_frame(bytes(raw), tag(lane, index % 16, index // 16))
        await pipe_put(tb.inputs[lane], tb.clock, descriptor)
        if bad:
            error = await pipe_get(tb.error, tb.clock, RxError)
            release = await pipe_get(tb.releases[lane], tb.clock, RxBufferRelease)
            assert int(error.psn) == index and int(error.code) == 1
            assert int(release.tag.pack()) == int(descriptor.tag.pack())
        else:
            packet = await pipe_get(tb.packets[lane], tb.clock, RxParsedPacket)
            assert int(packet.psn) == index
            assert int(packet.remoteAddr) == int.from_bytes(raw[58:66], "big")
    await assert_pipe_empty(tb.error, tb.clock)


@cocotb.test()
async def test_length_padding_and_message_boundaries(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    cases = [
        (OP_WRITE_MIDDLE, 4084, 0, True),
        (OP_WRITE_MIDDLE, 4085, 0, False),
        (OP_WRITE_ONLY, 4068, 4068, True),
        (OP_WRITE_ONLY, 4069, 4069, False),
        (OP_WRITE_FIRST, 1, 0, False),
        (OP_WRITE_FIRST, 1, 0x01000000, True),
        (OP_WRITE_FIRST, 1, 0x01000001, False),
        (OP_WRITE_ONLY, 0, 1, False),
    ]
    for index, (opcode, length, message, good) in enumerate(cases):
        lane = index % 4
        frame = build_frame(opcode=opcode, qpn=7, psn=index, payload=b"x" * length,
                            remote_addr=0x1000, rkey=8, message_bytes=message)
        await pipe_put(tb.inputs[lane], tb.clock, buffered_frame(frame, tag(lane, index)))
        if good:
            packet = await pipe_get(tb.packets[lane], tb.clock, RxParsedPacket)
            assert int(packet.payloadBytes) == length
            assert int(packet.messageBytes) == message
        else:
            assert int((await pipe_get(tb.error, tb.clock, RxError)).psn) == index
            await pipe_get(tb.releases[lane], tb.clock, RxBufferRelease)
    for index, pad in enumerate((b"\x00", b"\x01")):
        frame = build_frame(opcode=OP_WRITE_LAST, qpn=7, psn=100 + index, payload=b"x")
        frame += pad * (60 - len(frame))
        await pipe_put(tb.inputs[0], tb.clock, buffered_frame(frame, tag(0, index)))
        if index == 0:
            assert int((await pipe_get(tb.packets[0], tb.clock, RxParsedPacket)).payloadBytes) == 1
        else:
            await pipe_get(tb.error, tb.clock, RxError)
            await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)


@cocotb.test()
async def test_legacy_max_logical_frame_4138_is_unchanged(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    # 70-byte first header + 4068-byte maximum legacy first payload.
    frame = build_frame(
        opcode=OP_WRITE_FIRST,
        qpn=7,
        psn=0x4138,
        payload=b"L" * 4068,
        remote_addr=0x2000,
        rkey=0x12345678,
        message_bytes=4068,
    )
    assert len(frame) == 4138
    await pipe_put(tb.inputs[0], tb.clock, buffered_frame(frame, tag(0, 1, 3)))
    packet = await pipe_get(tb.packets[0], tb.clock, RxParsedPacket)
    assert int(packet.psn) == 0x4138
    assert int(packet.payloadStart) == 70
    assert int(packet.payloadBytes) == 4068
    assert int(packet.messageBytes) == 4068
    await assert_pipe_empty(tb.error, tb.clock)

    # Same legacy layout at 4139 bytes is outside the unchanged logical cap.
    too_long = build_frame(
        opcode=OP_WRITE_FIRST,
        qpn=7,
        psn=0x4139,
        payload=b"L" * 4069,
        remote_addr=0x2000,
        rkey=0x12345678,
        message_bytes=4069,
    )
    assert len(too_long) == 4139
    await pipe_put(tb.inputs[0], tb.clock, buffered_frame(too_long, tag(0, 2, 3)))
    error = await pipe_get(tb.error, tb.clock, RxError)
    release = await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
    assert int(error.code) == 1
    assert int(error.psn) == 0x4139
    assert int(release.tag.pack()) == int(tag(0, 2, 3).pack())
    await assert_pipe_empty(tb.packets[0], tb.clock)


@cocotb.test()
async def test_configuration_is_not_mixed_across_pipeline_stages(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    cfg_b = NetworkConfig(local_mac=0x123456789ABC, peer_mac=0xBC9876543210,
                          local_ip=0xF1020304, peer_ip=0xE5060708)

    def frame(cfg, psn):
        return buffered_frame(build_frame(opcode=OP_WRITE_ONLY, qpn=7, psn=psn,
                              payload=b"x", message_bytes=1, config=cfg), tag(0, psn))

    await pipe_put(tb.inputs[0], tb.clock, frame(CFG, 1))
    for _ in range(2):
        await RisingEdge(tb.clock)
    await tb.configure_method(cfg=RxNetworkConfig(
        localMac=cfg_b.local_mac, localIp=cfg_b.local_ip,
        peerMac=cfg_b.peer_mac, peerIp=cfg_b.peer_ip,
    ).pack())
    await pipe_put(tb.inputs[0], tb.clock, frame(cfg_b, 2))
    await pipe_put(tb.inputs[0], tb.clock, frame(CFG, 3))
    assert int((await pipe_get(tb.packets[0], tb.clock, RxParsedPacket)).psn) == 1
    assert int((await pipe_get(tb.packets[0], tb.clock, RxParsedPacket)).psn) == 2
    assert int((await pipe_get(tb.error, tb.clock, RxError)).psn) == 3
    assert int((await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)).tag.slot) == 3


@cocotb.test()
async def test_four_lanes_sustain_one_frame_per_cycle(dut):
    from cocotb.triggers import FallingEdge

    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    count = 64
    sent = [0] * 4
    received = [[] for _ in range(4)]
    cycles = [[] for _ in range(4)]
    for cycle in range(count + 40):
        await FallingEdge(tb.clock)
        for lane in range(4):
            input_ready = int(getattr(dut, f"lane{lane}FrameIn_notFull").value)
            fire = sent[lane] < count and input_ready
            if fire:
                descriptor = buffered_frame(build_frame(
                    opcode=OP_WRITE_ONLY, qpn=7 + lane, psn=sent[lane],
                    payload=b"stream", message_bytes=6), tag(lane, sent[lane] % 16))
                getattr(dut, f"lane{lane}FrameIn_enq_value").value = descriptor.pack()
                sent[lane] += 1
            getattr(dut, f"EN_lane{lane}FrameIn_enq").value = int(fire)
            ready = int(getattr(dut, f"lane{lane}PacketOut_notEmpty").value)
            getattr(dut, f"EN_lane{lane}PacketOut_deq").value = ready
            if ready:
                packet = RxParsedPacket.unpack(int(getattr(dut, f"lane{lane}PacketOut_first").value))
                received[lane].append(int(packet.psn))
                cycles[lane].append(cycle)
        await RisingEdge(tb.clock)
    for lane in range(4):
        assert received[lane] == list(range(count))
        assert all(b - a == 1 for a, b in zip(cycles[lane], cycles[lane][1:])), cycles[lane]


@cocotb.test()
async def test_mixed_outputs_stall_and_resume_without_loss(dut):
    tb = ParserTB(dut)
    await reset_dut(dut)
    await tb.configure()
    count = 48

    async def produce():
        for index in range(count):
            if index % 3 == 0:
                raw = build_frame(opcode=OP_WRITE_ONLY, qpn=7, psn=index,
                                  payload=b"x", message_bytes=1, ecn=3)
            elif index % 3 == 1:
                raw = build_ack_frame(qpn=7, psn=index, aeth=index, ecn=3)
            else:
                raw = bytearray(build_frame(opcode=OP_WRITE_ONLY, qpn=7, psn=index,
                                            payload=b"x", message_bytes=1))
                raw[24] ^= 1
            await pipe_put(tb.inputs[0], tb.clock, buffered_frame(bytes(raw), tag(0, index % 16)))

    producer = cocotb.start_soon(produce())
    for _ in range(200):
        await RisingEdge(tb.clock)
    assert not await tb.inputs[0].not_full()
    held = await tb.packets[0].first()
    for _ in range(8):
        await RisingEdge(tb.clock)
        assert await tb.packets[0].first() == held

    async def drain(pipe, cls, expected):
        for index in expected:
            value = await pipe_get(pipe, tb.clock, cls)
            if cls is RxBufferRelease:
                assert int(value.tag.slot) == index % 16
            else:
                assert int(value.psn) == index
            # 各流不同消费间隔，制造相互独立的输出停顿。
            for _ in range(index % 5):
                await RisingEdge(tb.clock)

    workers = [
        cocotb.start_soon(drain(tb.packets[0], RxParsedPacket, range(0, count, 3))),
        cocotb.start_soon(drain(tb.feedback, RxTxFeedback, range(1, count, 3))),
        cocotb.start_soon(drain(tb.error, RxError, range(2, count, 3))),
        cocotb.start_soon(drain(tb.ecn, RxEcnEvent, (i for i in range(count) if i % 3 != 2))),
        cocotb.start_soon(drain(tb.releases[0], RxBufferRelease, (i for i in range(count) if i % 3 != 0))),
    ]
    await producer
    for worker in workers:
        await worker
    for pipe in (tb.packets[0], tb.feedback, tb.error, tb.ecn, tb.releases[0]):
        await assert_pipe_empty(pipe, tb.clock)
