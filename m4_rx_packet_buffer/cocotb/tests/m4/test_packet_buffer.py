from __future__ import annotations

import random

import cocotb
from cocotb.triggers import RisingEdge, with_timeout
from cocotb.utils import get_sim_time

from openrdma_flow_tb.cocotb_bsv import PipeIn, PipeOut
from openrdma_flow_tb.rx.bfm.common import assert_pipe_empty, pipe_get, pipe_put, reset_dut
from openrdma_flow_tb.rx.model.types import (
    RxBufferedFrame,
    RxBufferRelease,
    RxError,
    RxPayloadReadRequest,
    RxPayloadReadResponse,
    RxWireBeat,
)
from openrdma_flow_tb.rx.model.wire import (
    OP_WRITE_FIRST,
    build_frame,
    ipv4_checksum,
    wire_beats,
)
from openrdma_flow_tb.tx.model.m2 import (
    MessageContext,
    WIRE_MRC_IPV4_ECMP_NO_ICRC,
    packetize,
)
from openrdma_flow_tb.tx.model.m3 import MacIpConfig, expected_frame


MRC_BUFFER_CFG = MacIpConfig(
    srcMac=0x66778899AABB,
    dstMac=0x112233445566,
    srcIp=0x0A000001,
    dstIp=0x0A000002,
)
MRC_MAX_FRAME_BYTES = 74 + 4096 + 3
MRC_PMTU_CODE = 4


def max_pmtu_mrc_frame() -> bytes:
    """Build the 4173-byte physical boundary from the real TX header oracle."""
    payload = bytes((index * 37 + 11) & 0xFF for index in range(4096))
    context = MessageContext(
        requestId=3,
        qpn=99,
        destQpn=7,
        slotId=2,
        debugSeq=1,
        pmtu=MRC_PMTU_CODE,
        startPsn=0x3456,
        psnCount=0,
        remoteAddr=0x1122334455667788,
        remoteKey=0x89ABCDEF,
        len=len(payload),
        wireProfile=WIRE_MRC_IPV4_ECMP_NO_ICRC,
        evProfileId=0,
        mrcMsn=0x3456,
        mrcMsnValid=1,
    )
    packets = packetize(context, payload)
    assert len(packets) == 1
    packet = packets[0]
    assert int(packet.descriptor.payloadLength) == 4096
    emitted = expected_frame(
        packet.descriptor,
        packet.payload,
        MRC_BUFFER_CFG,
        entropy=0xBEEF,
        outer_dst_ip=0x0A640001,
    )
    raw = emitted.data
    assert len(raw) == 4170  # header 74 + payload 4096 + actual full-PMTU pad 0
    assert int.from_bytes(raw[16:18], "big") == len(raw) - 14
    assert int.from_bytes(raw[38:40], "big") == len(raw) - 34
    assert raw[43] >> 4 == 0
    assert raw[58:66] == (0x1122334455667788).to_bytes(8, "big")
    assert raw[66:70] == (0x89ABCDEF).to_bytes(4, "big")
    assert raw[70:74] == (4096).to_bytes(4, "big")

    # The request reserves the worst-case 74 + 4096 + 3 physical envelope.
    # Full PMTU has zero real pad, so extend with three zero pad bytes and
    # declare pad=3 for a self-consistent literal 4173-byte byte-stream input.
    padded = bytearray(raw + b"\x00" * (MRC_MAX_FRAME_BYTES - len(raw)))
    padded[43] = (padded[43] & 0xCF) | 0x30
    padded[16:18] = (len(padded) - 14).to_bytes(2, "big")
    padded[38:40] = (len(padded) - 34).to_bytes(2, "big")
    padded[24:26] = b"\x00\x00"
    padded[24:26] = ipv4_checksum(bytes(padded[14:34])).to_bytes(2, "big")
    assert len(padded) == 4173
    return bytes(padded)


class PacketBufferTB:
    def __init__(self, dut) -> None:
        self.dut = dut
        self.clock = dut.CLK
        self.inputs = [PipeIn(dut, f"lane{i}In", self.clock) for i in range(4)]
        self.frames = [PipeOut(dut, f"lane{i}Frame", self.clock) for i in range(4)]
        self.read_inputs = [PipeIn(dut, f"lane{i}ReadIn", self.clock) for i in range(4)]
        self.read_outputs = [PipeOut(dut, f"lane{i}ReadOut", self.clock) for i in range(4)]
        self.releases = [PipeIn(dut, f"lane{i}ReleaseIn", self.clock) for i in range(4)]
        self.errors = [PipeOut(dut, f"lane{i}Error", self.clock) for i in range(4)]

    async def send(self, lane: int, frame: bytes) -> None:
        for beat in wire_beats(frame):
            await pipe_put(self.inputs[lane], self.clock, beat)

    async def read_word(self, lane: int, frame: RxBufferedFrame, word: int):
        request = RxPayloadReadRequest(tag=frame.tag, wordIndex=word)
        await pipe_put(self.read_inputs[lane], self.clock, request)
        return await pipe_get(
            self.read_outputs[lane], self.clock, RxPayloadReadResponse
        )


@cocotb.test()
async def test_length_budget_boundaries_and_recovery(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    valid_lengths = (1, 31, 32, 33, 4095, 4096, 4106, 4107, 4128, 4137, 4138, 4170, 4173)
    for lane in range(4):
        for length in (*valid_lengths, 4139, 4174, 4160, 4161, 1):
            payload = bytes((index * 29 + lane * 13) & 255 for index in range(length))
            await tb.send(lane, payload)
            if length <= 4173:
                frame = await pipe_get(tb.frames[lane], tb.clock, RxBufferedFrame)
                assert int(frame.bytes) == length
                assert int(frame.beats) == (length + 31) // 32
                last = (length - 1) // 32
                response = await tb.read_word(lane, frame, last)
                assert int(response.valid) == 1
                assert int(response.low) == expected_word(payload, last)
                await pipe_put(tb.releases[lane], tb.clock, RxBufferRelease(tag=frame.tag))
            else:
                error = await pipe_get(tb.errors[lane], tb.clock, RxError, cycles=100)
                assert int(error.code) == 0
                await assert_pipe_empty(tb.frames[lane], tb.clock)
        await assert_pipe_empty(tb.errors[lane], tb.clock)


@cocotb.test(timeout_time=1_000_000, timeout_unit="ns")
async def test_mrc_pmtu_physical_frame_boundary(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    raw = max_pmtu_mrc_frame()
    assert len(raw) == 4173
    # M4 counts physical wire bytes, independent of BTH pad semantics. The
    # stimulus starts from the actual 4170-byte TX oracle and extends to the
    # worst-case 4173-byte envelope; all 4173 bytes must fit in M4.
    await tb.send(0, raw)
    frame = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame, cycles=1000)
    assert int(frame.bytes) == 4173
    assert int(frame.beats) == (4173 + 31) // 32
    last = (4173 - 1) // 32
    response = await tb.read_word(0, frame, last)
    assert int(response.valid) == 1
    assert int(response.low) == expected_word(raw, last)
    await pipe_put(tb.releases[0], tb.clock, RxBufferRelease(tag=frame.tag))

    # Exact capacity plus one byte must still be rejected with recovery.
    await tb.send(0, raw + b"\x00")
    error = await pipe_get(tb.errors[0], tb.clock, RxError)
    assert int(error.code) == 0
    await assert_pipe_empty(tb.frames[0], tb.clock)
    await tb.send(0, b"recovered")
    recovered = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    assert int(recovered.bytes) == len(b"recovered")


@cocotb.test()
async def test_four_lanes_store_and_read_exact_bytes(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    payloads = [
        bytes((lane * 37 + index) & 0xFF for index in range(length))
        for lane, length in enumerate((1, 33, 95, 4138))
    ]
    send_tasks = [
        cocotb.start_soon(tb.send(lane, payloads[lane])) for lane in range(4)
    ]
    for task in send_tasks:
        await task
    descriptor_tasks = [
        cocotb.start_soon(pipe_get(tb.frames[lane], tb.clock, RxBufferedFrame))
        for lane in range(4)
    ]
    descriptors = [await task for task in descriptor_tasks]
    for lane, descriptor in enumerate(descriptors):
        assert int(descriptor.tag.lane) == lane
        assert int(descriptor.bytes) == len(payloads[lane])
        assert int(descriptor.beats) == (len(payloads[lane]) + 31) // 32
        rebuilt = bytearray()
        for word in range(int(descriptor.beats)):
            response = await tb.read_word(lane, descriptor, word)
            assert int(response.valid) == 1
            assert int(response.tag.pack()) == int(descriptor.tag.pack())
            assert int(response.low) == expected_word(payloads[lane], word)
            expected_high = expected_word(payloads[lane], word + 1)
            assert int(response.high) == expected_high
            rebuilt += int(response.low).to_bytes(32, "little")
        assert bytes(rebuilt[: len(payloads[lane])]) == payloads[lane]
        await pipe_put(
            tb.releases[lane], tb.clock, RxBufferRelease(tag=descriptor.tag)
        )
    for output in tb.errors:
        await assert_pipe_empty(output, tb.clock)


@cocotb.test()
async def test_malformed_be_resynchronizes_and_generation_changes(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    malformed = RxWireBeat(data=0xAA, be=0x5, sof=1, eof=1)
    await pipe_put(tb.inputs[0], tb.clock, malformed)
    error = await pipe_get(tb.errors[0], tb.clock, RxError)
    assert int(error.code) == 0
    await assert_pipe_empty(tb.frames[0], tb.clock)

    first_payload = bytes(range(48))
    await tb.send(0, first_payload)
    first = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    await pipe_put(tb.releases[0], tb.clock, RxBufferRelease(tag=first.tag))
    for _ in range(3):
        await RisingEdge(tb.clock)
    second_payload = bytes((255 - index) & 0xFF for index in range(48))
    await tb.send(0, second_payload)
    second = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    assert int(second.tag.slot) == int(first.tag.slot)
    assert int(second.tag.generation) == (int(first.tag.generation) + 1) & 0xFF
    response = await tb.read_word(0, second, 0)
    assert int(response.low).to_bytes(32, "little") == second_payload[:32]
    await pipe_put(
        tb.read_inputs[0],
        tb.clock,
        RxPayloadReadRequest(tag=first.tag, wordIndex=0),
    )
    stale = await pipe_get(tb.read_outputs[0], tb.clock, RxPayloadReadResponse)
    stale_error = await pipe_get(tb.errors[0], tb.clock, RxError)
    assert int(stale.valid) == 0
    assert int(stale_error.code) == 6


@cocotb.test()
async def test_one_full_lane_does_not_block_other_lanes(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)

    async def fill_lane_zero() -> list[RxBufferedFrame]:
        held = []
        for value in range(16):
            await tb.send(0, bytes([value]))
            held.append(await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame))
        return held

    held = await fill_lane_zero()

    await tb.send(0, b"blocked")
    for _ in range(12):
        await RisingEdge(tb.clock)
    assert not await tb.frames[0].not_empty(), "lane produced a seventeenth owned slot"

    await tb.send(3, b"independent")
    independent = await pipe_get(tb.frames[3], tb.clock, RxBufferedFrame)
    assert int(independent.bytes) == len(b"independent")

    await pipe_put(tb.releases[0], tb.clock, RxBufferRelease(tag=held[0].tag))
    seventeenth = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    assert int(seventeenth.tag.generation) == 1


@cocotb.test()
async def test_full_write_frame_after_malformed_beat(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    await pipe_put(
        tb.inputs[3], tb.clock, RxWireBeat(data=0x55, be=0x5, sof=1, eof=1)
    )
    await pipe_get(tb.errors[3], tb.clock, RxError)
    payload = b"x" * 228
    frame = build_frame(
        opcode=OP_WRITE_FIRST,
        qpn=7,
        psn=0xFFFFFE,
        payload=payload,
        remote_addr=0x2000,
        rkey=0x12345678,
        message_bytes=229,
    )
    await tb.send(3, frame)
    descriptor = await pipe_get(tb.frames[3], tb.clock, RxBufferedFrame)
    assert int(descriptor.bytes) == len(frame)
    assert int(descriptor.tag.generation) == 1
    rebuilt = bytearray()
    for word in range(int(descriptor.beats)):
        response = await tb.read_word(3, descriptor, word)
        rebuilt += int(response.low).to_bytes(32, "little")
    assert bytes(rebuilt[: len(frame)]) == frame


@cocotb.test()
async def test_payload_read_progresses_when_full_lane_has_waiting_ingress(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    held = []
    for value in range(16):
        await tb.send(0, bytes([value]))
        held.append(await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame))

    await pipe_put(
        tb.read_inputs[0],
        tb.clock,
        RxPayloadReadRequest(tag=held[0].tag, wordIndex=0),
    )
    await tb.send(0, b"waiting")
    response = await pipe_get(tb.read_outputs[0], tb.clock, RxPayloadReadResponse)
    assert int(response.valid) == 1
    assert int(response.low) & 0xFF == 0

    await pipe_put(tb.releases[0], tb.clock, RxBufferRelease(tag=held[0].tag))
    waiting = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    assert int(waiting.bytes) == len(b"waiting")


@cocotb.test()
async def test_out_of_range_read_returns_invalid_without_memory_access(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    await tb.send(0, b"owned")
    descriptor = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    response = await tb.read_word(0, descriptor, 255)
    error = await pipe_get(tb.errors[0], tb.clock, RxError)
    assert int(response.valid) == 0
    assert int(response.low) == int(response.high) == 0
    assert int(error.code) == 6
    assert int(error.qpn) == 0
    await tb.read_word(0, descriptor, 0)


def expected_word(payload: bytes, index: int) -> int:
    return int.from_bytes(payload[index * 32 : (index + 1) * 32].ljust(32, b"\x00"), "little")


@cocotb.test()
async def test_pipelined_reads_backpressure_release_and_reuse(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    payload = bytes((i * 71 + 19) & 255 for i in range(4138))
    await tb.send(0, payload)
    frame = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    indices = (0, 1, 2, 63, 64, 127, 128, 129)
    for index in indices:
        await pipe_put(tb.read_inputs[0], tb.clock, RxPayloadReadRequest(tag=frame.tag, wordIndex=index))
    for _ in range(40):
        await RisingEdge(tb.clock)
    assert await tb.read_outputs[0].not_empty()
    held_response = int(await tb.read_outputs[0].first())
    await pipe_put(tb.releases[0], tb.clock, RxBufferRelease(tag=frame.tag))
    for _ in range(12):
        await RisingEdge(tb.clock)
        assert int(await tb.read_outputs[0].first()) == held_response
    for index in indices:
        response = await pipe_get(tb.read_outputs[0], tb.clock, RxPayloadReadResponse)
        assert int(response.valid) == 1
        assert int(response.wordIndex) == index
        assert int(response.low) == expected_word(payload, index)
        assert int(response.high) == expected_word(payload, index + 1)
    for _ in range(12):
        await RisingEdge(tb.clock)
    replacement = bytes((i * 31 + 43) & 255 for i in range(101))
    await tb.send(0, replacement)
    newer = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    assert int(newer.tag.slot) == int(frame.tag.slot)
    assert int(newer.tag.generation) == (int(frame.tag.generation) + 1) & 255
    for index in range(4):
        response = await tb.read_word(0, newer, index)
        assert int(response.low) == expected_word(replacement, index)
        assert int(response.high) == expected_word(replacement, index + 1)
    stale = await tb.read_word(0, frame, 0)
    assert int(stale.valid) == int(stale.low) == int(stale.high) == 0
    assert int((await pipe_get(tb.errors[0], tb.clock, RxError)).code) == 6


@cocotb.test()
async def test_random_read_write_overlap_and_response_stalls(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)

    async def exercise(lane: int):
        rng = random.Random(920 + lane)
        payload = rng.randbytes(4138)
        await tb.send(lane, payload)
        frame = await pipe_get(tb.frames[lane], tb.clock, RxBufferedFrame)
        indices = [0, 1, 128, 129] + [rng.randrange(130) for _ in range(80)]

        async def requests():
            for index in indices:
                await pipe_put(tb.read_inputs[lane], tb.clock, RxPayloadReadRequest(tag=frame.tag, wordIndex=index))

        async def responses():
            for index in indices:
                for _ in range(rng.randrange(12)):
                    await RisingEdge(tb.clock)
                response = await pipe_get(tb.read_outputs[lane], tb.clock, RxPayloadReadResponse)
                assert int(response.valid) == 1
                assert int(response.wordIndex) == index
                assert int(response.tag.pack()) == int(frame.tag.pack())
                assert int(response.low) == expected_word(payload, index)
                assert int(response.high) == expected_word(payload, index + 1)

        async def write_other():
            other_payload = rng.randbytes(4096)
            start = get_sim_time(unit="ns")
            await tb.send(lane, other_payload)
            # 128 beat 应维持每周期一次写入；2 ns 是 BFM 时钟，不是 STA 结论。
            assert get_sim_time(unit="ns") - start <= (128 + 2) * 2

        writer = cocotb.start_soon(write_other())
        producer = cocotb.start_soon(requests())
        await responses()
        await producer
        await writer
        other = await pipe_get(tb.frames[lane], tb.clock, RxBufferedFrame)
        assert int(other.tag.slot) != int(frame.tag.slot)
        await assert_pipe_empty(tb.errors[lane], tb.clock)

    tasks = [cocotb.start_soon(exercise(lane)) for lane in range(4)]
    for task in tasks:
        await with_timeout(task, 100_000, "ns")


@cocotb.test()
async def test_invalid_reads_error_backpressure_and_ordering(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    await tb.send(1, b"valid frame")
    frame = await pipe_get(tb.frames[1], tb.clock, RxBufferedFrame)

    async def requests():
        for _ in range(20):
            await pipe_put(tb.read_inputs[1], tb.clock, RxPayloadReadRequest(tag=frame.tag, wordIndex=255))
        await pipe_put(tb.read_inputs[1], tb.clock, RxPayloadReadRequest(tag=frame.tag, wordIndex=0))

    async def responses():
        for _ in range(20):
            response = await pipe_get(tb.read_outputs[1], tb.clock, RxPayloadReadResponse)
            assert int(response.wordIndex) == 255
            assert int(response.valid) == int(response.low) == int(response.high) == 0
        response = await pipe_get(tb.read_outputs[1], tb.clock, RxPayloadReadResponse)
        assert int(response.valid) == 1
        assert int(response.low) == expected_word(b"valid frame", 0)

    producer = cocotb.start_soon(requests())
    consumer = cocotb.start_soon(responses())
    for _ in range(80):
        await RisingEdge(tb.clock)
    for _ in range(20):
        assert int((await pipe_get(tb.errors[1], tb.clock, RxError)).code) == 6
    await with_timeout(producer, 20_000, "ns")
    await with_timeout(consumer, 20_000, "ns")
    await assert_pipe_empty(tb.errors[1], tb.clock)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_release_other_slot_progresses_with_blocked_read_responses(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    a_data, b_data = bytes(range(64)), bytes((i * 13) & 255 for i in range(512))
    await tb.send(0, a_data)
    a = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    await tb.send(0, b_data)
    b = await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    for slot in range(14):
        await tb.send(0, bytes([slot + 2]) * 32)
        await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame)
    for index in range(12):
        await pipe_put(tb.read_inputs[0], tb.clock, RxPayloadReadRequest(tag=b.tag, wordIndex=index))
    await pipe_put(tb.releases[0], tb.clock, RxBufferRelease(tag=a.tag))
    c_data = bytes((i * 7 + 3) & 255 for i in range(65))
    await tb.send(0, c_data)
    c = await with_timeout(pipe_get(tb.frames[0], tb.clock, RxBufferedFrame), 1, "us")
    assert int(c.tag.slot) == int(a.tag.slot)
    assert int(c.tag.generation) != int(a.tag.generation)
    # B remains pinned, although the older A slot was released and reused.
    for index in range(12):
        response = await pipe_get(tb.read_outputs[0], tb.clock, RxPayloadReadResponse)
        assert int(response.valid) == 1 and int(response.tag.pack()) == int(b.tag.pack())
        assert int(response.wordIndex) == index
        assert int(response.low) == expected_word(b_data, index)
    response = await tb.read_word(0, c, 0)
    assert int(response.valid) == 1 and int(response.low) == expected_word(c_data, 0)
    stale = await tb.read_word(0, a, 0)
    assert int(stale.valid) == 0
    assert int((await pipe_get(tb.errors[0], tb.clock, RxError)).code) == 6


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_release_waits_for_own_slot_reads_before_forced_reuse(dut):
    tb = PacketBufferTB(dut)
    await reset_dut(dut)
    held = []
    old_data = bytes((i * 11 + 5) & 255 for i in range(512))
    for slot in range(16):
        await tb.send(0, old_data if slot == 0 else bytes([slot]) * 32)
        held.append(await pipe_get(tb.frames[0], tb.clock, RxBufferedFrame))
    a = held[0]
    for index in range(12):
        await pipe_put(tb.read_inputs[0], tb.clock, RxPayloadReadRequest(tag=a.tag, wordIndex=index))
    await pipe_put(tb.releases[0], tb.clock, RxBufferRelease(tag=a.tag))
    new_data = bytes((i * 17 + 9) & 255 for i in range(65))
    await tb.send(0, new_data)
    await assert_pipe_empty(tb.frames[0], tb.clock, cycles=24)
    for index in range(12):
        response = await pipe_get(tb.read_outputs[0], tb.clock, RxPayloadReadResponse)
        assert int(response.valid) == 1 and int(response.low) == expected_word(old_data, index)
    c = await with_timeout(pipe_get(tb.frames[0], tb.clock, RxBufferedFrame), 1, "us")
    assert int(c.tag.slot) == int(a.tag.slot)
    assert int(c.tag.generation) != int(a.tag.generation)
    response = await tb.read_word(0, c, 0)
    assert int(response.valid) == 1 and int(response.low) == expected_word(new_data, 0)
    await assert_pipe_empty(tb.errors[0], tb.clock)
