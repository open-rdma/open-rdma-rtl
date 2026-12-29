"""Exact B2 handshake observer for the E1 M0->M3 chain.

Doorbell timestamps are captured after the RDY/EN edge at submissionPipeIn,
not when the Python producer chooses to issue.  Request acceptance is the
post-M0 TxDmaReadRequest tee handshake; this is request construction at M0's
output seam, not a fabricated decoder internal signal.  DMA and payload
timestamps are the existing BFM dequeue handshakes.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict

import cocotb
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time
from openrdma_flow_tb.cocotb_bsv import PipeIn, PipeOut
from openrdma_flow_tb.tx.model.dma_phasea import DmaReadRequest, completion_beats
from openrdma_flow_tb.tx.model.m3 import EthPacket, TxCommit

CLOCK_PS = 2000


def cycle() -> int:
    return int(get_sim_time("ps")) // CLOCK_PS


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class EventWriter:
    def __init__(self):
        self.events = []
        self._seq = 0

    def emit(self, event, endpoint, attrs=None, time=None):
        self._seq += 1
        self.events.append({
            "seq": self._seq, "event": event, "time": cycle() if time is None else time,
            "time_unit": "cycle", "endpoint": endpoint, "attrs": attrs or {},
        })


class E1TB:
    def __init__(self, dut):
        self.dut = dut
        self.clock = dut.CLK
        self.resetn = dut.RST_N
        self.submission = PipeIn(dut, "submissionPipeIn", self.clock)
        self.slot_req = PipeIn(dut, "slotCfgReqPipeIn", self.clock)
        self.slot_resp = PipeOut(dut, "slotCfgRespPipeOut", self.clock)
        self.qp_req = PipeIn(dut, "qpCfgReqPipeIn", self.clock)
        self.qp_resp = PipeOut(dut, "qpCfgRespPipeOut", self.clock)
        self.mr_req = PipeIn(dut, "mrCfgReqPipeIn", self.clock)
        self.mr_resp = PipeOut(dut, "mrCfgRespPipeOut", self.clock)
        self.pte_req = PipeIn(dut, "pgtCfgReqPipeIn", self.clock)
        self.pte_resp = PipeOut(dut, "pgtCfgRespPipeOut", self.clock)
        self.request_probe = PipeOut(dut, "probeRequestPipeOut", self.clock)
        self.context_probe = PipeOut(dut, "probeContextPipeOut", self.clock)
        self.dma_out = PipeOut(dut, "dmaReadReqPipeOut", self.clock)
        self.completion = PipeIn(dut, "dmaCompletionPipeIn", self.clock)
        self.channels = [PipeOut(dut, f"channel{i}PipeOut", self.clock) for i in range(4)]
        self.commits = PipeOut(dut, "txCommitPipeOut", self.clock)
        self.done = PipeOut(dut, "dmaMessageDonePipeOut", self.clock)
        self.config = PipeIn(dut, "configPipeIn", self.clock)
        self.config_response = PipeOut(dut, "configRespPipeOut", self.clock)
        self.egress = PipeOut(dut, "txEgressPipeOut", self.clock)
        self.events = EventWriter()
        self.stall_monitor = None

    async def start_stall_monitor(self):
        from openrdma_flow_tb.cocotb_bsv.methods import ValueMethod
        names = ("metricCycles", "metricRequestForwardBlocked", "metricContextForwardBlocked",
                 "metricChunkForwardBlocked", "metricForwardedRequests", "metricForwardedContexts")
        self.metric_methods = {name: ValueMethod(self.dut, name, self.clock) for name in names}
        self.metric_samples = []

        async def sample():
            while True:
                values = {name: int(await method()) for name, method in self.metric_methods.items()}
                values["time"] = cycle()
                self.metric_samples.append(values)
                await RisingEdge(self.clock)

        self.stall_monitor = cocotb.start_soon(sample())

    def metric_summary(self):
        if not self.metric_samples:
            return {}
        first, last = self.metric_samples[0], self.metric_samples[-1]
        elapsed = last["metricCycles"] - first["metricCycles"]
        result = {"elapsed_cycles": elapsed, "samples": len(self.metric_samples), "scope": "wrapper_seam_only"}
        for name in ("metricRequestForwardBlocked", "metricContextForwardBlocked", "metricChunkForwardBlocked"):
            result[name] = last[name] - first[name]
        for name in ("metricForwardedRequests", "metricForwardedContexts"):
            result[name] = last[name] - first[name]
        return result

    async def reset(self):
        cocotb.start_soon(cocotb.clock.Clock(self.clock, 2, unit="ns").start())
        self.resetn.value = 0
        for _ in range(4):
            await RisingEdge(self.clock)
        self.resetn.value = 1
        for _ in range(4):
            await RisingEdge(self.clock)
        cocotb.start_soon(self._drain_egress())
        cocotb.start_soon(self._drain_done())

    async def _drain_done(self):
        # Internal M1 resource-release notification; not payload/network
        # completion. Drain to avoid backpressure, without inventing identity
        # or counting it as control work.
        from openrdma_flow_tb.tx.model.dma_phasea import DmaMessageDone
        while True:
            done = DmaMessageDone.unpack(await self.done.first())
            self.dut._log.info("E1 done req=%d len=%d chunks=%d", int(done.wqeTag),
                               int(done.length), int(done.chunkCount))
            await self.done.deq()

    async def _drain_egress(self):
        while True:
            packed = await self.egress.first()
            self.events.emit("tx_eof", "m3.channel_egress", {"event_index": len(self.events.events)})
            await self.egress.deq()

    async def observe_request(self, expected, semantic, emit_event=True):
        from m0_chain_model import TxDmaReadRequest
        actual = TxDmaReadRequest.unpack(await self.request_probe.first())
        self.dut._log.info("E1 probe expected_msg=%d expected_chunk=%d actual_req=%d dmaSeq=%d first=%d last=%d addr=%#x len=%d",
            expected.msg, expected.chunk_index, int(actual.requestId), int(actual.dmaSeq), int(actual.isFirst),
            int(actual.isLast), int(actual.physicalAddr), int(actual.len))
        expected_fields = {
            "requestId": semantic["request_id"], "qpn": semantic["qpn"],
            "slotId": semantic["slot_id"], "debugSeq": semantic["debug_seq"],
            "messageLength": semantic["payload_length"], "pmtu": semantic["pmtu"],
            "startPsn": semantic["start_psn"], "psnCount": semantic["psn_count"],
            "remoteKey": semantic["remote_key"], "mrcProfile": 0,
        }
        for name, value in expected_fields.items():
            actual_value = int(getattr(actual, name))
            assert actual_value == value, (expected.msg, name, actual_value, value,
                "dmaSeq", int(actual.dmaSeq), "isFirst", int(actual.isFirst),
                "isLast", int(actual.isLast), "actual_repr", repr(actual))
        if emit_event:
            self.events.emit("request_accepted", "m0.request_output", {
                "msg": expected.msg, "qp": int(actual.qpn), "index": int(actual.dmaSeq),
                "request_id": int(actual.requestId), "payload_bytes": semantic["payload_length"],
                "remote_addr": int(actual.remoteAddr), "semantic_request_sha256": digest(semantic),
                "observation": "post_M0_request_tee_RDY_EN_handshake",
            })
        await self.request_probe.deq()
        if int(actual.isFirst):
            await self.context_probe.first()
            await self.context_probe.deq()

    async def doorbell(self, packed, msg, qpn, payload_bytes, remote_addr, local_addr):
        while not await self.submission.not_full():
            await RisingEdge(self.clock)
        await self.submission.enq(packed)
        self.events.emit("doorbell_accepted", "m0.decoder_input", {
            "msg": msg, "qp": qpn, "payload_bytes": payload_bytes,
            "remote_addr": remote_addr, "local_addr": local_addr,
            "store_bytes": 8, "observation": "RDY_EN_handshake",
        })
        self.events.emit("control_operation", "gpu.raw_doorbell", {
            "msg": msg, "operation": "doorbell", "count": 1, "bytes": 8,
            "instructions": 1, "unit": "modeled_store", "kind": "doorbell", "event_key": f"doorbell:{msg}",
        })
