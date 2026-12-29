import cocotb
from cocotb.triggers import RisingEdge

from bfm.tx import configure_basic, pipe_get
from model.tx import (
    DecodedGdrpSubmission, MrCfgReq, MrEntry, ParsedTxRequest, PayloadSlot,
    QpCfgReq, QpEntry, SlotCfgReq, TxReferenceModel, make_token,
)
from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut
from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut


async def _wait(clock, cycles):
    for _ in range(cycles):
        await RisingEdge(clock)


@cocotb.test(timeout_time=500_000, timeout_unit="ns")
async def delayed_mr_response_preserves_profile_snapshot(dut):
    class ProfileTB:
        def __init__(self, dut):
            self.clock = dut.CLK
            self.submission = PipeIn(dut, "submissionPipeIn", self.clock)
            self.slot_cfg_req = PipeIn(dut, "slotCfgReqPipeIn", self.clock)
            self.slot_cfg_resp = PipeOut(dut, "slotCfgRespPipeOut", self.clock)
            self.qp_cfg_req = PipeIn(dut, "qpCfgReqPipeIn", self.clock)
            self.qp_cfg_resp = PipeOut(dut, "qpCfgRespPipeOut", self.clock)
            self.mr_cfg_req = PipeIn(dut, "mrCfgReqPipeIn", self.clock)
            self.mr_cfg_resp = PipeOut(dut, "mrCfgRespPipeOut", self.clock)
            self.parsed = PipeOut(dut, "parsedPipeOut", self.clock)
            self.set_profile = ActionMethod(dut, "configureProfile", self.clock)
            self.hold_mr = ActionMethod(dut, "holdMr", self.clock)

        async def reset(self):
            import cocotb
            from cocotb.clock import Clock
            from cocotb.triggers import RisingEdge
            cocotb.start_soon(Clock(self.clock, 2, unit="ns").start())
            dut.RST_N.value = 0
            for _ in range(4):
                await RisingEdge(self.clock)
            dut.RST_N.value = 1
            for _ in range(4):
                await RisingEdge(self.clock)

    tb = ProfileTB(dut)
    await tb.reset()
    model = TxReferenceModel()
    await tb.hold_mr(value=True)
    async def cfg(req, resp, packed):
        await req.enq(packed)
        await pipe_get(resp, tb.clock)
    await cfg(tb.slot_cfg_req, tb.slot_cfg_resp, SlotCfgReq(index=0, entry=PayloadSlot(
        valid=1, allowWriteRelaxed=1, localLkey=7 << 13, localOffset=0,
        remoteBase=0x200000000000, maxLen=8192, remoteKey=0x55667788)).pack())
    await cfg(tb.qp_cfg_req, tb.qp_cfg_resp, QpCfgReq(index=0, entry=QpEntry(valid=1, pmtu=0, initialPsn=0)).pack())
    await cfg(tb.mr_cfg_req, tb.mr_cfg_resp, MrCfgReq(index=0, entry=MrEntry(
        valid=1, keyPart=7, allowLocalRead=1, baseVa=0x10000000,
        length=8192, pgtOffset=0, pageShift=12)).pack())

    for first_profile, second_profile in ((False, True), (True, False)):
        await tb.set_profile(value=first_profile)
        first = DecodedGdrpSubmission(
            qpn=0, token=make_token(slot_id=0, length=300, debug_seq=1)
        )
        await tb.submission.enq(first.pack())
        for _ in range(100):
            if int(dut.mrPending.value):
                break
            await RisingEdge(tb.clock)
        assert int(dut.mrPending.value) == 1, "MR response was not held"
        await tb.set_profile(value=second_profile)
        await _wait(tb.clock, 8)
        await tb.hold_mr(value=False)
        parsed = ParsedTxRequest.unpack(await pipe_get(tb.parsed, tb.clock))
        assert int(parsed.mrcProfile) == int(first_profile)
        expected_psn_count = 2 if first_profile else 2  # 300 B differs: 2 MRC, 2 legacy
        assert int(parsed.psnCount) == expected_psn_count

        # The next request must use the new profile. 4096 B gives 16 MRC
        # packets versus 17 legacy packets at PMTU 256.
        await tb.hold_mr(value=True)
        await tb.set_profile(value=second_profile)
        second = DecodedGdrpSubmission(
            qpn=0, token=make_token(slot_id=0, length=4096, debug_seq=2)
        )
        await tb.submission.enq(second.pack())
        for _ in range(100):
            if int(dut.mrPending.value):
                break
            await RisingEdge(tb.clock)
        assert int(dut.mrPending.value) == 1
        await tb.hold_mr(value=False)
        parsed = ParsedTxRequest.unpack(await pipe_get(tb.parsed, tb.clock))
        assert int(parsed.mrcProfile) == int(second_profile)
        assert int(parsed.psnCount) == (16 if second_profile else 17)
