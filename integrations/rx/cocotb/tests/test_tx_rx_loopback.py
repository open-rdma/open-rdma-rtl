from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge, with_timeout

from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut
from openrdma_flow_tb.rx.bfm.common import assert_pipe_empty, pipe_get, pipe_put, reset_dut
from openrdma_flow_tb.tx.model.m2 import (
    MessageContext,
    MessagePayloadBeat,
    WIRE_LEGACY_PRIVATE,
    WIRE_MRC_IPV4_ECMP_NO_ICRC,
)
from openrdma_flow_tb.tx.model.m3 import (
    CfgResp,
    EthPacket,
    MacIpConfig,
    MrcSourceProfileConfig,
    MrcEvEntryConfig,
    MrcPathTableEntry,
    MrcPortStatusUpdate,
    MrcTxCfgReq,
    TxCommit,
    TxEgressEvent,
)
from openrdma_flow_tb.tx.bfm.m3 import pipe_get as m3_pipe_get
from openrdma_flow_tb.rx.model.types import (
    RxCompletion,
    RxDmaCompletion,
    RxDmaPayloadBeat,
    RxDmaWriteRequest,
    RxError,
    RxFeedback,
    RxNetworkConfig,
    RxQpConfig,
    RxWireBeat,
)


RKEY = 0x12345678


class LoopbackTB:
    def __init__(self, dut) -> None:
        self.dut = dut
        self.clock = dut.CLK
        self.tx_context = PipeIn(dut, "txContextIn", self.clock)
        self.tx_payload = PipeIn(dut, "txPayloadIn", self.clock)
        self.tx_config = PipeIn(dut, "txConfigIn", self.clock)
        self.tx_config_out = PipeOut(dut, "txConfigOut", self.clock)
        self.tx_channels = [PipeOut(dut, f"txChannel{i}", self.clock) for i in range(4)]
        self.tx_commit = PipeOut(dut, "txCommit", self.clock)
        self.tx_source_route = PipeIn(dut, "txSourceRouteConfigIn", self.clock)
        self.tx_egress = PipeOut(dut, "txEgress", self.clock)
        self.configure_epoch = ActionMethod(dut, "configureEpoch", self.clock)
        self.configure_network = ActionMethod(dut, "configureNetwork", self.clock)
        self.configure_qp = ActionMethod(dut, "configureQp0", self.clock)
        self.start_rx = ActionMethod(dut, "startRx", self.clock)
        self.rx_lanes = [PipeIn(dut, f"rxLane{i}", self.clock) for i in range(4)]
        self.requests = [PipeOut(dut, f"dmaRequest{i}", self.clock) for i in range(4)]
        self.payloads = [PipeOut(dut, f"dmaPayload{i}", self.clock) for i in range(4)]
        self.completions = [PipeIn(dut, f"dmaCompletion{i}", self.clock) for i in range(4)]
        self.feedback = PipeOut(dut, "feedback", self.clock)
        self.cqe = PipeOut(dut, "completion", self.clock)
        self.errors = PipeOut(dut, "errors", self.clock)
        self.mrc_config = PipeIn(dut, "txEvEntryConfigIn", self.clock)
        self.path_config = PipeIn(dut, "txPathTableConfigIn", self.clock)
        self.port_status = PipeIn(dut, "txPortStatusIn", self.clock)

    async def initialize(self, *, mrc: bool = False) -> None:
        await self.configure_epoch(value=1)
        tx_cfg = MrcTxCfgReq(
            cfg=MacIpConfig(
                srcMac=0x66778899AABB,
                dstMac=0x112233445566,
                srcIp=0x0A000001,
                dstIp=0x0A000002,
            ),
            channelEnable=0xF,
            maxHighBurst=4,
        )
        await pipe_put(self.tx_config, self.clock, tx_cfg)
        response = await pipe_get(self.tx_config_out, self.clock, CfgResp)
        assert int(response.success) == 1
        await pipe_put(
            self.tx_source_route,
            self.clock,
            MrcSourceProfileConfig(
                mrcMask=0xF if mrc else 0,
                firstProfileId=0,
                retryProfileId=0,
                orderedProfileId=0,
                controlProfileId=0,
            ),
        )
        if mrc:
            for index in range(3):
                await pipe_put(self.mrc_config, self.clock, MrcEvEntryConfig(
                    profileId=0, entryIndex=index, valid=1, adminEnable=1,
                    entropy=0x7100 + index, channel=0, pathId=index).pack())
                await pipe_put(self.path_config, self.clock, MrcPathTableEntry(
                    pathId=index, outerDstIp=0x0A640001 + index,
                    localPort=index, channel=0, valid=1, adminEnable=1).pack())
            await pipe_put(self.port_status, self.clock, MrcPortStatusUpdate(
                localReachable=0xF, peerReachable=0xF).pack())
            for _ in range(16):
                await RisingEdge(self.clock)
        await self.configure_network(
            cfg=RxNetworkConfig(
                localMac=0x112233445566,
                localIp=0x0A000002,
                peerMac=0x66778899AABB,
                peerIp=0x0A000001,
            ).pack()
        )
        await self.configure_qp(
            cfg=RxQpConfig(
                valid=1,
                qpn=7,
                initialPsn=0xFFFFFE,
                pmtu=0,
                rkey=RKEY,
                virtualBase=0x1000,
                physicalBase=0x8000,
                regionBytes=0x10000,
                remoteWrite=1,
            ).pack()
        )
        await self.start_rx()

    async def collect_tx_events(self, pipe, struct_type, count: int):
        return [await pipe_get(pipe, self.clock, struct_type) for _ in range(count)]

    async def capture_frame(self, channel: int) -> tuple[int, bytes]:
        data = bytearray()
        psn = None
        while True:
            beat = await pipe_get(self.tx_channels[channel], self.clock, EthPacket)
            valid = int(beat.be).bit_count()
            assert int(beat.be) == (1 << valid) - 1
            if psn is None:
                assert int(beat.sof) == 1
                psn = int(beat.psn)
            data += int(beat.data).to_bytes(32, "little")[:valid]
            if int(beat.eof):
                return psn, bytes(data)

    async def collect_tx_frames(self, lane: int, count: int):
        result = []
        for _ in range(count):
            psn, frame = await self.capture_frame(lane)
            result.append((psn, frame))
        return result

    async def send_frame(self, lane: int, frame: bytes) -> None:
        for offset in range(0, len(frame), 32):
            chunk = frame[offset : offset + 32]
            await pipe_put(
                self.rx_lanes[lane],
                self.clock,
                RxWireBeat(
                    data=int.from_bytes(chunk.ljust(32, b"\x00"), "little"),
                    be=(1 << len(chunk)) - 1,
                    sof=int(offset == 0),
                    eof=int(offset + len(chunk) == len(frame)),
                ),
            )

    async def collect_dma(self, lane: int):
        request = await pipe_get(self.requests[lane], self.clock, RxDmaWriteRequest)
        data = bytearray()
        while len(data) < int(request.bytes):
            beat = await pipe_get(self.payloads[lane], self.clock, RxDmaPayloadBeat)
            assert int(beat.epoch) == int(request.epoch)
            valid = int(beat.be).bit_count()
            data += int(beat.data).to_bytes(32, "little")[:valid]
        return request, bytes(data)


@cocotb.test()
async def test_actual_m2_m3_frames_reorder_through_rx_to_gpu_model(dut):
    tb = LoopbackTB(dut)
    await reset_dut(dut)
    await tb.initialize()
    payload = bytes((index * 19 + 7) & 0xFF for index in range(500))
    context = MessageContext(
        requestId=1,
        qpn=99,
        destQpn=7,
        slotId=0,
        debugSeq=0,
        pmtu=0,
        startPsn=0xFFFFFE,
        psnCount=3,
        remoteAddr=0x2000,
        remoteKey=RKEY,
        len=len(payload),
        wireProfile=WIRE_LEGACY_PRIVATE,
        evProfileId=0,
        mrcMsn=0,
        mrcMsnValid=0,
    )
    commit_task = cocotb.start_soon(tb.collect_tx_events(tb.tx_commit, TxCommit, 3))
    egress_task = cocotb.start_soon(
        tb.collect_tx_events(tb.tx_egress, TxEgressEvent, 3)
    )
    capture_tasks = [cocotb.start_soon(tb.capture_frame(i)) for i in range(3)]
    await pipe_put(tb.tx_context, tb.clock, context)
    for offset in range(0, len(payload), 128):
        chunk = payload[offset : offset + 128]
        await pipe_put(
            tb.tx_payload,
            tb.clock,
            MessagePayloadBeat(
                requestId=1,
                messageOffset=offset,
                data=int.from_bytes(chunk.ljust(128, b"\x00"), "little"),
                keep=(1 << len(chunk)) - 1,
                messageSop=int(offset == 0),
                messageEop=int(offset + len(chunk) == len(payload)),
            ),
        )
    captured = [await task for task in capture_tasks]
    assert [psn for psn, _ in captured] == [0xFFFFFE, 0xFFFFFF, 0]
    assert [len(frame) for _, frame in captured] == [298, 298, 82]

    expected_psns = [0xFFFFFE, 0xFFFFFF, 0]
    commits = sorted(await commit_task, key=lambda event: int(event.packetIndex))
    egress_events = sorted(await egress_task, key=lambda event: int(event.packetIndex))
    assert [int(event.requestId) for event in commits] == [1, 1, 1]
    assert [int(event.psn) for event in commits] == expected_psns
    assert [int(event.channel) for event in commits] == [0, 1, 2]
    assert [int(event.requestId) for event in egress_events] == [1, 1, 1]
    assert [int(event.psn) for event in egress_events] == expected_psns
    assert [int(event.channel) for event in egress_events] == [0, 1, 2]
    assert [int(event.evValid) for event in egress_events] == [0, 0, 0]

    # Reinject only actual wire fields, in reverse PSN order and on new lanes.
    dma_tasks = [cocotb.start_soon(tb.collect_dma(lane)) for lane in range(3)]
    await tb.send_frame(2, captured[2][1])
    await tb.send_frame(1, captured[1][1])
    await tb.send_frame(0, captured[0][1])
    feedback = [await pipe_get(tb.feedback, tb.clock, RxFeedback) for _ in range(3)]
    assert int(feedback[-1].ackPsn) == 0
    dma_packets = [await task for task in dma_tasks]
    dma_packets.sort(key=lambda item: int(item[0].addr))
    rebuilt = b"".join(data for _, data in dma_packets)
    assert rebuilt == payload
    assert [int(request.addr) for request, _ in dma_packets] == [
        0x9000,
        0x9000 + 228,
        0x9000 + 472,
    ]

    by_seq = {int(request.globalSeq): request for request, _ in dma_packets}
    for seq in sorted(by_seq, reverse=True):
        request = by_seq[seq]
        await pipe_put(
            tb.completions[int(request.lane)],
            tb.clock,
            RxDmaCompletion(
                globalSeq=seq,
                epoch=int(request.epoch),
                lane=int(request.lane),
                success=1,
            ),
        )
    cqe = await pipe_get(tb.cqe, tb.clock, RxCompletion)
    assert (int(cqe.qpn), int(cqe.lastPsn), int(cqe.bytes)) == (7, 0, 500)
    await assert_pipe_empty(tb.errors, tb.clock)


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def test_actual_mrc_m2_m3_frames_reorder_through_m4_m8_to_cqe(dut):
    """Local experimental MRC data plane only; not standard MRC interoperability."""
    tb = LoopbackTB(dut)
    await reset_dut(dut)
    await tb.initialize(mrc=True)
    payload = bytes((index * 23 + 5) & 0xFF for index in range(513))
    context = MessageContext(
        requestId=2,
        qpn=99,
        destQpn=7,
        slotId=0,
        debugSeq=0,
        pmtu=0,
        startPsn=0xFFFFFE,
        psnCount=3,
        remoteAddr=0x2000,
        remoteKey=RKEY,
        len=len(payload),
        wireProfile=WIRE_MRC_IPV4_ECMP_NO_ICRC,
        evProfileId=0,
        mrcMsn=0x1234,
        mrcMsnValid=1,
    )
    commit_task = cocotb.start_soon(tb.collect_tx_events(tb.tx_commit, TxCommit, 3))
    egress_task = cocotb.start_soon(tb.collect_tx_events(tb.tx_egress, TxEgressEvent, 3))
    capture_task = cocotb.start_soon(tb.collect_tx_frames(0, 3))
    await pipe_put(tb.tx_context, tb.clock, context)
    for offset in range(0, len(payload), 128):
        chunk = payload[offset : offset + 128]
        await pipe_put(
            tb.tx_payload,
            tb.clock,
            MessagePayloadBeat(
                requestId=2,
                messageOffset=offset,
                data=int.from_bytes(chunk.ljust(128, b"\x00"), "little"),
                keep=(1 << len(chunk)) - 1,
                messageSop=int(offset == 0),
                messageEop=int(offset + len(chunk) == len(payload)),
            ),
        )
    captured = await capture_task
    commits = sorted(await commit_task, key=lambda event: int(event.packetIndex))
    egress_events = sorted(await egress_task, key=lambda event: int(event.packetIndex))
    assert [len(frame) for _, frame in captured] == [330, 330, 78]
    # All three packets share physical channel 0 but traverse distinct EV paths.
    # Frame lengths are Ethernet(14)+IPv4(20)+UDP(8)+BTH(12)+METH(4)+RETH(16)
    # plus payload and experimental 0..3-byte BTH pad: [256,256,1] -> [330,330,78].
    assert [int(event.psn) for event in commits] == [0xFFFFFE, 0xFFFFFF, 0]
    assert [int(event.channel) for event in commits] == [0, 0, 0]
    assert [frame[42] for _, frame in captured] == [0xC6, 0xC7, 0xC8]
    assert all(frame[54:58] == b"\x00\x00\x12\x34" for _, frame in captured)
    assert [frame[58:66] for _, frame in captured] == [
        (0x2000 + offset).to_bytes(8, "big") for offset in (0, 256, 512)]
    assert all(frame[66:70] == RKEY.to_bytes(4, "big") for _, frame in captured)
    assert all(frame[70:74] == (513).to_bytes(4, "big") for _, frame in captured)
    assert [int(event.evValid) for event in egress_events] == [1, 1, 1]
    assert [int(event.evIndex) for event in egress_events] == [0, 1, 2]
    assert [int.from_bytes(frame[34:36], "big") for _, frame in captured] == [
        0x7100, 0x7101, 0x7102]
    assert [int.from_bytes(frame[36:38], "big") for _, frame in captured] == [
        0x12B7, 0x12B7, 0x12B7]

    dma_tasks = [cocotb.start_soon(tb.collect_dma(lane)) for lane in range(3)]
    await tb.send_frame(2, captured[2][1])
    await tb.send_frame(1, captured[1][1])
    await tb.send_frame(0, captured[0][1])
    feedback = [await pipe_get(tb.feedback, tb.clock, RxFeedback) for _ in range(3)]
    assert int(feedback[-1].ackPsn) == 0
    dma_packets = [await task for task in dma_tasks]
    assert [int(request.lane) for request, _ in dma_packets] == [0, 1, 2]
    assert [int(request.psn) for request, _ in dma_packets] == [0xFFFFFE, 0xFFFFFF, 0]
    assert [len(data) for _, data in dma_packets] == [256, 256, 1]
    dma_packets.sort(key=lambda item: int(item[0].addr))
    assert b"".join(data for _, data in dma_packets) == payload
    assert [int(request.addr) for request, _ in dma_packets] == [0x9000, 0x9100, 0x9200]
    by_seq = {int(request.globalSeq): request for request, _ in dma_packets}
    for seq in sorted(by_seq, reverse=True):
        request = by_seq[seq]
        await pipe_put(
            tb.completions[int(request.lane)],
            tb.clock,
            RxDmaCompletion(globalSeq=seq, epoch=int(request.epoch),
                            lane=int(request.lane), success=1),
        )
    cqe = await pipe_get(tb.cqe, tb.clock, RxCompletion)
    assert (int(cqe.qpn), int(cqe.lastPsn), int(cqe.bytes), int(cqe.success)) == (7, 0, 513, 1)
    await assert_pipe_empty(tb.errors, tb.clock)
