"""V0 downstream WQE -> unchanged M0/M1/M2/M3 differential evidence.

The production M0 chain scenario is reused unchanged. Its compact-token producer
is adapted to submit already-resolved WQE addresses, and a frozen first-party WQE
model supplies the exact expected TxDmaReadRequest sequence. No expectations are
read from the DUT. This is not cycle equivalence or compact-path equivalence.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge, FallingEdge

from m0_chain_bfm import M0ChainTB, M0Submission, run_m0_chain_scenario
from model_wqe import RequestSpec, pack_wqe, dma_chunks
from m0_chain_model import TxDmaReadRequest
from openrdma_flow_tb.tx.model.m3 import MacIpConfig

OUT = Path(os.environ.get("E3_EVIDENCE_DIR", "."))
CFG = MacIpConfig(srcMac=0x020000000001, dstMac=0x020000000002,
                  srcIp=0x0A000001, dstIp=0x0A000002)
WQE_BASE = 0x400000000


class V0ChainTB(M0ChainTB):
    def __init__(self, dut):
        self.dut = dut
        self.clock = dut.CLK
        self.resetn = dut.RST_N
        self.doorbell_bar_offset = None
        self.specs = []
        self.next_address_index = 0
        from openrdma_flow_tb.cocotb_bsv import PipeIn, PipeOut
        self.submission = _WqeAddressStream(self)
        self.dma_request = PipeOut(dut, "dmaReadReqPipeOut", self.clock)
        self.completion = PipeIn(dut, "dmaCompletionPipeIn", self.clock)
        self.channels = [PipeOut(dut, f"channel{i}PipeOut", self.clock) for i in range(4)]
        self.commits = PipeOut(dut, "txCommitPipeOut", self.clock)
        self.egress = PipeOut(dut, "txEgressPipeOut", self.clock)
        self.done = PipeOut(dut, "dmaMessageDonePipeOut", self.clock)
        self.config = PipeIn(dut, "configPipeIn", self.clock)
        self.config_response = PipeOut(dut, "configRespPipeOut", self.clock)

    async def submit_address(self, address):
        await self.submission.enq(address)

    async def reset(self):
        await M0ChainTB.reset(self)


class _WqeAddressStream:
    def __init__(self, tb):
        self.tb = tb

    async def enq(self, token):
        from openrdma_flow_tb.cocotb_bsv import PipeIn
        pipe = PipeIn(self.tb.dut, "wqeAddressIn", self.tb.clock)
        index = self.tb.next_address_index
        assert 0 <= index < len(self.tb.specs)
        await pipe.enq(WQE_BASE + index * 128)
        self.tb.next_address_index += 1


class FrozenWqeModel:
    def __init__(self, specs):
        self.specs = specs
        self.cursor = 0
        self.mrc_profile = False

    def submit(self, qpn, token):
        assert qpn == self.specs[self.cursor].qpn
        assert ((token >> 40) & 0x3FFFF) == self.specs[self.cursor].slot_id
        spec = self.specs[self.cursor]
        self.cursor += 1
        return [TxDmaReadRequest(
            requestId=spec.request_id, qpn=spec.qpn, slotId=spec.slot_id,
            debugSeq=spec.debug_seq, pmtu=spec.pmtu, startPsn=spec.start_psn,
            psnCount=spec.psn_count, messageLength=spec.payload_length,
            mrcProfile=0, dmaSeq=c["dma_seq"], physicalAddr=c["physical_addr"],
            remoteAddr=c["remote_addr"], len=c["length"], remoteKey=spec.remote_key,
            isFirst=c["is_first"], isLast=c["is_last"],
        ) for c in dma_chunks(spec)]


async def wqe_memory_server(specs, rng):
    current = None
    next_index = 0
    delay = 0
    while True:
        await FallingEdge(cocotb.top.CLK)
        if current is None and int(cocotb.top.wqeReadReqOut_notEmpty.value):
            await RisingEdge(cocotb.top.CLK)
            if not int(cocotb.top.wqeReadReqOut_notEmpty.value):
                await FallingEdge(cocotb.top.CLK)
                continue
            address = int(cocotb.top.wqeReadReqOut_first.value)
            offset = address - WQE_BASE
            assert offset >= 0
            wqe_index, within_wqe = divmod(offset, 128)
            assert 0 <= wqe_index < len(specs)
            raw = pack_wqe(specs[wqe_index])
            word = within_wqe // 8
            assert within_wqe % 8 == 0 and word < 16
            from test_v0 import E3V0ReadResp
            current = E3V0ReadResp(
                data=int.from_bytes(raw[word * 8:word * 8 + 8], "little"),
                index=next_index,
            )
            cocotb.top.EN_wqeReadReqOut_deq.value = 1
            await RisingEdge(cocotb.top.CLK)
            cocotb.top.EN_wqeReadReqOut_deq.value = 0
            next_index = (next_index + 1) % 16
            delay = rng.randrange(0, 3)
        if current is not None:
            if delay:
                delay -= 1
                continue
            if not int(cocotb.top.RDY_wqeReadRespIn_enq.value):
                continue
            await FallingEdge(cocotb.top.CLK)
            if not int(cocotb.top.RDY_wqeReadRespIn_enq.value):
                await RisingEdge(cocotb.top.CLK)
                await FallingEdge(cocotb.top.CLK)
            cocotb.top.wqeReadRespIn_enq_value.value = (
                int(current.data) | (int(current.index) << 64)
            )
            cocotb.top.EN_wqeReadRespIn_enq.value = 1
            await RisingEdge(cocotb.top.CLK)
            cocotb.top.EN_wqeReadRespIn_enq.value = 0
            current = None
            await RisingEdge(cocotb.top.CLK)


@cocotb.test(timeout_time=int(os.environ.get("E3_V0_DOWNSTREAM_TIMEOUT_NS", "10000000")), timeout_unit="ns")
async def v0_downstream_differential(dut):
    import random
    tb = V0ChainTB(dut)
    await tb.reset()
    rng = random.Random(19)
    # Fixed boundary lengths, mixed PMTU/QP, PSN wrap, unaligned payload addresses.
    lengths = (1, 228, 229, 484, 485, 996, 997, 1012, 2048, 4068, 4096, 4097, 8192)
    specs = [RequestSpec(
        request_id=0x100 + i, qpn=i % 4, slot_id=i % 16, debug_seq=i % 16,
        payload_length=n, pmtu=i % 5, start_psn=(0xFFFFF0 + i) & 0xFFFFFF,
        remote_addr=0x200000000000 + i * 0x10000,
        remote_key=0x30000000 + i,
        local_addr=0x100000000000 + i * 0x10000 + (0x3C0 if i % 2 else 0),
    ) for i, n in enumerate(lengths)]
    model = FrozenWqeModel(specs)
    tb.specs = specs
    tb.next_address_index = 0
    submissions = [M0Submission(s.qpn, s.slot_id, s.payload_length, s.debug_seq) for s in specs]
    observed = []
    events = []
    expected = [TxDmaReadRequest(
        requestId=s.request_id, qpn=s.qpn, slotId=s.slot_id,
        debugSeq=s.debug_seq, pmtu=s.pmtu, startPsn=s.start_psn,
        psnCount=s.psn_count, messageLength=s.payload_length, mrcProfile=0,
        dmaSeq=c["dma_seq"], physicalAddr=c["physical_addr"],
        remoteAddr=c["remote_addr"], len=c["length"], remoteKey=s.remote_key,
        isFirst=c["is_first"], isLast=c["is_last"],
    ) for s in specs for c in dma_chunks(s)]

    async def record_dma(request, index):
        expected_item = expected[index]
        values = {
            "wqeTag": int(expected_item.requestId), "chunkSeq": int(expected_item.dmaSeq),
            "physAddr": int(expected_item.physicalAddr), "len": int(expected_item.len),
            "isFirst": int(expected_item.isFirst), "isLast": int(expected_item.isLast),
        }
        actual = {"wqeTag": int(request.wqeTag), "chunkSeq": int(request.chunkSeq),
                  "physAddr": int(request.physAddr), "len": int(request.len),
                  "isFirst": int(request.isFirst), "isLast": int(request.isLast)}
        assert actual == values, {"index": index, "expected": values, "actual": actual}
        assert int(request.messageOffset) == sum(
            int(r.len) for r in expected
            if int(r.requestId) == int(expected_item.requestId)
            and int(r.dmaSeq) < int(expected_item.dmaSeq)
        ), {"index": index, "messageOffset": int(request.messageOffset)}
        events.append({"seq": len(events), "event": "dma_request", "index": index,
                       "time_ns": cocotb.utils.get_sim_time("ns"), "fields": actual})
        observed.append(actual)

    cocotb.start_soon(wqe_memory_server(specs, rng))
    await run_m0_chain_scenario(
        tb, model, submissions, CFG, request_latency_cycles=3,
        prime_outstanding=4, completion_order="round_robin",
        on_dma_request=record_dma, timeout_ns=10_000_000,
    )
    assert model.cursor == len(specs)
    expected_digest = hashlib.sha256(json.dumps([
        {"wqeTag": int(r.requestId), "chunkSeq": int(r.dmaSeq), "physAddr": int(r.physicalAddr),
         "len": int(r.len), "isFirst": int(r.isFirst), "isLast": int(r.isLast)} for r in expected
    ], sort_keys=True).encode()).hexdigest()
    semantic = {
        "status": "PASS", "scope": "WQE frontend -> unchanged M0MessageAdapter/M1/M2/M3",
        "wqe_count": len(specs), "dma_request_count": len(observed),
        "dma_requests": observed,
        "dma_request_sha256": hashlib.sha256(json.dumps(observed, sort_keys=True).encode()).hexdigest(),
        "expected_dma_request_sha256": expected_digest,
        "limitations": ["No cycle equivalence", "No compact QP-reservation equivalence",
                        "Control/payload SHA-256 verification excluded",
                        "TxCommit is M3 buffer admission, not MAC/ACK",
                        "No QPF/Fitter/timing or board signoff"],
    }
    assert semantic["dma_request_sha256"] == semantic["expected_dma_request_sha256"]
    (OUT / "v0-downstream-events.jsonl").write_text("".join(
        json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n" for event in events
    ))
    (OUT / "v0-downstream-semantic.json").write_text(json.dumps(semantic, indent=2, sort_keys=True) + "\n")
    dut._log.info("V0 downstream semantic digest %s", semantic["dma_request_sha256"])
