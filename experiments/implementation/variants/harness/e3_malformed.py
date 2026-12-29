"""Expected-fatal E3 raw-doorbell fail-stop tests.

The invalid input must trigger the production decoder dynamicAssert; this test
never treats simulator exit status alone as success. Run the positive tests
separately and require a failure message containing the selected sentinel.
"""
from __future__ import annotations
import os
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge
from openrdma_flow_tb.cocotb_bsv import PipeIn
from m0_chain_model import GdrpDoorbellWrite

BASE = 0x1000
CASES = {
    "bad_address": {"barOffset": BASE - 8},
    "unaligned_address": {"barOffset": BASE + 1},
    "store_size_4": {"storeBytes": 4},
    "partial_low": {"byteEnable": 0x0F},
    "bad_token_flags": {"token": 1},
    "bad_slot": {"token": 16 << 40},
}


@cocotb.test(timeout_time=10_000, timeout_unit="ns")
async def malformed_doorbell_fail_stop(dut):
    dut.CLK.value = 0
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    dut.RST_N.value = 0
    for _ in range(4):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(dut.CLK)
    pipe = PipeIn(dut, "submissionPipeIn", dut.CLK)
    case = os.environ.get("E3_MALFORMED_CASE", "bad_address")
    fields = {"barOffset": BASE, "token": 0, "storeBytes": 8, "byteEnable": 0xFF}
    fields.update(CASES[case])
    await pipe.enq(GdrpDoorbellWrite(**fields).pack())
    for _ in range(40):
        await RisingEdge(dut.CLK)
    raise AssertionError(f"E3_ASSERTION_DID_NOT_FIRE_{case}")
