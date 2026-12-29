import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge
from openrdma_flow_tb.cocotb_bsv import PipeIn, PipeOut
from bfm.tx import pipe_get, configure
from model.tx import QpCfgReq, QpEntry


@cocotb.test(timeout_time=100_000, timeout_unit="ns")
async def qp_reconfiguration_waits_for_stalled_reservations(dut):
    cocotb.start_soon(Clock(dut.CLK, 2, unit="ns").start())
    dut.RST_N.value = 0
    req = PipeIn(dut, "reserve_request", dut.CLK)
    resp = PipeOut(dut, "reserve_response", dut.CLK)
    cfg_req = PipeIn(dut, "cfg_request", dut.CLK)
    cfg_resp = PipeOut(dut, "cfg_response", dut.CLK)
    for _ in range(4):
        await RisingEdge(dut.CLK)
    dut.RST_N.value = 1
    for _ in range(4):
        await RisingEdge(dut.CLK)
    await configure(cfg_req, cfg_resp,
                    QpCfgReq(index=0, entry=QpEntry(valid=1, pmtu=0, initialPsn=0xFFFFF8)).pack(), dut.CLK)
    for _ in range(4):
        await req.enq(1024 << 1)
    for _ in range(16):
        await RisingEdge(dut.CLK)
    await cfg_req.enq(QpCfgReq(index=0, entry=QpEntry(valid=1, pmtu=4, initialPsn=123)).pack())
    for _ in range(100):
        await RisingEdge(dut.CLK)
        assert not await cfg_resp.not_empty(), "config overtook blocked reservations"
    psn = 0xFFFFF8
    for _ in range(4):
        actual = await pipe_get(resp, dut.CLK)
        expected = (psn << 18) | 5
        assert actual == expected, f"expected={expected:x}, actual={actual:x}"
        psn = (psn + 5) & 0xFFFFFF
    assert await pipe_get(cfg_resp, dut.CLK) == 1
    await req.enq(1024)
    expected = (4 << 42) | (123 << 18) | 1
    assert await pipe_get(resp, dut.CLK) == expected
