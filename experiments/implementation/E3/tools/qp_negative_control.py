"""Expected-failure QP address-range control on the real M0-M3 top."""
import os
import cocotb
from cocotb.triggers import RisingEdge
from m0_chain_bfm import M0ChainTB
from m0_chain_model import GdrpDoorbellWrite, make_token, QpCfgReq, QpEntry


@cocotb.test(timeout_time=100_000, timeout_unit="ns")
async def invalid_qp_address_rejected(dut):
    n = int(os.environ["E3_QP_COUNT"])
    tb = M0ChainTB(dut, doorbell_bar_offset=0x1000)
    await tb.reset()
    case = os.environ.get("E3_QP_NEGATIVE_CASE", "upper_address")
    if case == "config":
        assert n < 4
        await tb.qp_cfg_req.enq(QpCfgReq(index=n, entry=QpEntry(valid=1, pmtu=0, initialPsn=0)).pack())
    else:
        address = 0x1000 + n * 8 if case == "upper_address" else 0xFF8
        await tb.submission.enq(GdrpDoorbellWrite(
            barOffset=address, token=make_token(slot_id=0, length=64, debug_seq=0),
            storeBytes=8, byteEnable=0xFF).pack())
    for _ in range(100):
        await RisingEdge(tb.clock)
    raise AssertionError("expected invalid QP address assertion did not fire")
