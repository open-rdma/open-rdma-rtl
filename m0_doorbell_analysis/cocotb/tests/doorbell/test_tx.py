import cocotb
from cocotb.triggers import RisingEdge

from bfm.tx import TB, configure_basic, pipe_get
from model.tx import (
    DecodedGdrpSubmission,
    GdrpDoorbellWrite,
    TxReferenceModel,
    TxScoreboard,
    make_token,
)

DOORBELL_BAR_OFFSET = 0x1000


@cocotb.test(timeout_time=100_000, timeout_unit="ns")
async def raw_doorbell_matches_decoded_m0_behavior(dut):
    tb = TB(dut)
    await tb.reset()
    model = TxReferenceModel()
    await configure_basic(tb, model, max_len=4096)

    token = make_token(slot_id=0, length=1500, debug_seq=0xA)
    expected = model.submit(DecodedGdrpSubmission(qpn=0, token=token))
    write = GdrpDoorbellWrite(
        barOffset=DOORBELL_BAR_OFFSET,
        token=token,
        storeBytes=8,
        byteEnable=0xFF,
    )
    await tb.submission.enq(write.pack())

    for index, expected_request in enumerate(expected):
        TxScoreboard.compare(
            expected_request,
            await pipe_get(tb.dma, tb.clock),
            event=f"raw-doorbell[{index}]",
        )

    for _ in range(16):
        await RisingEdge(tb.clock)
        assert not await tb.dma.not_empty(), "trailing DMA request"


@cocotb.test(timeout_time=2_000_000, timeout_unit="ns")
async def all_qps_pmtus_and_backpressure_match_model(dut):
    import random
    from bfm.tx import configure
    from model.tx import QpCfgReq, QpEntry

    tb = TB(dut)
    await tb.reset()
    rng = random.Random(450)
    model = TxReferenceModel()
    for pmtu in range(5):
        await configure_basic(tb, model, max_len=16384, mr_length=16384, pmtu=pmtu)
        for qpn in range(1, 4):
            entry = QpEntry(valid=1, pmtu=pmtu, initialPsn=0xFFFFFE - qpn)
            await configure(tb.qp_cfg_req, tb.qp_cfg_resp,
                            QpCfgReq(index=qpn, entry=entry).pack(), tb.clock)
            model.configure_qp(qpn, entry)
        lengths = [1, 228, 229, 244, 245, 1023, 1024, 1025, 4095, 4096, 4097, 16384]
        lengths += [rng.randrange(1, 16385) for _ in range(20)]
        writes = []
        expected = []
        for i, length in enumerate(lengths):
            qpn = i % 4
            token = make_token(slot_id=0, length=length, debug_seq=i & 15)
            expected.extend(model.submit(DecodedGdrpSubmission(qpn=qpn, token=token)))
            writes.append(GdrpDoorbellWrite(barOffset=DOORBELL_BAR_OFFSET + qpn * 8,
                                           token=token, storeBytes=8, byteEnable=0xFF))

        async def produce():
            for write in writes:
                await tb.submission.enq(write.pack())

        producer = cocotb.start_soon(produce())
        while not await tb.dma.not_empty():
            await RisingEdge(tb.clock)
        held = await tb.dma.first()
        for _ in range(40):
            await RisingEdge(tb.clock)
            assert await tb.dma.not_empty()
            assert await tb.dma.first() == held
        for i, request in enumerate(expected):
            if rng.randrange(5) == 0:
                for _ in range(rng.randrange(1, 8)):
                    await RisingEdge(tb.clock)
            TxScoreboard.compare(request, await pipe_get(tb.dma, tb.clock),
                                 event=f"pmtu={pmtu}/chunk={i}")
        await producer
        for _ in range(20):
            await RisingEdge(tb.clock)
            assert not await tb.dma.not_empty(), "unexpected trailing request"
