from __future__ import annotations

import os

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer, with_timeout

from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut, ValueMethod
from openrdma_flow_tb.rx.bfm.common import assert_pipe_empty, pipe_get, pipe_put, reset_dut
from openrdma_flow_tb.rx.model.types import (
    RxAdmittedPacket,
    RxBufferRelease,
    RxDmaCompletion,
    RxDmaPayloadBeat,
    RxDmaRetire,
    RxDmaWriteRequest,
    RxError,
    RxPayloadReadRequest,
    RxPayloadReadResponse,
    tag,
)


# 与 shared/bsv/rx/RxTypes.bsv 的 RxErrorCode 保持一致。
RX_DMA_BAD_COMPLETION = 9
RX_DMA_BAD_PAYLOAD = 10


class DmaTB:
    def __init__(self, dut) -> None:
        self.dut = dut
        self.clock = dut.CLK
        self.configure_epoch = ActionMethod(dut, "configureEpoch", self.clock)
        self.admitted = [PipeIn(dut, f"lane{i}AdmittedIn", self.clock) for i in range(4)]
        self.requests = [PipeOut(dut, f"lane{i}RequestOut", self.clock) for i in range(4)]
        self.payloads = [PipeOut(dut, f"lane{i}PayloadOut", self.clock) for i in range(4)]
        self.completions = [PipeIn(dut, f"lane{i}CompletionIn", self.clock) for i in range(4)]
        self.read_requests = [PipeOut(dut, f"lane{i}ReadRequestOut", self.clock) for i in range(4)]
        self.read_responses = [PipeIn(dut, f"lane{i}ReadResponseIn", self.clock) for i in range(4)]
        self.releases = [PipeOut(dut, f"lane{i}ReleaseOut", self.clock) for i in range(4)]
        self.errors = [PipeOut(dut, f"lane{i}ErrorOut", self.clock) for i in range(4)]
        self.retire = PipeOut(dut, "retireOut", self.clock)
        self.head = ValueMethod(dut, "retireHead", self.clock)
        self.fault = ValueMethod(dut, "faulted", self.clock)

    async def initialize(self, epoch: int = 1) -> None:
        await self.configure_epoch(value=epoch)

    async def service_packet(self, lane: int, frame: bytes, expected_payload: bytes):
        request = await pipe_get(self.requests[lane], self.clock, RxDmaWriteRequest)
        rebuilt = bytearray()
        while len(rebuilt) < len(expected_payload):
            read = await pipe_get(
                self.read_requests[lane], self.clock, RxPayloadReadRequest
            )
            word = int(read.wordIndex)
            low = frame[word * 32 : word * 32 + 32].ljust(32, b"\x00")
            high = frame[(word + 1) * 32 : (word + 2) * 32].ljust(32, b"\x00")
            response = RxPayloadReadResponse(
                tag=read.tag,
                wordIndex=word,
                low=int.from_bytes(low, "little"),
                high=int.from_bytes(high, "little"),
                valid=1,
            )
            await pipe_put(self.read_responses[lane], self.clock, response)
            beat = await pipe_get(self.payloads[lane], self.clock, RxDmaPayloadBeat)
            assert int(beat.epoch) == int(request.epoch)
            valid = min(32, len(expected_payload) - len(rebuilt))
            assert int(beat.globalSeq) == int(request.globalSeq)
            assert int(beat.be) == (1 << valid) - 1
            assert int(beat.sop) == int(not rebuilt)
            assert int(beat.eop) == int(len(rebuilt) + valid == len(expected_payload))
            rebuilt += int(beat.data).to_bytes(32, "little")[:valid]
        assert bytes(rebuilt) == expected_payload
        return request


def admitted_packet(
    lane: int,
    seq: int,
    psn: int,
    payload_start: int,
    payload_bytes: int,
    *,
    message_complete: int = 0,
) -> RxAdmittedPacket:
    return RxAdmittedPacket(
        globalSeq=seq,
        payloadTag=tag(lane, seq & 0xF, 3),
        lane=lane,
        qp=lane,
        qpn=10 + lane,
        psn=psn,
        dmaAddr=0x8000 + seq * 0x1000,
        payloadStart=payload_start,
        payloadBytes=payload_bytes,
        messageBytes=payload_bytes,
        first=1,
        last=1,
        ackValid=1,
        ackPsnAfterMerge=psn,
        messageComplete=message_complete,
        messageLastPsn=psn,
    )


def _payload_response(read, frame: bytes, **overrides) -> RxPayloadReadResponse:
    word = int(read.wordIndex)
    fields = dict(
        tag=read.tag,
        wordIndex=word,
        low=int.from_bytes(frame[word * 32 : (word + 1) * 32].ljust(32, b"\0"), "little"),
        high=int.from_bytes(frame[(word + 1) * 32 : (word + 2) * 32].ljust(32, b"\0"), "little"),
        valid=1,
    )
    fields.update(overrides)
    return RxPayloadReadResponse(**fields)


async def _respond_to_read(tb, lane, packet, frame, offset, **overrides):
    read = await pipe_get(tb.read_requests[lane], tb.clock, RxPayloadReadRequest)
    assert int(read.tag.pack()) == int(packet.payloadTag.pack())
    assert int(read.wordIndex) == (int(packet.payloadStart) + offset) // 32
    response = _payload_response(read, frame, **overrides)
    await pipe_put(tb.read_responses[lane], tb.clock, response)
    return response


def _check_payload_beat(beat, packet, epoch, payload, offset) -> None:
    take = min(32, len(payload) - offset)
    assert int(beat.globalSeq) == int(packet.globalSeq)
    assert int(beat.epoch) == epoch
    assert int(beat.be) == (1 << take) - 1
    assert int(beat.sop) == int(offset == 0)
    assert int(beat.eop) == int(offset + take == len(payload))
    assert int(beat.data).to_bytes(32, "little")[:take] == payload[offset : offset + take]


async def _reset_case(tb, epoch: int) -> None:
    # reset_dut 已启动 clock；子 case 只复位状态，不重复启动 clock。
    tb.dut.RST_N.value = 0
    for _ in range(4):
        await RisingEdge(tb.clock)
    tb.dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(tb.clock)
    await tb.initialize(epoch=epoch)


async def _complete_packet(tb, lane, packet, epoch) -> None:
    assert int(await tb.head()) == int(packet.globalSeq)
    assert not await tb.retire.not_empty()
    assert not await tb.releases[lane].not_empty()
    await pipe_put(
        tb.completions[lane], tb.clock,
        RxDmaCompletion(globalSeq=packet.globalSeq, epoch=epoch, lane=lane, success=1),
    )
    retired = await pipe_get(tb.retire, tb.clock, RxDmaRetire)
    assert int(retired.globalSeq) == int(packet.globalSeq)
    assert int(retired.qpn) == int(packet.qpn)
    assert int(retired.psn) == int(packet.psn)
    assert int(retired.success) == 1
    assert int(retired.messageComplete) == int(packet.messageComplete)
    release = await pipe_get(tb.releases[lane], tb.clock, RxBufferRelease)
    assert int(release.tag.pack()) == int(packet.payloadTag.pack())
    assert int(await tb.head()) == int(packet.globalSeq) + 1
    assert int(await tb.fault()) == 0
    for pipe in (tb.retire, tb.releases[lane], tb.errors[lane], tb.payloads[lane], tb.read_requests[lane]):
        await assert_pipe_empty(pipe, tb.clock, cycles=2)


async def _check_fail_stop(tb, lane, packet, code) -> None:
    error = await pipe_get(tb.errors[lane], tb.clock, RxError)
    assert int(error.code) == code
    assert int(error.qpn) == (int(packet.qpn) if packet is not None else 0)
    assert int(error.psn) == (int(packet.psn) if packet is not None else 0)
    if packet is not None:
        release = await pipe_get(tb.releases[lane], tb.clock, RxBufferRelease)
        assert int(release.tag.pack()) == int(packet.payloadTag.pack())
    assert int(await tb.fault()) == 1
    assert int(await tb.head()) == 0
    for pipe in (tb.errors[lane], tb.releases[lane], tb.retire):
        await assert_pipe_empty(pipe, tb.clock, cycles=16)
    assert int(await tb.fault()) == 1
    assert int(await tb.head()) == 0
    for admitted in tb.admitted:
        assert not await admitted.not_full(), "fail-stop 后仍接收新 packet"


@cocotb.test()
async def test_descriptor_handshake_precedes_payload_read_and_write(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    await tb.initialize()
    payload = bytes(range(33))
    packet = admitted_packet(0, 0, 40, 70, len(payload))
    await pipe_put(tb.admitted[0], tb.clock, packet)

    for _ in range(20):
        await RisingEdge(tb.clock)
    assert await tb.requests[0].not_empty(), "DMA descriptor missing"
    request_before = RxDmaWriteRequest.unpack(await tb.requests[0].first())
    for _ in range(12):
        await RisingEdge(tb.clock)
        request_now = RxDmaWriteRequest.unpack(await tb.requests[0].first())
        assert request_now.pack() == request_before.pack(), "descriptor changed under stall"
        assert not await tb.read_requests[0].not_empty(), "buffer read before descriptor acceptance"
        assert not await tb.payloads[0].not_empty(), "payload overtook stalled descriptor"

    await tb.requests[0].deq()
    frame = bytes(70) + payload
    rebuilt = bytearray()
    while len(rebuilt) < len(payload):
        read = await pipe_get(tb.read_requests[0], tb.clock, RxPayloadReadRequest)
        word = int(read.wordIndex)
        await pipe_put(
            tb.read_responses[0],
            tb.clock,
            RxPayloadReadResponse(
                tag=read.tag,
                wordIndex=word,
                low=int.from_bytes(frame[32 * word : 32 * word + 32].ljust(32, b"\0"), "little"),
                high=int.from_bytes(frame[32 * (word + 1) : 32 * (word + 2)].ljust(32, b"\0"), "little"),
                valid=1,
            ),
        )
        beat = await pipe_get(tb.payloads[0], tb.clock, RxDmaPayloadBeat)
        assert int(beat.epoch) == int(request_before.epoch)
        valid_bytes = int(beat.be).bit_count()
        rebuilt.extend(int(beat.data).to_bytes(32, "little")[:valid_bytes])
    assert bytes(rebuilt) == payload
    await pipe_put(
        tb.completions[0], tb.clock,
        RxDmaCompletion(globalSeq=0, epoch=1, lane=0, success=1),
    )
    retired = await pipe_get(tb.retire, tb.clock, RxDmaRetire)
    assert int(retired.globalSeq) == 0
    await assert_pipe_empty(tb.errors[0], tb.clock)


@cocotb.test()
async def test_four_dma_lanes_reverse_completion_ordered_retire(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    await tb.initialize()
    sizes = [1, 33, 228, 244]
    starts = [70, 54, 70, 54]
    frames = []
    payloads = []
    packets = []
    for lane in range(4):
        payload = bytes((lane * 53 + index) & 0xFF for index in range(sizes[lane]))
        frame = bytes((index * 7) & 0xFF for index in range(starts[lane])) + payload
        packet = admitted_packet(lane, lane, 100 + lane, starts[lane], len(payload))
        frames.append(frame)
        payloads.append(payload)
        packets.append(packet)
        await pipe_put(tb.admitted[lane], tb.clock, packet)

    tasks = [
        cocotb.start_soon(tb.service_packet(lane, frames[lane], payloads[lane]))
        for lane in range(4)
    ]
    requests = [await task for task in tasks]
    for lane, request in enumerate(requests):
        assert int(request.globalSeq) == lane
        assert int(request.lane) == lane
        assert int(request.addr) == 0x8000 + lane * 0x1000
        assert int(request.bytes) == sizes[lane]

    completion_cycles = {}
    for lane in (3, 2, 1):
        await pipe_put(
            tb.completions[lane],
            tb.clock,
            RxDmaCompletion(globalSeq=lane, epoch=1, lane=lane, success=1),
        )
        completion_cycles[lane] = int(cocotb.utils.get_sim_time(unit="ns"))
    for _ in range(8):
        await RisingEdge(tb.clock)
    assert int(await tb.head()) == 0
    assert not await tb.retire.not_empty(), "retired across a global sequence gap"

    await pipe_put(
        tb.completions[0],
        tb.clock,
        RxDmaCompletion(globalSeq=0, epoch=1, lane=0, success=1),
    )
    retired = [await pipe_get(tb.retire, tb.clock, RxDmaRetire) for _ in range(4)]
    assert [int(item.globalSeq) for item in retired] == [0, 1, 2, 3]
    assert int(await tb.head()) == 4
    for lane in range(4):
        release = await pipe_get(tb.releases[lane], tb.clock, RxBufferRelease)
        assert int(release.tag.pack()) == int(packets[lane].payloadTag.pack())
        await assert_pipe_empty(tb.errors[lane], tb.clock)
    assert int(await tb.fault()) == 0


@cocotb.test()
async def test_completion_identity_mismatch_is_fail_stop(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    await tb.initialize()
    payload = bytes(range(40))
    start = 70
    frame = bytes(start) + payload
    packet = admitted_packet(0, 0, 7, start, len(payload))
    await pipe_put(tb.admitted[0], tb.clock, packet)
    await tb.service_packet(0, frame, payload)
    await pipe_put(
        tb.completions[0],
        tb.clock,
        RxDmaCompletion(globalSeq=99, epoch=1, lane=0, success=1),
    )
    error = await pipe_get(tb.errors[0], tb.clock, RxError)
    release = await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
    assert int(error.code) == 9
    assert int(release.tag.pack()) == int(packet.payloadTag.pack())
    assert int(await tb.fault()) == 1
    assert int(await tb.head()) == 0
    await assert_pipe_empty(tb.retire, tb.clock)


@cocotb.test()
async def test_max_payload_alignment_and_tail_mask(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    await tb.initialize()
    size = 4084
    start = 54
    payload = bytes((index * 13 + 5) & 0xFF for index in range(size))
    frame = bytes((index * 3) & 0xFF for index in range(start)) + payload
    packet = admitted_packet(2, 0, 55, start, size, message_complete=1)
    await pipe_put(tb.admitted[2], tb.clock, packet)
    request = await tb.service_packet(2, frame, payload)
    assert int(request.bytes) == size
    await pipe_put(
        tb.completions[2],
        tb.clock,
        RxDmaCompletion(globalSeq=0, epoch=1, lane=2, success=1),
    )
    retired = await pipe_get(tb.retire, tb.clock, RxDmaRetire)
    assert int(retired.globalSeq) == 0
    assert int(retired.messageComplete) == 1


@cocotb.test()
async def test_stale_completion_from_previous_reset_epoch_is_rejected(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    await tb.initialize(epoch=1)
    payload = b"old-epoch"
    frame = bytes(70) + payload
    old_packet = admitted_packet(0, 0, 10, 70, len(payload))
    await pipe_put(tb.admitted[0], tb.clock, old_packet)
    old_request = await tb.service_packet(0, frame, payload)
    assert int(old_request.epoch) == 1

    dut.RST_N.value = 0
    for _ in range(4):
        await RisingEdge(tb.clock)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(tb.clock)

    tb = DmaTB(dut)
    await tb.initialize(epoch=2)
    new_payload = b"new-epoch"
    new_frame = bytes(70) + new_payload
    new_packet = admitted_packet(0, 0, 11, 70, len(new_payload))
    await pipe_put(tb.admitted[0], tb.clock, new_packet)
    new_request = await tb.service_packet(0, new_frame, new_payload)
    assert int(new_request.epoch) == 2
    await pipe_put(
        tb.completions[0],
        tb.clock,
        RxDmaCompletion(globalSeq=0, epoch=1, lane=0, success=1),
    )
    error = await pipe_get(tb.errors[0], tb.clock, RxError)
    assert int(error.code) == 9
    assert int(await tb.fault()) == 1
    assert int(await tb.head()) == 0


@cocotb.test(timeout_time=200, timeout_unit="us")
async def test_all_byte_alignments_tail_masks_and_same_lane_packet_sequence(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch = 0xA53C
    await tb.initialize(epoch=epoch)
    seq = 0
    for lane in range(4):
        for alignment in range(32):
            # 每条 lane 覆盖全部 alignment 和 1..32-byte tail，并交替短包/跨 word 长包。
            tail = (alignment * 13 + lane * 7) % 32 + 1
            for size in (tail, 64 + tail):
                start = 64 + alignment
                payload = bytes((index * 17 + seq * 23 + alignment * 7) & 0xFF for index in range(size))
                prefix = bytes((index * 29 + seq) & 0xFF for index in range(start))
                frame = prefix + payload + bytes((index * 31 + 9) & 0xFF for index in range(64))
                packet = admitted_packet(lane, seq, 0x100 + seq, start, size, message_complete=seq & 1)
                await pipe_put(tb.admitted[lane], tb.clock, packet)
                request = await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
                assert int(request.globalSeq) == seq
                assert int(request.epoch) == epoch
                assert int(request.lane) == lane
                assert int(request.qpn) == int(packet.qpn)
                assert int(request.psn) == int(packet.psn)
                assert int(request.addr) == int(packet.dmaAddr)
                assert int(request.bytes) == size
                for offset in range(0, size, 32):
                    await _respond_to_read(tb, lane, packet, frame, offset)
                    beat = await pipe_get(tb.payloads[lane], tb.clock, RxDmaPayloadBeat)
                    _check_payload_beat(beat, packet, epoch, payload, offset)
                await _complete_packet(tb, lane, packet, epoch)
                seq += 1
    assert int(await tb.head()) == 256
    for lane in range(4):
        await assert_pipe_empty(tb.errors[lane], tb.clock)
        await assert_pipe_empty(tb.releases[lane], tb.clock)


@cocotb.test(timeout_time=50, timeout_unit="us")
async def test_payload_queue_full_stall_preserves_pending_response_and_exactly_once_retire(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch = 0x3742
    await tb.initialize(epoch=epoch)
    lane = 2
    start = 95
    payload = bytes((index * 19 + 11) & 0xFF for index in range(32 * 80 + 7))
    frame = bytes((index * 3) & 0xFF for index in range(start)) + payload + bytes(64)
    packet = admitted_packet(lane, 0, 90, start, len(payload), message_complete=1)
    await pipe_put(tb.admitted[lane], tb.clock, packet)
    request = await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
    assert int(request.globalSeq) == 0
    assert int(request.epoch) == epoch
    assert int(request.bytes) == len(payload)
    served_offsets = []

    async def serve_reads():
        for offset in range(0, len(payload), 32):
            await _respond_to_read(tb, lane, packet, frame, offset)
            served_offsets.append(offset)

    server = cocotb.start_soon(serve_reads())
    for _ in range(128):
        await RisingEdge(tb.clock)
        if len(served_offsets) >= 5:
            break
    else:
        assert False, "payloadQ 满前未取得第五个 read response"
    for _ in range(12):
        await RisingEdge(tb.clock)
    assert await tb.payloads[lane].not_empty()
    stalled_head = await tb.payloads[lane].first()
    _check_payload_beat(RxDmaPayloadBeat.unpack(stalled_head), packet, epoch, payload, 0)
    # The public payload FIFO stays depth4, but independent bounded metadata
    # and alignment queues now allow read-ahead. Fill them, then require stop.
    for _ in range(160):
        await RisingEdge(tb.clock)
    paused_offsets = served_offsets.copy()
    assert 5 < len(paused_offsets) <= 32, paused_offsets
    for _ in range(32):
        await RisingEdge(tb.clock)
        assert await tb.payloads[lane].not_empty()
        assert await tb.payloads[lane].first() == stalled_head
        assert served_offsets == paused_offsets
        assert int(await tb.head()) == 0
        assert int(await tb.fault()) == 0
        assert not await tb.retire.not_empty()
        assert not await tb.releases[lane].not_empty()
        assert not await tb.errors[lane].not_empty()

    for offset in range(0, len(payload), 32):
        beat = await pipe_get(tb.payloads[lane], tb.clock, RxDmaPayloadBeat)
        _check_payload_beat(beat, packet, epoch, payload, offset)
        for _ in range((offset // 32) % 3):
            await RisingEdge(tb.clock)
    await with_timeout(server, 10, "us")
    assert served_offsets == list(range(0, len(payload), 32))
    await assert_pipe_empty(tb.payloads[lane], tb.clock)
    await assert_pipe_empty(tb.read_requests[lane], tb.clock)
    await _complete_packet(tb, lane, packet, epoch)
    await assert_pipe_empty(tb.retire, tb.clock, cycles=32)
    await assert_pipe_empty(tb.releases[lane], tb.clock, cycles=32)


@cocotb.test(timeout_time=200, timeout_unit="us")
async def test_invalid_tag_and_word_read_responses_fail_stop_with_single_release(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    lane = 1
    for case_index, case in enumerate(("invalid", "tag_mismatch", "word_mismatch")):
        epoch = 0x4100 + case_index
        await _reset_case(tb, epoch)
        payload = bytes((index * 23 + case_index) & 0xFF for index in range(65))
        start = 85
        frame = bytes(start) + payload
        packet = admitted_packet(lane, 0, 110 + case_index, start, len(payload))
        await pipe_put(tb.admitted[lane], tb.clock, packet)
        await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
        overrides = {}
        if case == "invalid":
            overrides["valid"] = 0
        elif case == "tag_mismatch":
            overrides["tag"] = tag(lane, 0, 4)
        else:
            overrides["wordIndex"] = start // 32 + 1
        await _respond_to_read(tb, lane, packet, frame, 0, **overrides)
        await _check_fail_stop(tb, lane, packet, RX_DMA_BAD_PAYLOAD)
        await assert_pipe_empty(tb.payloads[lane], tb.clock)
        await assert_pipe_empty(tb.read_requests[lane], tb.clock)


@cocotb.test(timeout_time=150, timeout_unit="us")
async def test_early_completion_waiting_response_or_blocked_alignment_is_not_success(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    lane = 0
    for case_index, case in enumerate(("waiting_response", "alignment_pending")):
        epoch = 0x5200 + case_index
        await _reset_case(tb, epoch)
        size = 33 if case == "waiting_response" else 32 * 4 + 17
        payload = bytes((index * 7 + 3) & 0xFF for index in range(size))
        start = 79
        frame = bytes(start) + payload + bytes(64)
        packet = admitted_packet(lane, 0, 130 + case_index, start, size)
        await pipe_put(tb.admitted[lane], tb.clock, packet)
        await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
        if case == "waiting_response":
            read = await pipe_get(tb.read_requests[lane], tb.clock, RxPayloadReadRequest)
            assert int(read.tag.pack()) == int(packet.payloadTag.pack())
            assert int(read.wordIndex) == start // 32
        else:
            for offset in range(0, size, 32):
                await _respond_to_read(tb, lane, packet, frame, offset)
            # 四个 beat 占满 payloadQ，末 beat 只能停在对齐流水，尚未设置 payloadDone。
            for _ in range(12):
                await RisingEdge(tb.clock)
            assert await tb.payloads[lane].not_empty()
            assert not await tb.read_requests[lane].not_empty()
        await pipe_put(
            tb.completions[lane], tb.clock,
            RxDmaCompletion(globalSeq=0, epoch=epoch, lane=lane, success=1),
        )
        await _check_fail_stop(tb, lane, packet, RX_DMA_BAD_COMPLETION)
        if case == "alignment_pending":
            for offset in range(0, 32 * 4, 32):
                beat = await pipe_get(tb.payloads[lane], tb.clock, RxDmaPayloadBeat)
                _check_payload_beat(beat, packet, epoch, payload, offset)
        await assert_pipe_empty(tb.payloads[lane], tb.clock, cycles=16)
        await assert_pipe_empty(tb.retire, tb.clock)
        await assert_pipe_empty(tb.releases[lane], tb.clock)


@cocotb.test(timeout_time=200, timeout_unit="us")
async def test_duplicate_and_unexpected_read_responses_fail_stop(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    lane = 3
    cases = ("idle", "descriptor_not_accepted", "duplicate_alignment_pending",
             "duplicate_validation_pending")
    for case_index, case in enumerate(cases):
        epoch = 0x6300 + case_index
        await _reset_case(tb, epoch)
        packet = None
        start = 87
        payload = bytes((index * 5 + 1) & 0xFF for index in range(32 * 4 + 9))
        frame = bytes(start) + payload + bytes(64)
        if case == "idle":
            read = RxPayloadReadRequest(tag=tag(lane, 0, 3), wordIndex=start // 32)
            response = _payload_response(read, frame)
        else:
            packet = admitted_packet(lane, 0, 150 + case_index, start, len(payload))
            await pipe_put(tb.admitted[lane], tb.clock, packet)
            if case == "descriptor_not_accepted":
                for _ in range(12):
                    await RisingEdge(tb.clock)
                assert await tb.requests[lane].not_empty()
                assert not await tb.read_requests[lane].not_empty()
                read = RxPayloadReadRequest(tag=packet.payloadTag, wordIndex=start // 32)
                response = _payload_response(read, frame)
            else:
                await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
                if case == "duplicate_validation_pending":
                    read = await pipe_get(tb.read_requests[lane], tb.clock, RxPayloadReadRequest)
                    response = _payload_response(read, frame)
                    await pipe_put(tb.read_responses[lane], tb.clock, response)
                else:
                    for offset in range(0, len(payload), 32):
                        response = await _respond_to_read(tb, lane, packet, frame, offset)
                    for _ in range(12):
                        await RisingEdge(tb.clock)
                    assert await tb.payloads[lane].not_empty()
                    assert not await tb.read_requests[lane].not_empty()
        await pipe_put(tb.read_responses[lane], tb.clock, response)
        await _check_fail_stop(tb, lane, packet, RX_DMA_BAD_PAYLOAD)
        await assert_pipe_empty(tb.read_requests[lane], tb.clock)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_streaming_read_pipeline_initiation_interval(dut):
    """Independent endpoints expose true request overlap, not BFM stop-and-wait."""
    tb = DmaTB(dut)
    await reset_dut(dut)
    await tb.initialize(epoch=0x7711)
    lane, count, start = 0, 64, 87
    payload = bytes((i * 17 + 9) & 255 for i in range(32 * count))
    frame = bytes(start) + payload + bytes(64)
    packet = admitted_packet(lane, 0, 111, start, len(payload))
    await pipe_put(tb.admitted[lane], tb.clock, packet)
    await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
    reads, request_times, payload_times = [], [], []

    async def receive_requests():
        for i in range(count):
            read = await pipe_get(tb.read_requests[lane], tb.clock, RxPayloadReadRequest)
            assert int(read.tag.pack()) == int(packet.payloadTag.pack())
            assert int(read.wordIndex) == (start + 32 * i) // 32
            reads.append(read)
            request_times.append(float(cocotb.utils.get_sim_time(unit="ns")))

    async def serve_responses():
        for i in range(count):
            while len(reads) <= i:
                await RisingEdge(tb.clock)
            if i == 0:
                # Emulate memory latency without serializing all later requests.
                for _ in range(12):
                    await RisingEdge(tb.clock)
                overlap = len(reads)
                dut._log.info("M7_READS_BEFORE_FIRST_RESPONSE=%d", overlap)
                if not os.getenv("RX_BUBBLE_REFERENCE"):
                    assert overlap >= 4, "request stream still waits on each response"
            await pipe_put(tb.read_responses[lane], tb.clock, _payload_response(reads[i], frame))

    producer = cocotb.start_soon(receive_requests())
    memory = cocotb.start_soon(serve_responses())
    for i in range(count):
        beat = await pipe_get(tb.payloads[lane], tb.clock, RxDmaPayloadBeat)
        _check_payload_beat(beat, packet, 0x7711, payload, i * 32)
        payload_times.append(float(cocotb.utils.get_sim_time(unit="ns")))
    await with_timeout(producer, 20, "us")
    await with_timeout(memory, 20, "us")
    # The common BFM is allowed its own handoff cost; compare under identical BFMs.
    request_ii = (request_times[-1] - request_times[0]) / (2 * (count - 1))
    output_ii = (payload_times[-1] - payload_times[0]) / (2 * (count - 1))
    dut._log.info("M7_STREAM_METRICS beats=%d request_ii_cycles=%.4f payload_ii_cycles=%.4f",
                  count, request_ii, output_ii)
    if not os.getenv("RX_BUBBLE_REFERENCE"):
        assert request_ii <= 2.5, request_ii
        assert output_ii <= 2.5, output_ii
    await _complete_packet(tb, lane, packet, 0x7711)


async def _wait_cycles(tb, count=16):
    for _ in range(count):
        await RisingEdge(tb.clock)


def _overlap_data(lane, seq, size=65):
    start = 64 + (seq * 7 + 3) % 32
    payload = bytes((i * 17 + seq * 29 + 11) & 255 for i in range(size))
    packet = admitted_packet(lane, seq, 0x800 + seq, start, size,
                             message_complete=seq & 1)
    return packet, bytes((i + seq) & 255 for i in range(start)) + payload, payload


async def _stream_overlap(tb, lane, seq, epoch, size=65):
    packet, frame, payload = _overlap_data(lane, seq, size)
    await pipe_put(tb.admitted[lane], tb.clock, packet)
    request = await with_timeout(tb.service_packet(lane, frame, payload), 10, "us")
    assert int(request.globalSeq) == seq
    assert int(request.epoch) == epoch
    assert int(request.addr) == int(packet.dmaAddr)
    return packet


async def _send_success(tb, lane, packet, epoch):
    await pipe_put(tb.completions[lane], tb.clock,
                   RxDmaCompletion(globalSeq=packet.globalSeq, epoch=epoch,
                                   lane=lane, success=1))


def _check_retire_packet(retired, packet):
    for field in ("globalSeq", "qp", "qpn", "psn", "ackValid", "ackPsnAfterMerge",
                  "messageComplete", "messageLastPsn", "messageBytes"):
        assert int(getattr(retired, field)) == int(getattr(packet, field)), field
    assert int(retired.success) == 1


async def _get_release(tb, lane, packet):
    release = await pipe_get(tb.releases[lane], tb.clock, RxBufferRelease)
    assert release.tag.pack() == packet.payloadTag.pack()


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_sixteen_packets_stream_before_completion_and_seventeenth_is_bounded(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8312, 1
    await tb.initialize(epoch)
    cases = [_overlap_data(lane, i, 33 + 32 * i) for i in range(16)]
    cases.append(_overlap_data(lane, 16, 4084))
    for packet, frame, payload in cases[:16]:
        await pipe_put(tb.admitted[lane], tb.clock, packet)
        request = await with_timeout(tb.service_packet(lane, frame, payload), 10, "us")
        assert int(request.globalSeq) == int(packet.globalSeq)
        assert int(request.epoch) == epoch
    await pipe_put(tb.admitted[lane], tb.clock, cases[16][0])
    for pipe in (tb.requests[lane], tb.read_requests[lane], tb.releases[lane], tb.retire):
        await assert_pipe_empty(pipe, tb.clock, cycles=24)
    assert int(dut.RDY_configureEpoch.value) == 0
    await _send_success(tb, lane, cases[0][0], epoch)
    _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), cases[0][0])
    await _get_release(tb, lane, cases[0][0])
    packet, frame, payload = cases[16]
    await with_timeout(tb.service_packet(lane, frame, payload), 10, "us")
    for packet, _, _ in cases[1:]:
        await _complete_packet(tb, lane, packet, epoch)
    await _wait_cycles(tb)
    assert int(dut.RDY_configureEpoch.value) == 1
    await tb.initialize(epoch + 1)
    dut._log.info("M7_PACKETS_STREAMED_BEFORE_FIRST_COMPLETION=16")


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_old_owner_releases_while_younger_payload_pipeline_is_stalled(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8321, 0
    await tb.initialize(epoch)
    first = await _stream_overlap(tb, lane, 0, epoch)
    packet, frame, payload = _overlap_data(lane, 1, 4084)
    third, third_frame, third_payload = _overlap_data(lane, 2, 41)
    await pipe_put(tb.admitted[lane], tb.clock, packet)
    await pipe_put(tb.admitted[lane], tb.clock, third)
    await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
    served = []

    async def serve():
        for offset in range(0, len(payload), 32):
            await _respond_to_read(tb, lane, packet, frame, offset)
            served.append(offset)

    memory = cocotb.start_soon(serve())
    await _wait_cycles(tb, 160)
    assert 5 < len(served) <= 32
    stable = await tb.payloads[lane].first()
    _check_payload_beat(RxDmaPayloadBeat.unpack(stable), packet, epoch, payload, 0)
    await _send_success(tb, lane, first, epoch)
    _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), first)
    await _get_release(tb, lane, first)
    # Completion/release of the old owner must not clear active/read state.
    await _wait_cycles(tb, 32)
    assert await tb.payloads[lane].first() == stable
    assert not await tb.requests[lane].not_empty()
    assert not await tb.releases[lane].not_empty()
    assert int(await tb.fault()) == 0
    for offset in range(0, len(payload), 32):
        beat = await pipe_get(tb.payloads[lane], tb.clock, RxDmaPayloadBeat)
        _check_payload_beat(beat, packet, epoch, payload, offset)
        await _wait_cycles(tb, (offset // 32) % 4)
    await with_timeout(memory, 10, "us")
    assert served == list(range(0, len(payload), 32))
    await with_timeout(tb.service_packet(lane, third_frame, third_payload), 10, "us")
    await _complete_packet(tb, lane, packet, epoch)
    await _complete_packet(tb, lane, third, epoch)


@cocotb.test(timeout_time=200, timeout_unit="us")
async def test_overlap_stalled_release_and_completed_queues_resume_exactly_once(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    for case_index, case in enumerate(("release", "completed")):
        epoch, lane = 0x8400 + case_index, 2
        await _reset_case(tb, epoch)
        base = 0 if case == "release" else 1
        packets = []
        for seq in range(base, base + 4):
            packet = await _stream_overlap(tb, lane, seq, epoch, 37 + seq)
            packets.append(packet)
            await _send_success(tb, lane, packet, epoch)
            await _wait_cycles(tb)
            if case == "completed":
                await _get_release(tb, lane, packet)
        blocked = await _stream_overlap(tb, lane, base + 4, epoch)
        packets.append(blocked)
        await _send_success(tb, lane, blocked, epoch)
        await _wait_cycles(tb, 32)
        # finishPacket is now stalled on releaseQ or completedQ, not the
        # payload owner. The next packet must still finish its payload.
        youngers = []
        for index in range(15):
            younger = await _stream_overlap(tb, lane, base + 5 + index, epoch, 129)
            youngers.append(younger)
            packets.append(younger)
        final, frame, payload = _overlap_data(lane, base + 20, 17)
        await pipe_put(tb.admitted[lane], tb.clock, final)
        await assert_pipe_empty(tb.requests[lane], tb.clock, cycles=32)
        # Internal retire backpressure must not feed the upstream ready path.
        assert await tb.completions[lane].not_full()
        assert int(dut.RDY_configureEpoch.value) == 0
        assert int(await tb.fault()) == 0
        if case == "release":
            held = await tb.releases[lane].first()
            await _wait_cycles(tb, 24)
            assert await tb.releases[lane].first() == held
            await _get_release(tb, lane, packets[0])
            await _wait_cycles(tb, 16)
            for packet in packets[1:5]:
                await _get_release(tb, lane, packet)
            expected = packets[:5]
        else:
            assert not await tb.releases[lane].not_empty()
            assert int(await tb.head()) == 0
            assert not await tb.retire.not_empty()
            gap = await _stream_overlap(tb, 0, 0, epoch, 33)
            await _send_success(tb, 0, gap, epoch)
            await _get_release(tb, 0, gap)
            expected = [gap] + packets[:5]
            await _get_release(tb, lane, blocked)
        # Freeing exactly one blocked owner permits the last admitted packet.
        await with_timeout(tb.service_packet(lane, frame, payload), 10, "us")
        for packet in expected:
            _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), packet)
        for younger in youngers:
            await _complete_packet(tb, lane, younger, epoch)
        await _complete_packet(tb, lane, final, epoch)
        for pipe in (tb.releases[lane], tb.retire, tb.errors[lane], tb.requests[lane]):
            await assert_pipe_empty(pipe, tb.clock, cycles=16)


@cocotb.test(timeout_time=200, timeout_unit="us")
async def test_overlap_completion_faults_use_old_owner_and_pin_inflight_reads(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    lane = 3
    cases = ["seq0", "seq16", "seq32", "seq48", "epoch", "lane", "failed", "reordered"]
    for case_index, case in enumerate(cases):
        epoch = 0x8500 + case_index
        await _reset_case(tb, epoch)
        oldest = await _stream_overlap(tb, lane, 0, epoch)
        younger, _, _ = _overlap_data(lane, 1, 97)
        await pipe_put(tb.admitted[lane], tb.clock, younger)
        await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
        read = await pipe_get(tb.read_requests[lane], tb.clock, RxPayloadReadRequest)
        assert read.tag.pack() == younger.payloadTag.pack()
        fields = dict(globalSeq=0, epoch=epoch, lane=lane, success=1)
        if case.startswith("seq"):
            # globalSeq 1 is the legitimate younger owner. Keep it only in
            # the directed younger-first success test, not as a malformed case.
            fields["globalSeq"] = 1 << int(case[3:])
            if case == "seq0":
                fields["globalSeq"] = 2
        elif case == "reordered":
            fields["globalSeq"] = 2
        elif case == "epoch":
            fields["epoch"] ^= 0x8000
        elif case == "lane":
            fields["lane"] = 0
        else:
            fields["success"] = 0
        await pipe_put(tb.completions[lane], tb.clock, RxDmaCompletion(**fields))
        await _check_fail_stop(tb, lane, oldest, 8 if case == "failed" else RX_DMA_BAD_COMPLETION)
        # The younger slot is deliberately not released with outstanding reads.
        await assert_pipe_empty(tb.read_requests[lane], tb.clock)
        await assert_pipe_empty(tb.releases[lane], tb.clock)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_overlap_bad_reads_and_duplicate_completions_are_single_release(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    lane = 1
    for case_index, case in enumerate(("invalid", "old_tag", "word", "waiting_read", "duplicate", "idle_completion")):
        epoch = 0x8600 + case_index
        await _reset_case(tb, epoch)
        if case == "idle_completion":
            await pipe_put(tb.completions[lane], tb.clock,
                           RxDmaCompletion(globalSeq=0, epoch=epoch, lane=lane, success=1))
            await _check_fail_stop(tb, lane, None, RX_DMA_BAD_COMPLETION)
            continue
        oldest = await _stream_overlap(tb, lane, 0, epoch)
        packet, frame, payload = _overlap_data(lane, 1, 65)
        await pipe_put(tb.admitted[lane], tb.clock, packet)
        if case == "waiting_read":
            await tb.service_packet(lane, frame, payload)
            await _wait_cycles(tb)
            read = RxPayloadReadRequest(tag=oldest.payloadTag,
                                        wordIndex=int(oldest.payloadStart) // 32)
            await pipe_put(tb.read_responses[lane], tb.clock, _payload_response(read, frame))
            await _check_fail_stop(tb, lane, oldest, RX_DMA_BAD_PAYLOAD)
        elif case == "duplicate":
            await tb.service_packet(lane, frame, payload)
            await _send_success(tb, lane, oldest, epoch)
            _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), oldest)
            await _get_release(tb, lane, oldest)
            await _send_success(tb, lane, oldest, epoch)
            error = await pipe_get(tb.errors[lane], tb.clock, RxError)
            assert int(error.code) == RX_DMA_BAD_COMPLETION
            assert int(error.psn) == int(packet.psn)
            await _get_release(tb, lane, packet)
            assert int(await tb.head()) == 1
            assert int(await tb.fault()) == 1
            await assert_pipe_empty(tb.releases[lane], tb.clock, cycles=32)
            await assert_pipe_empty(tb.retire, tb.clock, cycles=32)
        else:
            await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
            overrides = {"valid": 0} if case == "invalid" else (
                {"tag": oldest.payloadTag} if case == "old_tag" else
                {"wordIndex": int(packet.payloadStart) // 32 + 1})
            await _respond_to_read(tb, lane, packet, frame, 0, **overrides)
            await _check_fail_stop(tb, lane, packet, RX_DMA_BAD_PAYLOAD)
            await assert_pipe_empty(tb.read_requests[lane], tb.clock)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_reset_discards_both_overlap_owners_and_stale_completion_epoch(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    lane = 0
    for case_index, case in enumerate(("two_waiting", "outstanding_read", "blocked_release")):
        epoch = 0x8700 + case_index * 2
        await _reset_case(tb, epoch)
        if case == "blocked_release":
            packets = []
            for seq in range(4):
                packet = await _stream_overlap(tb, lane, seq, epoch, 33)
                packets.append(packet)
                await _send_success(tb, lane, packet, epoch)
                await _wait_cycles(tb)
            packet = await _stream_overlap(tb, lane, 4, epoch, 33)
            await _send_success(tb, lane, packet, epoch)
            await _wait_cycles(tb)
            for packet in packets:
                await _get_release(tb, lane, packet)
            for packet in packets:
                _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), packet)
            await _wait_cycles(tb, 4)
            assert int(await tb.fault()) == 0
            # Prove the input queue still backpressures once its one entry is
            # occupied; reset below must discard this queued completion.
            await pipe_put(tb.completions[lane], tb.clock,
                           RxDmaCompletion(globalSeq=1, epoch=epoch, lane=lane, success=1))
            assert not await tb.completions[lane].not_full()
            assert int(await tb.fault()) == 0
        else:
            await _stream_overlap(tb, lane, 0, epoch)
            if case == "two_waiting":
                await _stream_overlap(tb, lane, 1, epoch)
            else:
                packet, _, _ = _overlap_data(lane, 1)
                await pipe_put(tb.admitted[lane], tb.clock, packet)
                await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
                await pipe_get(tb.read_requests[lane], tb.clock, RxPayloadReadRequest)
        await _reset_case(tb, epoch + 1)
        assert int(await tb.head()) == 0
        assert int(await tb.fault()) == 0
        assert await tb.completions[lane].not_full()
        for pipe in (tb.requests[lane], tb.payloads[lane], tb.read_requests[lane],
                     tb.releases[lane], tb.errors[lane], tb.retire):
            await assert_pipe_empty(pipe, tb.clock, cycles=8)
        await _stream_overlap(tb, lane, 0, epoch + 1)
        await _stream_overlap(tb, lane, 1, epoch + 1)
        # Identity is reused after reset, so only the epoch distinguishes this.
        await pipe_put(tb.completions[lane], tb.clock,
                       RxDmaCompletion(globalSeq=0, epoch=epoch, lane=lane, success=1))
        packet, _, _ = _overlap_data(lane, 0)
        await _check_fail_stop(tb, lane, packet, RX_DMA_BAD_COMPLETION)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_bad_completion_fault_is_not_blocked_by_full_completed_queue(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8801, 2
    await tb.initialize(epoch)
    # Missing global sequence zero blocks the merger, filling completedQ.
    for seq in range(1, 5):
        packet = await _stream_overlap(tb, lane, seq, epoch, 33)
        await _send_success(tb, lane, packet, epoch)
        await _get_release(tb, lane, packet)
    oldest = await _stream_overlap(tb, lane, 5, epoch)
    younger, _, _ = _overlap_data(lane, 6)
    await pipe_put(tb.admitted[lane], tb.clock, younger)
    await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
    await pipe_get(tb.read_requests[lane], tb.clock, RxPayloadReadRequest)
    await pipe_put(tb.completions[lane], tb.clock,
                   RxDmaCompletion(globalSeq=5 ^ (1 << 48), epoch=epoch, lane=lane, success=1))
    await _check_fail_stop(tb, lane, oldest, RX_DMA_BAD_COMPLETION)
    await assert_pipe_empty(tb.read_requests[lane], tb.clock)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_same_lane_younger_first_completion_waits_for_oldest(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8611, 0
    await tb.initialize(epoch)
    first = await _stream_overlap(tb, lane, 0, epoch, 65)
    second = await _stream_overlap(tb, lane, 1, epoch, 97)
    await _wait_cycles(tb, 4)
    # Both payloads are complete. The younger well-formed completion arrives
    # first and must not be paired with the oldest descriptor.
    await _send_success(tb, lane, second, epoch)
    await _wait_cycles(tb, 64)
    assert int(await tb.fault()) == 0
    assert not await tb.retire.not_empty()
    assert not await tb.releases[lane].not_empty()
    await _send_success(tb, lane, first, epoch)
    _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), first)
    await _get_release(tb, lane, first)
    _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), second)
    await _get_release(tb, lane, second)
    await _wait_cycles(tb)
    assert int(await tb.fault()) == 0
    assert int(dut.RDY_configureEpoch.value) == 1
    dut._log.info("M7_SAME_LANE_YOUNGER_FIRST_COMPLETION=PASS")


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_foreign_completion_inside_lane_sequence_range_is_rejected(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8612, 0
    await tb.initialize(epoch)
    oldest = await _stream_overlap(tb, lane, 0, epoch, 65)
    # globalSeq 1 really belongs to another lane, while this lane owns 0 and 2.
    # The old numerical window check incorrectly accepted this forged identity.
    foreign = await _stream_overlap(tb, 1, 1, epoch, 33)
    youngest = await _stream_overlap(tb, lane, 2, epoch, 97)
    await _send_success(tb, 1, foreign, epoch)
    await _get_release(tb, 1, foreign)
    await pipe_put(tb.completions[lane], tb.clock,
                   RxDmaCompletion(globalSeq=1, epoch=epoch, lane=lane, success=1))
    await _check_fail_stop(tb, lane, oldest, RX_DMA_BAD_COMPLETION)
    assert int(await tb.head()) == 0
    assert not await tb.retire.not_empty()
    await assert_pipe_empty(tb.releases[lane], tb.clock, cycles=16)
    dut._log.info("M7_FOREIGN_COMPLETION_INSIDE_RANGE=REJECTED")


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_duplicate_deferred_completion_fails_stop(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8613, 0
    await tb.initialize(epoch)
    oldest = await _stream_overlap(tb, lane, 0, epoch, 65)
    younger = await _stream_overlap(tb, lane, 1, epoch, 97)
    await _send_success(tb, lane, younger, epoch)
    await _wait_cycles(tb, 64)
    assert int(await tb.fault()) == 0
    assert not await tb.retire.not_empty()
    await _send_success(tb, lane, younger, epoch)
    await _check_fail_stop(tb, lane, oldest, RX_DMA_BAD_COMPLETION)
    assert int(await tb.head()) == 0
    assert not await tb.retire.not_empty()
    await assert_pipe_empty(tb.releases[lane], tb.clock, cycles=16)
    dut._log.info("M7_DUPLICATE_DEFERRED_COMPLETION=FAIL_STOP")


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_three_same_lane_completions_b_c_before_a_retire_exactly_once(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8614, 0
    await tb.initialize(epoch)
    packets = [await _stream_overlap(tb, lane, seq, epoch, 65 + seq * 32)
               for seq in range(3)]
    await _wait_cycles(tb, 64)
    for packet in packets[1:]:
        await with_timeout(_send_success(tb, lane, packet, epoch), 10, "us")
        await _wait_cycles(tb, 64)
        assert int(await tb.fault()) == 0
        assert int(await tb.head()) == 0
        for pipe in (tb.retire, tb.releases[lane], tb.errors[lane]):
            assert not await pipe.not_empty()
    # C must have been consumed, not left in the input FIFO blocking A.
    assert await tb.completions[lane].not_full()
    await with_timeout(_send_success(tb, lane, packets[0], epoch), 10, "us")
    for packet in packets:
        _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), packet)
        await _get_release(tb, lane, packet)
    await _wait_cycles(tb, 64)
    assert int(await tb.head()) == 3
    assert int(await tb.fault()) == 0
    assert int(dut.RDY_configureEpoch.value) == 1
    for pipe in (tb.retire, tb.releases[lane], tb.errors[lane]):
        await assert_pipe_empty(pipe, tb.clock, cycles=64)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_duplicate_younger_completion_at_oldest_retire_boundary_fails_stop(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8615, 0
    await tb.initialize(epoch)
    preceding = []
    # Four sequential owners fill releaseQ; drain retireOut, not releases.
    for seq in range(4):
        packet = await _stream_overlap(tb, lane, seq, epoch, 33)
        preceding.append(packet)
        await _send_success(tb, lane, packet, epoch)
        _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), packet)
    first = await _stream_overlap(tb, lane, 4, epoch, 65)
    second = await _stream_overlap(tb, lane, 5, epoch, 97)
    await _send_success(tb, lane, second, epoch)
    await _wait_cycles(tb, 64)
    assert int(await tb.fault()) == 0
    assert int(await tb.head()) == 4
    assert not await tb.retire.not_empty()
    await _send_success(tb, lane, first, epoch)
    await _wait_cycles(tb, 64)
    assert int(await tb.head()) == 4
    assert not await tb.retire.not_empty()
    assert int(await tb.fault()) == 0
    assert await tb.completions[lane].not_full()

    # A is now pending behind full releaseQ, and the original B is deferred.
    # Dequeue at edge N opens one slot. With the non-bypass release FIFO, A
    # finishes at N+1; enqueue duplicate B on that same edge, with no wait.
    await _get_release(tb, lane, preceding[0])
    opened_at = cocotb.utils.get_sim_time(unit="ns")
    await with_timeout(_send_success(tb, lane, second, epoch), 10, "us")
    assert cocotb.utils.get_sim_time(unit="ns") - opened_at == 2, "duplicate missed A's finish edge"
    # A refills releaseQ, so B cannot finish before the duplicate is checked.
    await _wait_cycles(tb, 64)
    _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), first)
    assert int(await tb.head()) == 5
    assert not await tb.retire.not_empty()
    for packet in preceding[1:] + [first]:
        await _get_release(tb, lane, packet)
    error = await pipe_get(tb.errors[lane], tb.clock, RxError)
    assert int(error.code) == RX_DMA_BAD_COMPLETION
    assert int(error.qpn) == int(second.qpn)
    assert int(error.psn) == int(second.psn)
    await _get_release(tb, lane, second)
    assert int(await tb.fault()) == 1
    assert int(await tb.head()) == 5
    for pipe in (tb.retire, tb.releases[lane], tb.errors[lane]):
        await assert_pipe_empty(pipe, tb.clock, cycles=64)
    # In particular, consuming the duplicate must not strand the original
    # deferred B while silently accepting more work or retiring B twice.
    for admitted in tb.admitted:
        assert not await admitted.not_full()
    assert int(await tb.fault()) == 1
    assert int(await tb.head()) == 5


@cocotb.test(timeout_time=200, timeout_unit="us")
async def test_queued_early_completion_keeps_enqueue_time_readiness(dut):
    tb = DmaTB(dut)
    await reset_dut(dut)
    lane = 0
    for case_index, case in enumerate(("payload_not_accepted", "not_admitted")):
        epoch = 0x8616 + case_index
        await _reset_case(tb, epoch)
        preceding = []
        for seq in range(4):
            packet = await _stream_overlap(tb, lane, seq, epoch, 33)
            preceding.append(packet)
            await _send_success(tb, lane, packet, epoch)
            _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), packet)
        older = await _stream_overlap(tb, lane, 4, epoch, 65)
        await _send_success(tb, lane, older, epoch)
        await _wait_cycles(tb, 64)
        assert int(await tb.head()) == 4
        assert not await tb.retire.not_empty()
        assert int(await tb.fault()) == 0
        younger, frame, payload = _overlap_data(lane, 5, 161)
        if case == "payload_not_accepted":
            await pipe_put(tb.admitted[lane], tb.clock, younger)
            request = await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
            assert int(request.globalSeq) == int(younger.globalSeq)
            assert int(request.epoch) == epoch
            for offset in range(0, len(payload), 32):
                await _respond_to_read(tb, lane, younger, frame, offset)
            await _wait_cycles(tb, 64)
            # Four queued beats fill payloadQ, keeping EOP in the alignment
            # pipeline. No younger beat has been accepted by the DMA endpoint.
            assert await tb.payloads[lane].not_empty()
            _check_payload_beat(RxDmaPayloadBeat.unpack(await tb.payloads[lane].first()),
                                younger, epoch, payload, 0)
            assert not await tb.read_requests[lane].not_empty()
        else:
            for pipe in (tb.requests[lane], tb.payloads[lane], tb.read_requests[lane]):
                assert not await pipe.not_empty()

        # The older result cannot finish while all four releases are held.
        # The younger result is accepted NOW, before readiness/admission, not
        # merely offered until the younger payload becomes eligible later.
        assert await tb.completions[lane].not_full()
        await with_timeout(_send_success(tb, lane, younger, epoch), 10, "us")
        await _wait_cycles(tb, 64)
        assert int(await tb.head()) == 4
        assert int(await tb.fault()) == 0
        if case == "not_admitted":
            await pipe_put(tb.admitted[lane], tb.clock, younger)
            request = await with_timeout(tb.service_packet(lane, frame, payload), 10, "us")
            assert int(request.globalSeq) == int(younger.globalSeq)
            assert int(request.epoch) == epoch
        else:
            for offset in range(0, len(payload), 32):
                beat = await pipe_get(tb.payloads[lane], tb.clock, RxDmaPayloadBeat)
                _check_payload_beat(beat, younger, epoch, payload, offset)
        await _wait_cycles(tb, 64)
        assert int(await tb.head()) == 4
        assert not await tb.retire.not_empty()
        assert int(await tb.fault()) == 0
        await assert_pipe_empty(tb.payloads[lane], tb.clock, cycles=64)

        # Only after the younger is fully streamed do we unblock the older.
        for packet in preceding:
            await _get_release(tb, lane, packet)
        error = await pipe_get(tb.errors[lane], tb.clock, RxError)
        assert int(error.code) == RX_DMA_BAD_COMPLETION
        assert int(error.qpn) == int(younger.qpn)
        await _wait_cycles(tb, 64)
        assert int(await tb.fault()) == 1
        # Validation may fault the pending oldest or let that valid owner
        # finish first. Neither ordering may successfully retire the younger.
        older_retired = await tb.retire.not_empty()
        if older_retired:
            _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), older)
        # A valid older owner may finish locally but remain in the ordered
        # retire pipeline when the younger fault freezes that pipeline.
        younger_fault = int(error.psn) == int(younger.psn)
        assert younger_fault or int(error.psn) == int(older.psn)
        assert not older_retired or younger_fault
        await _get_release(tb, lane, older)
        if younger_fault:
            await _get_release(tb, lane, younger)
        assert int(await tb.head()) == 4 + int(older_retired)
        for pipe in (tb.retire, tb.releases[lane], tb.errors[lane]):
            await assert_pipe_empty(pipe, tb.clock, cycles=64)
        for admitted in tb.admitted:
            assert not await admitted.not_full()
        assert int(await tb.fault()) == 1


@cocotb.test(timeout_time=100, timeout_unit="us")
async def test_queued_eop_handoff_preserves_output_order_and_completion_readiness(dut):
    """A queued EOP frees streaming state, not the DMA-completion frontier."""
    tb = DmaTB(dut)
    await reset_dut(dut)
    lane = 0
    for early in (False, True):
        epoch = 0x8710 + int(early)
        await _reset_case(tb, epoch)
        first, first_frame, first_payload = _overlap_data(lane, 0, 65)
        second, second_frame, second_payload = _overlap_data(lane, 1, 33)
        await pipe_put(tb.admitted[lane], tb.clock, first)
        await pipe_put(tb.admitted[lane], tb.clock, second)
        request = await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
        assert int(request.globalSeq) == 0
        for offset in range(0, len(first_payload), 32):
            await _respond_to_read(tb, lane, first, first_frame, offset)
        # No payload has been consumed. The three-beat first packet fits in
        # payloadQ, so the next descriptor must not wait for its EOP dequeue.
        request = await with_timeout(
            pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest), 1, "us")
        assert int(request.globalSeq) == 1 and int(request.epoch) == epoch
        await _wait_cycles(tb, 8)
        _check_payload_beat(RxDmaPayloadBeat.unpack(await tb.payloads[lane].first()),
                            first, epoch, first_payload, 0)
        assert int(dut.RDY_configureEpoch.value) == 0
        if early:
            await _send_success(tb, lane, first, epoch)
            await _check_fail_stop(tb, lane, first, RX_DMA_BAD_COMPLETION)
            continue
        for offset in range(0, len(second_payload), 32):
            await _respond_to_read(tb, lane, second, second_frame, offset)
        for offset in range(0, len(first_payload), 32):
            beat = await pipe_get(tb.payloads[lane], tb.clock, RxDmaPayloadBeat)
            _check_payload_beat(beat, first, epoch, first_payload, offset)
        await _send_success(tb, lane, first, epoch)
        _check_retire_packet(await pipe_get(tb.retire, tb.clock, RxDmaRetire), first)
        await _get_release(tb, lane, first)
        for offset in range(0, len(second_payload), 32):
            beat = await pipe_get(tb.payloads[lane], tb.clock, RxDmaPayloadBeat)
            _check_payload_beat(beat, second, epoch, second_payload, offset)
        await _complete_packet(tb, lane, second, epoch)


@cocotb.test(timeout_time=50, timeout_unit="us")
async def test_completion_on_eop_handshake_edge_is_not_premature(dut):
    """Both independent handshakes commit on the same edge, including first use."""
    tb = DmaTB(dut)
    await reset_dut(dut)
    epoch, lane = 0x8720, 0
    await tb.initialize(epoch)
    for seq in range(3):
        packet, frame, payload = _overlap_data(lane, seq, 1)
        await pipe_put(tb.admitted[lane], tb.clock, packet)
        request = await pipe_get(tb.requests[lane], tb.clock, RxDmaWriteRequest)
        assert int(request.globalSeq) == seq
        await _respond_to_read(tb, lane, packet, frame, 0)
        while not await tb.payloads[lane].not_empty():
            await RisingEdge(tb.clock)
        await FallingEdge(tb.clock)
        await Timer(1, unit="ps")
        assert int(dut.RDY_lane0PayloadOut_deq.value) == 1
        assert int(dut.RDY_lane0CompletionIn_enq.value) == 1
        beat = RxDmaPayloadBeat.unpack(int(dut.lane0PayloadOut_first.value))
        _check_payload_beat(beat, packet, epoch, payload, 0)
        dut.lane0CompletionIn_enq_value.value = RxDmaCompletion(
            globalSeq=seq, epoch=epoch, lane=lane, success=1).pack()
        dut.EN_lane0PayloadOut_deq.value = 1
        dut.EN_lane0CompletionIn_enq.value = 1
        await RisingEdge(tb.clock)
        await FallingEdge(tb.clock)
        dut.EN_lane0PayloadOut_deq.value = 0
        dut.EN_lane0CompletionIn_enq.value = 0
        retired = await with_timeout(pipe_get(tb.retire, tb.clock, RxDmaRetire), 2, "us")
        _check_retire_packet(retired, packet)
        await _get_release(tb, lane, packet)
        assert int(await tb.fault()) == 0
