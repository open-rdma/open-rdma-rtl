from __future__ import annotations

import os
import random

import cocotb
from cocotb.triggers import RisingEdge, with_timeout

from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut, ValueMethod
from openrdma_flow_tb.rx.bfm.common import assert_pipe_empty, pipe_get, pipe_put, reset_dut
from openrdma_flow_tb.rx.model.types import (
    RxAdmittedPacket,
    RxBufferRelease,
    RxError,
    RxFeedback,
    RxParsedPacket,
    RxQpConfig,
    RxReceiveProgress,
    tag,
)
from openrdma_flow_tb.rx.model.wire import OP_WRITE_FIRST, OP_WRITE_LAST, OP_WRITE_MIDDLE, OP_WRITE_ONLY


RKEY = 0x12345678
# Local WIRE_MRC_IPV4_ECMP_NO_ICRC normal-Write subset. These literals avoid
# changing the shared Python model (the M6 tests exercise the parsed seam).
OP_MRC_WRITE_FIRST = 0xC6
OP_MRC_WRITE_MIDDLE = 0xC7
OP_MRC_WRITE_LAST = 0xC8
OP_MRC_WRITE_ONLY = 0xCA


def qp_config(qpn: int, initial_psn: int, pmtu: int = 0) -> RxQpConfig:
    return RxQpConfig(
        valid=1,
        qpn=qpn,
        initialPsn=initial_psn,
        pmtu=pmtu,
        rkey=RKEY,
        virtualBase=0x1000,
        physicalBase=0x8000,
        regionBytes=0x20000,
        remoteWrite=1,
    )


def parsed(
    lane: int,
    psn: int,
    opcode: int,
    payload_bytes: int,
    *,
    qpn: int = 7,
    remote_addr: int = 0,
    rkey: int = 0,
    message_bytes: int = 0,
    generation: int = 0,
    first: bool | None = None,
    last: bool | None = None,
) -> RxParsedPacket:
    if first is None:
        first = opcode in (
            OP_WRITE_FIRST, OP_WRITE_ONLY, OP_MRC_WRITE_FIRST, OP_MRC_WRITE_ONLY,
        )
    if last is None:
        last = opcode in (
            OP_WRITE_LAST, OP_WRITE_ONLY, OP_MRC_WRITE_LAST, OP_MRC_WRITE_ONLY,
        )
    return RxParsedPacket(
        payloadTag=tag(lane, psn & 0xF, generation),
        lane=lane,
        qpn=qpn,
        psn=psn & 0xFFFFFF,
        opcode=opcode,
        ecn=0,
        payloadStart=(74 if opcode in (
            OP_MRC_WRITE_FIRST, OP_MRC_WRITE_ONLY,
        ) else 70) if first else 54,
        payloadBytes=payload_bytes,
        remoteAddr=remote_addr if first else 0,
        rkey=rkey if first else 0,
        messageBytes=message_bytes if first else 0,
        first=int(first),
        last=int(last),
    )


class RqTB:
    def __init__(self, dut) -> None:
        self.dut = dut
        self.clock = dut.CLK
        self.config = [ActionMethod(dut, f"configure{i}", self.clock) for i in range(4)]
        self.start_method = ActionMethod(dut, "start", self.clock)
        self.progress_methods = [ValueMethod(dut, f"progress{i}", self.clock) for i in range(4)]
        self.next_seq = ValueMethod(dut, "nextGlobalSeq", self.clock)
        self.fault = ValueMethod(dut, "faulted", self.clock)
        self.inputs = [PipeIn(dut, f"lane{i}PacketIn", self.clock) for i in range(4)]
        self.admitted = [PipeOut(dut, f"lane{i}AdmittedOut", self.clock) for i in range(4)]
        self.releases = [PipeOut(dut, f"lane{i}ReleaseOut", self.clock) for i in range(4)]
        self.feedback = PipeOut(dut, "feedbackOut", self.clock)
        self.error = PipeOut(dut, "errorOut", self.clock)

    async def initialize(self, configs: list[RxQpConfig]) -> None:
        for index, cfg in enumerate(configs):
            await self.config[index](cfg=cfg.pack())
        await self.start_method()

    async def progress(self, qp: int) -> RxReceiveProgress:
        return RxReceiveProgress.unpack(await self.progress_methods[qp]())

    async def collect_admitted(self, count: int) -> list[RxAdmittedPacket]:
        result: list[RxAdmittedPacket] = []

        async def collect() -> None:
            while len(result) < count:
                found = False
                for lane in range(4):
                    if await self.admitted[lane].not_empty():
                        raw = await self.admitted[lane].first()
                        await self.admitted[lane].deq()
                        result.append(RxAdmittedPacket.unpack(raw))
                        found = True
                if not found:
                    await RisingEdge(self.clock)

        await with_timeout(collect(), 20_000, "ns")
        return result


@cocotb.test()
async def test_first_arrives_last_receive_ack_precedes_dma(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 0xFFFFFE)])
    packets = [
        parsed(2, 0, OP_WRITE_LAST, 28, qpn=7),
        parsed(1, 0xFFFFFF, OP_WRITE_MIDDLE, 244, qpn=7),
    ]
    for packet in packets:
        await pipe_put(tb.inputs[int(packet.lane)], tb.clock, packet)
    for _ in range(24):
        await RisingEdge(tb.clock)
    assert not await tb.feedback.not_empty(), "continuation was ACKed before FIRST"
    for output in tb.admitted:
        assert not await output.not_empty()

    first = parsed(
        0,
        0xFFFFFE,
        OP_WRITE_FIRST,
        228,
        qpn=7,
        remote_addr=0x2000,
        rkey=RKEY,
        message_bytes=500,
    )
    await pipe_put(tb.inputs[0], tb.clock, first)
    admitted = await tb.collect_admitted(3)
    admitted.sort(key=lambda packet: int(packet.globalSeq))
    assert [int(packet.globalSeq) for packet in admitted] == [0, 1, 2]
    assert {int(packet.psn) for packet in admitted} == {0xFFFFFE, 0xFFFFFF, 0}
    assert {int(packet.dmaAddr) for packet in admitted} == {
        0x9000,
        0x9000 + 228,
        0x9000 + 228 + 244,
    }
    feedback = [await pipe_get(tb.feedback, tb.clock, RxFeedback) for _ in range(3)]
    assert int(feedback[-1].ackPsn) == 0
    progress = await tb.progress(0)
    assert int(progress.ackPsn) == 0
    assert int(progress.receiveBitmap) == 0
    assert int(progress.oooCount) == 0
    assert int(await tb.next_seq()) == 3
    assert int(await tb.fault()) == 0


@cocotb.test()
async def test_duplicate_window_edge_and_right_edge(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(11, 200)])
    message_bytes = 228 + 16 * 244
    first = parsed(
        0,
        200,
        OP_WRITE_FIRST,
        228,
        qpn=11,
        remote_addr=0x3000,
        rkey=RKEY,
        message_bytes=message_bytes,
    )
    await pipe_put(tb.inputs[0], tb.clock, first)
    await tb.collect_admitted(1)
    await pipe_get(tb.feedback, tb.clock, RxFeedback)

    duplicate = parsed(
        1,
        200,
        OP_WRITE_FIRST,
        228,
        qpn=11,
        remote_addr=0x3000,
        rkey=RKEY,
        message_bytes=message_bytes,
        generation=1,
    )
    await pipe_put(tb.inputs[1], tb.clock, duplicate)
    release = await pipe_get(tb.releases[1], tb.clock, RxBufferRelease)
    assert int(release.tag.generation) == 1
    await pipe_get(tb.feedback, tb.clock, RxFeedback)
    assert int(await tb.next_seq()) == 1

    edge = parsed(2, 216, OP_WRITE_LAST, 244, qpn=11)
    await pipe_put(tb.inputs[2], tb.clock, edge)
    edge_admitted = await tb.collect_admitted(1)
    assert int(edge_admitted[0].globalSeq) == 1
    sack = await pipe_get(tb.feedback, tb.clock, RxFeedback)
    assert int(sack.kind) == 1
    assert int(sack.sackBitmap) == 1 << 15
    assert int(sack.oooCount) == 1

    outside = parsed(3, 217, OP_WRITE_MIDDLE, 244, qpn=11)
    await pipe_put(tb.inputs[3], tb.clock, outside)
    nak = await pipe_get(tb.feedback, tb.clock, RxFeedback)
    error = await pipe_get(tb.error, tb.clock, RxError)
    await pipe_get(tb.releases[3], tb.clock, RxBufferRelease)
    assert int(nak.kind) == 2
    assert int(error.code) == 3
    assert int(await tb.next_seq()) == 2


@cocotb.test()
async def test_admitted_backpressure_keeps_bitmap_commit_atomic(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(5, 10)])
    for index in range(5):
        packet = parsed(
            index & 3,
            10 + index,
            OP_WRITE_ONLY,
            1,
            qpn=5,
            remote_addr=0x4000 + index,
            rkey=RKEY,
            message_bytes=1,
        )
        await pipe_put(tb.inputs[index & 3], tb.clock, packet)
    async def wait_for_commit():
        while int(await tb.next_seq()) != 5:
            await RisingEdge(tb.clock)

    await with_timeout(wait_for_commit(), 20_000, "ns")
    # 少量反压可由 lane/route FIFO 吸收；这里只验证五包最终原子提交。
    assert int(await tb.next_seq()) == 5
    progress = await tb.progress(0)
    assert int(progress.ackPsn) == 14
    admitted = await tb.collect_admitted(5)
    assert sorted(int(packet.globalSeq) for packet in admitted) == list(range(5))


@cocotb.test()
async def test_bad_rkey_does_not_commit_and_enters_fail_stop(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 50)])
    bad = parsed(
        0,
        50,
        OP_WRITE_ONLY,
        4,
        qpn=7,
        remote_addr=0x2000,
        rkey=0xDEADBEEF,
        message_bytes=4,
    )
    await pipe_put(tb.inputs[0], tb.clock, bad)
    error = await pipe_get(tb.error, tb.clock, RxError)
    await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
    assert int(error.code) == 5
    assert int(await tb.fault()) == 1
    assert not await tb.inputs[0].not_full()
    assert int(await tb.next_seq()) == 0
    progress = await tb.progress(0)
    assert int(progress.ackPsn) == 49
    await assert_pipe_empty(tb.feedback, tb.clock)
    for output in tb.admitted:
        await assert_pipe_empty(output, tb.clock)


@cocotb.test()
async def test_first_replaces_same_psn_pending_continuation(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 100)])
    poison = parsed(1, 100, OP_WRITE_MIDDLE, 244, qpn=7)
    await pipe_put(tb.inputs[1], tb.clock, poison)
    for _ in range(12):
        await RisingEdge(tb.clock)
    first = parsed(
        0,
        100,
        OP_WRITE_FIRST,
        228,
        qpn=7,
        remote_addr=0x2000,
        rkey=RKEY,
        message_bytes=500,
        generation=1,
    )
    await pipe_put(tb.inputs[0], tb.clock, first)
    released = await pipe_get(tb.releases[1], tb.clock, RxBufferRelease)
    assert int(released.tag.pack()) == int(poison.payloadTag.pack())
    admitted = await tb.collect_admitted(1)
    assert int(admitted[0].psn) == 100
    assert int(admitted[0].first) == 1
    assert int(await tb.next_seq()) == 1


@cocotb.test()
async def test_missing_first_pending_times_out_and_releases_slot(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 100)])
    orphan = parsed(2, 100, OP_WRITE_MIDDLE, 244, qpn=7)
    await pipe_put(tb.inputs[2], tb.clock, orphan)
    error = await pipe_get(tb.error, tb.clock, RxError)
    feedback = await pipe_get(tb.feedback, tb.clock, RxFeedback)
    released = await pipe_get(tb.releases[2], tb.clock, RxBufferRelease)
    assert int(error.code) == 17
    assert int(feedback.kind) == 2
    assert int(released.tag.pack()) == int(orphan.payloadTag.pack())
    assert int(await tb.next_seq()) == 0

    retry = parsed(
        0,
        100,
        OP_WRITE_ONLY,
        4,
        qpn=7,
        remote_addr=0x2000,
        rkey=RKEY,
        message_bytes=4,
        generation=1,
    )
    await pipe_put(tb.inputs[0], tb.clock, retry)
    admitted = await tb.collect_admitted(1)
    assert int(admitted[0].globalSeq) == 0


@cocotb.test()
async def test_correct_first_replaces_bad_pending_first(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 100)])
    current_first = parsed(
        0, 100, OP_WRITE_FIRST, 228, qpn=7,
        remote_addr=0x2000, rkey=RKEY, message_bytes=500,
    )
    await pipe_put(tb.inputs[0], tb.clock, current_first)
    await tb.collect_admitted(1)
    await pipe_get(tb.feedback, tb.clock, RxFeedback)

    bad_next = parsed(
        1, 103, OP_WRITE_FIRST, 228, qpn=7,
        remote_addr=0x3000, rkey=0xDEADBEEF, message_bytes=500,
    )
    await pipe_put(tb.inputs[1], tb.clock, bad_next)
    for _ in range(12):
        await RisingEdge(tb.clock)
    good_next = parsed(
        2, 103, OP_WRITE_FIRST, 228, qpn=7,
        remote_addr=0x3000, rkey=RKEY, message_bytes=500, generation=1,
    )
    await pipe_put(tb.inputs[2], tb.clock, good_next)
    released = await pipe_get(tb.releases[1], tb.clock, RxBufferRelease)
    assert int(released.tag.pack()) == int(bad_next.payloadTag.pack())

    await pipe_put(tb.inputs[3], tb.clock, parsed(3, 101, OP_WRITE_MIDDLE, 244, qpn=7))
    await pipe_put(tb.inputs[0], tb.clock, parsed(0, 102, OP_WRITE_LAST, 28, qpn=7))
    admitted = await tb.collect_admitted(3)
    assert {int(packet.psn) for packet in admitted} == {101, 102, 103}
    next_first = next(packet for packet in admitted if int(packet.psn) == 103)
    assert int(next_first.first) == 1
    assert int(next_first.globalSeq) == 3
    assert int(await tb.fault()) == 0


@cocotb.test()
async def test_whole_message_physical_overflow_fails_before_commit(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    cfg = RxQpConfig(
        valid=1,
        qpn=7,
        initialPsn=50,
        pmtu=0,
        rkey=RKEY,
        virtualBase=0x1000,
        physicalBase=(1 << 64) - 200,
        regionBytes=0x10000,
        remoteWrite=1,
    )
    await tb.initialize([cfg])
    first = parsed(
        0,
        50,
        OP_WRITE_FIRST,
        228,
        qpn=7,
        remote_addr=0x1000,
        rkey=RKEY,
        message_bytes=500,
    )
    await pipe_put(tb.inputs[0], tb.clock, first)
    error = await pipe_get(tb.error, tb.clock, RxError)
    await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
    assert int(error.code) == 5
    assert int(await tb.next_seq()) == 0
    progress = await tb.progress(0)
    assert int(progress.ackPsn) == 49


@cocotb.test()
async def test_mrc_513_out_of_order_full_pmtu_reaches_dma(dut):
    """Exact local experimental MRC semantics: [256, 256, 1], PSNs wrap."""
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 0xFFFFFE)])
    first = parsed(
        0, 0xFFFFFE, OP_MRC_WRITE_FIRST, 256,
        remote_addr=0x2000, rkey=RKEY, message_bytes=513,
    )
    middle = parsed(3, 0xFFFFFF, OP_MRC_WRITE_MIDDLE, 256)
    last = parsed(1, 0, OP_MRC_WRITE_LAST, 1)
    # LAST and MIDDLE arrive before FIRST and on different lanes.
    for packet in (last, middle, first):
        await pipe_put(tb.inputs[int(packet.lane)], tb.clock, packet)
    admitted = await tb.collect_admitted(3)
    by_psn = {int(packet.psn): packet for packet in admitted}
    assert set(by_psn) == {0xFFFFFE, 0xFFFFFF, 0}
    assert [int(by_psn[psn].payloadBytes) for psn in (0xFFFFFE, 0xFFFFFF, 0)] == [256, 256, 1]
    assert [int(by_psn[psn].dmaAddr) for psn in (0xFFFFFE, 0xFFFFFF, 0)] == [0x9000, 0x9100, 0x9200]
    assert [int(by_psn[psn].messageBytes) for psn in (0xFFFFFE, 0xFFFFFF, 0)] == [513, 513, 513]
    assert [int(by_psn[psn].messageLastPsn) for psn in (0xFFFFFE, 0xFFFFFF, 0)] == [0, 0, 0]
    assert [int(by_psn[psn].payloadStart) for psn in (0xFFFFFE, 0xFFFFFF, 0)] == [74, 54, 54]
    assert [int(by_psn[psn].messageComplete) for psn in (0xFFFFFE, 0xFFFFFF, 0)] == [0, 0, 1]
    feedback = [await pipe_get(tb.feedback, tb.clock, RxFeedback) for _ in range(3)]
    assert int(feedback[-1].ackPsn) == 0
    progress = await tb.progress(0)
    assert int(progress.ackPsn) == 0
    assert int(progress.receiveBitmap) == 0
    assert int(progress.oooCount) == 0
    assert int(await tb.next_seq()) == 3
    assert not int(await tb.fault())


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_mrc_invalid_segments_are_rejected(dut):
    cases = (
        ("payload", dict(payload_bytes=255, error_code=4)),
        ("address", dict(remote_addr=0x2004, first=True, last=True, error_code=4)),
        ("rkey", dict(rkey=0xDEADBEEF, error_code=5)),
        ("message_length", dict(message_bytes=512, first=True, last=False, payload_bytes=257, error_code=4)),
        ("message_count", dict(message_bytes=514, first=True, last=True, payload_bytes=256, error_code=4)),
        ("message_too_short", dict(message_bytes=256, first=True, last=True, payload_bytes=1, error_code=4)),
        ("opcode", dict(opcode=OP_MRC_WRITE_MIDDLE, first=True, last=False, error_code=4)),
        ("only_as_first", dict(opcode=OP_MRC_WRITE_ONLY, error_code=4)),
        ("only_as_continuation", dict(opcode=OP_MRC_WRITE_ONLY, first=True, last=False, message_bytes=1025, error_code=4)),
    )
    for name, override in cases:
        tb = RqTB(dut)
        await reset_dut(dut)
        await tb.initialize([qp_config(7, 0xFFFFFE)])
        fields = dict(
            lane=0, psn=0xFFFFFE, opcode=OP_MRC_WRITE_FIRST, payload_bytes=256,
            remote_addr=0x2000, rkey=RKEY, message_bytes=513,
            error_code=4,
        )
        fields.update(override)
        expected_error = fields.pop("error_code")
        if "first" in override or "last" in override:
            fields["first"] = override.get("first", True)
            fields["last"] = override.get("last", True)
        bad = parsed(**fields)
        await pipe_put(tb.inputs[0], tb.clock, bad)
        dut._log.info("MRC invalid case %s sent", name)
        error = await pipe_get(tb.error, tb.clock, RxError)
        release = await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
        assert int(error.code) == expected_error, name
        assert int(release.tag.pack()) == int(bad.payloadTag.pack()), name
        assert int(await tb.fault()) == 1, name
        assert int(await tb.next_seq()) == 0, name
        progress = await tb.progress(0)
        assert int(progress.ackPsn) == 0xFFFFFD, name
        await assert_pipe_empty(tb.feedback, tb.clock)
        for output in tb.admitted:
            await assert_pipe_empty(output, tb.clock)
        dut._log.info("MRC invalid case rejected: %s", name)


@cocotb.test()
async def test_mrc_packet_does_not_loosen_legacy_validation(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 10), qp_config(8, 10)])
    # QP8 MRC uses the full limit, then QP7 legacy receives 256 bytes. A QP-wide
    # or latched MRC mode would incorrectly admit the oversized legacy FIRST.
    mrc = parsed(3, 10, OP_MRC_WRITE_FIRST, 256, qpn=8,
                 remote_addr=0x2000, rkey=RKEY, message_bytes=513)
    legacy_bad = parsed(1, 10, OP_WRITE_FIRST, 256,
                        remote_addr=0x2000, rkey=RKEY, message_bytes=513)
    await pipe_put(tb.inputs[3], tb.clock, mrc)
    mrc_admitted = await tb.collect_admitted(1)
    assert int(mrc_admitted[0].qpn) == 8
    assert int(mrc_admitted[0].payloadBytes) == 256
    await pipe_get(tb.feedback, tb.clock, RxFeedback)
    await pipe_put(tb.inputs[1], tb.clock, legacy_bad)
    error = await pipe_get(tb.error, tb.clock, RxError)
    release = await pipe_get(tb.releases[1], tb.clock, RxBufferRelease)
    assert int(error.code) == 4
    assert int(release.tag.pack()) == int(legacy_bad.payloadTag.pack())
    assert int(await tb.fault()) == 1
    # An earlier valid MRC packet on another QP may already have committed;
    # fail-stop must prevent any later packet from entering that pipeline.
    assert int(await tb.next_seq()) == 1
    progress = await tb.progress(1)
    assert int(progress.ackPsn) == 10


@cocotb.test()
async def test_mrc_mixed_legacy_continuation_is_rejected(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 10)])
    first = parsed(0, 10, OP_MRC_WRITE_FIRST, 256,
                   remote_addr=0x2000, rkey=RKEY, message_bytes=513)
    legacy_middle = parsed(1, 11, OP_WRITE_MIDDLE, 256)
    await pipe_put(tb.inputs[0], tb.clock, first)
    await pipe_put(tb.inputs[1], tb.clock, legacy_middle)
    # FIRST is admitted, but the legacy opcode cannot borrow MRC's 256-byte
    # continuation capacity and therefore fails before its bitmap commit.
    first_admitted = await tb.collect_admitted(1)
    assert int(first_admitted[0].psn) == 10
    error = await pipe_get(tb.error, tb.clock, RxError)
    release = await pipe_get(tb.releases[1], tb.clock, RxBufferRelease)
    assert int(error.code) == 4
    assert int(release.tag.pack()) == int(legacy_middle.payloadTag.pack())
    assert int(await tb.fault()) == 1
    assert int(await tb.next_seq()) == 1
    progress = await tb.progress(0)
    assert int(progress.ackPsn) == 10


@cocotb.test()
async def test_mrc_zero_length_count_is_guarded(dut):
    # Zero-length requests are dropped on TX and never reach M5. A synthetic
    # MRC ONLY here establishes a deliberately impossible context, which M6
    # must handle without underflow/divide-by-zero (no admit/no hang).
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 100)])
    packet = parsed(0, 100, OP_MRC_WRITE_ONLY, 1,
                    remote_addr=0x2000, rkey=RKEY, message_bytes=0)
    await pipe_put(tb.inputs[0], tb.clock, packet)
    for _ in range(80):
        await RisingEdge(tb.clock)
    assert int(await tb.next_seq()) == 0
    assert int(await tb.fault()) == 0
    for output in tb.admitted:
        await assert_pipe_empty(output, tb.clock)
    await assert_pipe_empty(tb.feedback, tb.clock)


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_mrc_all_pmtu_count_boundaries(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    for pmtu in range(5):
        full = 256 << pmtu
        for length in (1, full, full + 1, 2 * full):
            dut.RST_N.value = 0
            for _ in range(8):
                await RisingEdge(tb.clock)
            dut.RST_N.value = 1
            for _ in range(8):
                await RisingEdge(tb.clock)
            await tb.initialize([qp_config(7, 100, pmtu)])
            count = 1 + (length - 1) // full
            packet = parsed(0, 100, OP_MRC_WRITE_ONLY if count == 1 else OP_MRC_WRITE_FIRST,
                            min(full, length), remote_addr=0x2000,
                            rkey=RKEY, message_bytes=length, generation=pmtu)
            await pipe_put(tb.inputs[0], tb.clock, packet)
            admitted = (await tb.collect_admitted(1))[0]
            assert int(admitted.messageLastPsn) == 100 + count - 1
            assert int(admitted.messageComplete) == (count == 1)
            await pipe_get(tb.feedback, tb.clock, RxFeedback)
            assert not int(await tb.fault())


@cocotb.test(skip=os.getenv("RX_MVP_SUITE") != "long")
async def test_long_fixed_seed_reorder_and_lane_mix(dut):
    seed = 0x52444D41
    rng = random.Random(seed)
    dut._log.info("RX RQ long-test seed=%#x", seed)
    tb = RqTB(dut)
    await reset_dut(dut)
    initial_psn = 1000
    await tb.initialize([qp_config(7, initial_psn)])
    expected_seq = 0
    for message_index in range(32):
        base = initial_psn + message_index * 3
        address = 0x2000 + message_index * 0x200
        packets = [
            parsed(
                rng.randrange(4),
                base,
                OP_WRITE_FIRST,
                228,
                qpn=7,
                remote_addr=address,
                rkey=RKEY,
                message_bytes=500,
                generation=message_index,
            ),
            parsed(
                rng.randrange(4),
                base + 1,
                OP_WRITE_MIDDLE,
                244,
                qpn=7,
                generation=message_index,
            ),
            parsed(
                rng.randrange(4),
                base + 2,
                OP_WRITE_LAST,
                28,
                qpn=7,
                generation=message_index,
            ),
        ]
        rng.shuffle(packets)
        for packet in packets:
            await pipe_put(tb.inputs[int(packet.lane)], tb.clock, packet)
        admitted = await tb.collect_admitted(3)
        seqs = sorted(int(packet.globalSeq) for packet in admitted)
        assert seqs == list(range(expected_seq, expected_seq + 3))
        expected_seq += 3
        feedback = [await pipe_get(tb.feedback, tb.clock, RxFeedback) for _ in range(3)]
        assert int(feedback[-1].ackPsn) == (base + 2) & 0xFFFFFF
    assert int(await tb.next_seq()) == expected_seq
    progress = await tb.progress(0)
    assert int(progress.ackPsn) == (initial_psn + 32 * 3 - 1) & 0xFFFFFF
    assert int(progress.receiveBitmap) == 0
    assert int(await tb.fault()) == 0


@cocotb.test()
async def test_all_pmtu_exact_division_boundaries_and_max_count(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    for pmtu in range(5):
        first_limit = (256 << pmtu) - 28
        cont_limit = (256 << pmtu) - 12
        lengths = [1, first_limit - 1, first_limit, first_limit + 1,
                   first_limit + cont_limit - 1, first_limit + cont_limit,
                   first_limit + cont_limit + 1, (1 << 25) - 1]
        for length in lengths:
            # reset_dut 启动 clock 仅一次；后续只切换 reset，覆盖在途状态清理。
            dut.RST_N.value = 0
            for _ in range(4):
                await RisingEdge(tb.clock)
            dut.RST_N.value = 1
            for _ in range(4):
                await RisingEdge(tb.clock)
            cfg = RxQpConfig(valid=1, qpn=7, initialPsn=0xFFFFFE, pmtu=pmtu,
                             rkey=RKEY, virtualBase=0x1000, physicalBase=0xFFFFFFF0,
                             regionBytes=1 << 26, remoteWrite=1)
            await tb.initialize([cfg])
            count = 1 + max(0, length - first_limit + cont_limit - 1) // cont_limit
            packet = parsed(0, 0xFFFFFE, OP_WRITE_ONLY if count == 1 else OP_WRITE_FIRST,
                            min(first_limit, length), remote_addr=0x1000,
                            rkey=RKEY, message_bytes=length)
            await pipe_put(tb.inputs[0], tb.clock, packet)
            first = (await tb.collect_admitted(1))[0]
            assert int(first.messageLastPsn) == (0xFFFFFE + count - 1) & 0xFFFFFF
            assert int(first.dmaAddr) == 0xFFFFFFF0
            assert int(first.messageComplete) == (count == 1)
            await pipe_get(tb.feedback, tb.clock, RxFeedback)
            # 小消息走完全程，检查每个 PMTU 的 offset 与跨 32-bit carry。
            if count <= 3:
                for index in range(1, count):
                    offset = first_limit + (index - 1) * cont_limit
                    size = min(cont_limit, length - offset)
                    packet = parsed(index & 3, 0xFFFFFE + index,
                                    OP_WRITE_LAST if index == count - 1 else OP_WRITE_MIDDLE,
                                    size)
                    await pipe_put(tb.inputs[index & 3], tb.clock, packet)
                    admitted = (await tb.collect_admitted(1))[0]
                    assert int(admitted.dmaAddr) == 0xFFFFFFF0 + offset
                    assert int(admitted.messageComplete) == (index == count - 1)
                    await pipe_get(tb.feedback, tb.clock, RxFeedback)
            assert not int(await tb.fault())


@cocotb.test()
async def test_full_bitmap_advances_sixteen_in_one_commit(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 100)])
    await pipe_put(tb.inputs[0], tb.clock,
                   parsed(0, 100, OP_WRITE_FIRST, 228, remote_addr=0x2000,
                          rkey=RKEY, message_bytes=228 + 16 * 244))
    await tb.collect_admitted(1)
    await pipe_get(tb.feedback, tb.clock, RxFeedback)
    for psn in range(102, 117):
        lane = psn & 3
        await pipe_put(tb.inputs[lane], tb.clock,
                       parsed(lane, psn, OP_WRITE_LAST if psn == 116 else OP_WRITE_MIDDLE, 244))
        await tb.collect_admitted(1)
        await pipe_get(tb.feedback, tb.clock, RxFeedback)
    before = await tb.progress(0)
    assert int(before.receiveBitmap) == 0xFFFE
    await pipe_put(tb.inputs[1], tb.clock, parsed(1, 101, OP_WRITE_MIDDLE, 244))
    admitted = (await tb.collect_admitted(1))[0]
    feedback = await pipe_get(tb.feedback, tb.clock, RxFeedback)
    assert int(admitted.ackPsnAfterMerge) == 116
    assert int(admitted.messageComplete) == 1
    assert int(feedback.sackBitmap) == int(feedback.oooCount) == 0


@cocotb.test()
async def test_four_qp_interleave_preserves_state_and_global_sequence(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(10 + i, 1000 + 100 * i, i) for i in range(4)])
    packets = []
    for n in range(3):
        for qp in range(4):
            packets.append(parsed(qp, 1000 + 100 * qp + n, OP_WRITE_ONLY, 4,
                                  qpn=10 + qp, remote_addr=0x2000 + n * 4,
                                  rkey=RKEY, message_bytes=4, generation=n))
    for packet in packets:
        await pipe_put(tb.inputs[int(packet.lane)], tb.clock, packet)
    admitted = await tb.collect_admitted(len(packets))
    assert sorted(int(p.globalSeq) for p in admitted) == list(range(12))
    for packet in admitted:
        assert int(packet.qp) == int(packet.qpn) - 10
    for _ in packets:
        await pipe_get(tb.feedback, tb.clock, RxFeedback)
    for qp in range(4):
        assert int((await tb.progress(qp)).ackPsn) == 1002 + 100 * qp
    assert not int(await tb.fault())


@cocotb.test()
async def test_full_feedback_queue_stalls_atomic_commit_and_recovers(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 100)])
    collector = cocotb.start_soon(tb.collect_admitted(40))

    async def send_packets():
        for n in range(40):
            await pipe_put(tb.inputs[0], tb.clock,
                           parsed(0, 100 + n, OP_WRITE_ONLY, 1, remote_addr=0x2000 + n,
                                  rkey=RKEY, message_bytes=1, generation=n))

    sender = cocotb.start_soon(send_packets())

    async def wait_full():
        while int(await tb.next_seq()) != 32:
            await RisingEdge(tb.clock)

    await with_timeout(wait_full(), 20_000, "ns")
    for _ in range(128):
        await RisingEdge(tb.clock)
    assert int(await tb.next_seq()) == 32, "full feedback FIFO must prevent partial commit"
    assert int((await tb.progress(0)).ackPsn) == 131
    for _ in range(40):
        await pipe_get(tb.feedback, tb.clock, RxFeedback)
    await sender
    admitted = await collector
    assert [int(p.globalSeq) for p in admitted] == list(range(40))
    assert int((await tb.progress(0)).ackPsn) == 139
    assert not int(await tb.fault())


@cocotb.test()
async def test_split_address_borrow_carry_and_exclusive_limit(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    for size, should_pass in [(4, True), (5, False)]:
        dut.RST_N.value = 0
        for _ in range(4):
            await RisingEdge(tb.clock)
        dut.RST_N.value = 1
        for _ in range(4):
            await RisingEdge(tb.clock)
        cfg = RxQpConfig(valid=1, qpn=7, initialPsn=10, pmtu=0, rkey=RKEY,
                         virtualBase=0x1FFFFFFF0, physicalBase=(1 << 64) - 36,
                         regionBytes=64, remoteWrite=1)
        await tb.initialize([cfg])
        await pipe_put(tb.inputs[0], tb.clock,
                       parsed(0, 10, OP_WRITE_ONLY, size, remote_addr=0x200000010,
                              rkey=RKEY, message_bytes=size))
        if should_pass:
            packet = (await tb.collect_admitted(1))[0]
            assert int(packet.dmaAddr) == (1 << 64) - 4
            await pipe_get(tb.feedback, tb.clock, RxFeedback)
            assert int(await tb.next_seq()) == 1
        else:
            error = await pipe_get(tb.error, tb.clock, RxError)
            assert int(error.code) == 5
            await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
            assert int(await tb.next_seq()) == 0
            assert int(await tb.fault()) == 1


@cocotb.test()
async def test_unknown_and_nonunique_qpn_fail_without_commit(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    for configs in ([qp_config(8, 10)], [qp_config(7, 10), qp_config(7, 10)]):
        dut.RST_N.value = 0
        for _ in range(4):
            await RisingEdge(tb.clock)
        dut.RST_N.value = 1
        for _ in range(4):
            await RisingEdge(tb.clock)
        await tb.initialize(configs)
        packet = parsed(0, 10, OP_WRITE_ONLY, 4, remote_addr=0x2000,
                        rkey=RKEY, message_bytes=4)
        await pipe_put(tb.inputs[0], tb.clock, packet)
        error = await pipe_get(tb.error, tb.clock, RxError)
        release = await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
        assert int(error.code) == 2
        assert int(release.tag.pack()) == int(packet.payloadTag.pack())
        assert int(await tb.next_seq()) == 0
        assert int(await tb.fault()) == 1


@cocotb.test()
async def test_cycle_budget_and_reset_during_first_division(dut):
    from cocotb.utils import get_sim_time

    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7, 100)])
    for n, length in enumerate((4, 500)):
        packet = parsed(0, 100 + n, OP_WRITE_ONLY if n == 0 else OP_WRITE_FIRST,
                        min(228, length), remote_addr=0x2000,
                        rkey=RKEY, message_bytes=length)
        await pipe_put(tb.inputs[0], tb.clock, packet)
        start = get_sim_time(unit="ns")
        while int(await tb.next_seq()) != n + 1:
            await RisingEdge(tb.clock)
        cycles = int((get_sim_time(unit="ns") - start) / 2)
        dut._log.info("M6 length=%d 从输入接受到 commit：%d 拍（无反压）", length, cycles)
        assert cycles < 80
        await tb.collect_admitted(1)
        await pipe_get(tb.feedback, tb.clock, RxFeedback)
    # reset 在下一次 FIRST 的除法进行中发生，不能残留旧商/旧 snapshot 提交。
    dut.RST_N.value = 0
    for _ in range(4):
        await RisingEdge(tb.clock)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(tb.clock)
    await tb.initialize([qp_config(7, 300)])
    await pipe_put(tb.inputs[0], tb.clock,
                   parsed(0, 300, OP_WRITE_FIRST, 228, remote_addr=0x2000,
                          rkey=RKEY, message_bytes=(1 << 25) - 1))
    for _ in range(12):
        await RisingEdge(tb.clock)
    dut.RST_N.value = 0
    for _ in range(4):
        await RisingEdge(tb.clock)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(tb.clock)
    await tb.initialize([qp_config(7, 400)])
    await pipe_put(tb.inputs[0], tb.clock,
                   parsed(0, 400, OP_WRITE_ONLY, 4, remote_addr=0x2000,
                          rkey=RKEY, message_bytes=4))
    packet = (await tb.collect_admitted(1))[0]
    assert int(packet.globalSeq) == 0
    assert int(packet.psn) == 400
    assert not int(await tb.fault())


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_small_only_fastpath_range_checks_and_fallback(dut):
    tb = RqTB(dut)
    await reset_dut(dut)
    # Every case starts from the exact state required by the optimized path.
    cases = []
    for size in (1, 4, 31, 32, 228, 256, 511, 512):
        cases.extend(((size, 0x1000, 0x8000, size, True),
                      (size, 0x1000, (1 << 64) - size, size, True),
                      (size, 0x1001 if size == 1 else 0x1000,
                       (1 << 64) - size + (0 if size == 1 else 1), size, False),
                      (size, 0x1000, 0x8000, size - 1, False)))
    for size, address, physical, region, allowed in cases:
        dut.RST_N.value = 0
        for _ in range(4):
            await RisingEdge(tb.clock)
        dut.RST_N.value = 1
        for _ in range(4):
            await RisingEdge(tb.clock)
        cfg = RxQpConfig(valid=1, qpn=7, initialPsn=0xFFFFFF, pmtu=4,
                         rkey=RKEY, virtualBase=0x1000, physicalBase=physical,
                         regionBytes=region, remoteWrite=1)
        await tb.initialize([cfg])
        packet = parsed(0, 0xFFFFFF, OP_WRITE_ONLY, size,
                        remote_addr=address, rkey=RKEY, message_bytes=size)
        await pipe_put(tb.inputs[0], tb.clock, packet)
        if allowed:
            result = (await tb.collect_admitted(1))[0]
            assert int(result.dmaAddr) == physical
            assert int(result.payloadBytes) == size and int(result.messageComplete)
            assert int(result.ackPsnAfterMerge) == 0xFFFFFF and int(result.globalSeq) == 0
            await pipe_get(tb.feedback, tb.clock, RxFeedback)
            assert int(await tb.next_seq()) == 1 and not int(await tb.fault())
        else:
            error = await pipe_get(tb.error, tb.clock, RxError)
            assert int(error.code) == 5
            release = await pipe_get(tb.releases[0], tb.clock, RxBufferRelease)
            assert int(release.tag.pack()) == int(packet.payloadTag.pack())
            assert int(await tb.next_seq()) == 0 and int(await tb.fault())
    dut._log.info("M6_SMALL_FASTPATH_BOUNDARY_CASES=%d", len(cases))


@cocotb.test(timeout_time=200, timeout_unit="us")
async def test_independent_qp_pipeline_saturation_and_backpressure(dut):
    from cocotb.triggers import FallingEdge, ReadOnly
    tb = RqTB(dut)
    await reset_dut(dut)
    await tb.initialize([qp_config(7 + i, 100, pmtu=4) for i in range(4)])
    enqueued = [0] * 4
    received = [0] * 4
    sequences = set()
    feedback_count = 0
    commits = []
    total = 64
    for cycle in range(12000):
        await FallingEdge(tb.clock)
        ins, outs = [], []
        for lane in range(4):
            ip = f"lane{lane}PacketIn"
            op = f"lane{lane}AdmittedOut"
            put = enqueued[lane] < total and int(getattr(dut, f"RDY_{ip}_enq").value)
            getattr(dut, f"EN_{ip}_enq").value = int(put)
            if put:
                size = 64 if enqueued[lane] % 2 == 0 else 512
                packet = parsed(lane, 100 + enqueued[lane], OP_WRITE_ONLY, size,
                                qpn=7 + lane, remote_addr=0x2000 + enqueued[lane] * 512,
                                rkey=RKEY, message_bytes=size)
                getattr(dut, f"{ip}_enq_value").value = packet.pack()
            ins.append(put)
            take = cycle >= 500 and int(getattr(dut, f"RDY_{op}_deq").value)
            getattr(dut, f"EN_{op}_deq").value = int(take)
            outs.append(RxAdmittedPacket.unpack(int(getattr(dut, f"{op}_first").value)) if take else None)
        take_feedback = cycle >= 500 and int(dut.RDY_feedbackOut_deq.value)
        dut.EN_feedbackOut_deq.value = int(take_feedback)
        feedback = RxFeedback.unpack(int(dut.feedbackOut_first.value)) if take_feedback else None
        await RisingEdge(tb.clock)
        await ReadOnly()
        assert not int(dut.faulted.value)
        assert not int(dut.errorOut_notEmpty.value)
        if cycle == 499:
            assert sum(enqueued) < total * 4, "saturated queues failed to apply backpressure"
        for lane in range(4):
            enqueued[lane] += int(ins[lane])
            packet = outs[lane]
            if packet is not None:
                serial = received[lane]
                size = 64 if serial % 2 == 0 else 512
                assert (int(packet.qpn), int(packet.psn), int(packet.dmaAddr)) == (7 + lane, 100 + serial, 0x9000 + serial * 512)
                assert int(packet.payloadBytes) == size and int(packet.messageBytes) == size
                assert int(packet.first) and int(packet.last) and int(packet.messageComplete)
                assert int(packet.globalSeq) not in sequences
                sequences.add(int(packet.globalSeq))
                received[lane] += 1
                if sum(received) > 48:
                    commits.append(cycle)
        if feedback is not None:
            assert int(feedback.sackBitmap) == 0 and int(feedback.oooCount) == 0
            assert int(feedback.ackPsn) == int(feedback.triggerPsn)
            feedback_count += 1
        if sum(received) == total * 4 and feedback_count == total * 4:
            assert sequences == set(range(total * 4))
            assert int(dut.nextGlobalSeq.value) == total * 4
            break
    else:
        assert False, (enqueued, received, feedback_count)
    await FallingEdge(tb.clock)
    for lane in range(4):
        getattr(dut, f"EN_lane{lane}PacketIn_enq").value = 0
        getattr(dut, f"EN_lane{lane}AdmittedOut_deq").value = 0
    dut.EN_feedbackOut_deq.value = 0
    average = (commits[-1] - commits[0]) / (len(commits) - 1)
    dut._log.info("M6_PIPELINED_ADMIT_AVERAGE_II=%.4f", average)
    assert average <= 4.0, average
