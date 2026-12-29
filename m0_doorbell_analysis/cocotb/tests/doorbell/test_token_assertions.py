import os

import cocotb
from cocotb.triggers import RisingEdge

from bfm.tx import TB, configure_basic
from model.tx import GdrpDoorbellWrite, TxReferenceModel, make_token

DOORBELL_BAR_OFFSET = 0x1000


@cocotb.test(timeout_time=100_000, timeout_unit="ns")
async def invalid_token_flags_or_opcode_triggers_assert(dut):
    case = os.environ["M0_DOORBELL_NEGATIVE_CASE"]
    tb = TB(dut)
    await tb.reset()
    model = TxReferenceModel()
    await configure_basic(tb, model, max_len=4096)
    token = make_token(slot_id=0, length=64, debug_seq=0)
    if case == "nonzero_flags":
        token |= 1
    elif case == "nonzero_opcode":
        token |= 1 << 58
    else:
        raise RuntimeError(f"unknown token negative case: {case}")
    await tb.submission.enq(GdrpDoorbellWrite(
        barOffset=DOORBELL_BAR_OFFSET, token=token,
        storeBytes=8, byteEnable=0xFF).pack())
    for _ in range(30):
        await RisingEdge(tb.clock)
    raise AssertionError(f"M0_DOORBELL_ASSERTION_DID_NOT_FIRE_{case}")
