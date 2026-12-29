"""Experiment-local B2 M0->M3 workload driver.

Production RTL is unchanged. This driver uses the existing M0/M1/M2/M3 chain
and independent model expectations, then adds exact handshake events. B0/B1
full-WQE models run separately in Python; B2 is RTL-only.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path

import cocotb
from cocotb.queue import Queue
from cocotb.triggers import RisingEdge, with_timeout

from e1_tb import E1TB, cycle
from m0_chain_model import (
    GdrpDoorbellWrite, M0RefModel, MrCfgReq, MrEntry, PayloadSlot, PgtCfgReq,
    PteEntry, QpCfgReq, QpEntry, SlotCfgReq, TxDmaReadRequest,
    make_local_lkey, make_token,
)
from openrdma_flow_tb.tx.bfm.m3 import collect_frame, configure, pipe_get
from openrdma_flow_tb.tx.model.dma_phasea import DmaReadRequest, completion_beats
from openrdma_flow_tb.tx.model.m3 import MacIpConfig, TxCommit, expected_frame
from tests.test_m0_chain import CFG
from model_wqe import SimConfig, Workload, dma_chunks, make_workload, semantic_request

DOORBELL_BAR = 0x1000


async def config_request(tb, request, response):
    await request.enq(request.pack() if hasattr(request, "pack") else request)
    from m0_chain_model import TxCfgResp
    assert int(TxCfgResp.unpack(await pipe_get(response, tb.clock)).success) == 1


@cocotb.test(timeout_time=20_000_000, timeout_unit="ns")
async def e1_b2_case(dut):
    cfg = SimConfig(
        messages=int(os.environ.get("E1_MESSAGES", "4")),
        payload_size=int(os.environ.get("E1_PAYLOAD", "1024")),
        qps=int(os.environ.get("E1_QPS", "1")),
        dma_outstanding=int(os.environ.get("E1_OUTSTANDING", "4")),
        dma_latency=int(os.environ.get("E1_LATENCY", "0")),
        dma_latency_scan=os.environ.get("E1_LATENCY_SCAN", "0") == "1",
        completion_order=os.environ.get("E1_ORDER", "in_order"),
        stall=os.environ.get("E1_STALL", "none"),
    )
    original = make_workload(cfg)
    normalized = Workload(tuple(replace(s, slot_id=0,
        local_addr=((cfg.payload_base + cfg.payload_lane_offset + 4095) // 4096) * 4096,
        remote_addr=cfg.remote_base, remote_key=0x55667788) for s in original.specs), cfg)
    expected_by_msg = {i: semantic_request(s) for i, s in enumerate(normalized.specs)}
    chunks_by_msg = {i: dma_chunks(s) for i, s in enumerate(normalized.specs)}
    all_chunks = [(i, c) for i in range(cfg.messages) for c in chunks_by_msg[i]]

    tb = E1TB(dut)
    await tb.reset()
    model = M0RefModel()
    # Only the fixed lane shared by B0/B1/B2 is configured. This deliberately
    # does not claim coverage of slot-ID/MR/PTE lookup diversity.
    page_base = normalized.specs[0].local_addr
    pages = (cfg.payload_size + 4095) // 4096
    mr = MrEntry(valid=1, keyPart=7, allowLocalRead=1, baseVa=page_base,
                 length=pages * 4096, pgtOffset=0, pageShift=12)
    await tb.mr_req.enq(MrCfgReq(index=0, entry=mr).pack())
    from m0_chain_model import TxCfgResp
    assert int(TxCfgResp.unpack(await pipe_get(tb.mr_resp, tb.clock)).success) == 1
    model.configure_mr(0, mr)
    for i in range(pages):
        pte = PteEntry(valid=1, physicalPageBase=page_base + i * 4096)
        await tb.pte_req.enq(PgtCfgReq(index=i, entry=pte).pack())
        assert int(TxCfgResp.unpack(await pipe_get(tb.pte_resp, tb.clock)).success) == 1
        model.configure_pte(i, pte)
    slot = PayloadSlot(valid=1, allowWriteRelaxed=1,
        localLkey=make_local_lkey(mr_index=0, key_part=7), localOffset=0,
        remoteBase=cfg.remote_base, maxLen=cfg.payload_size, remoteKey=0x55667788)
    await tb.slot_req.enq(SlotCfgReq(index=0, entry=slot).pack())
    assert int(TxCfgResp.unpack(await pipe_get(tb.slot_resp, tb.clock)).success) == 1
    model.configure_slot(0, slot)
    for qpn in range(cfg.qps):
        qp = QpEntry(valid=1, pmtu=2, initialPsn=0)
        await tb.qp_req.enq(QpCfgReq(index=qpn, entry=qp).pack())
        assert int(TxCfgResp.unpack(await pipe_get(tb.qp_resp, tb.clock)).success) == 1
        model.configure_qp(qpn, qp)
    await configure(tb, CFG, channel_enable=0xF)
    await tb.start_stall_monitor()

    chunk_cursor = 0
    dma_high_water = {"value": 0}
    dma_input_blocked_cycles = {"value": 0}
    dma_input_idle_with_pending = {"value": 0}

    async def produce():
        for spec in normalized.specs:
            write = GdrpDoorbellWrite(barOffset=DOORBELL_BAR + spec.qpn * 8,
                token=make_token(slot_id=spec.slot_id, length=spec.payload_length,
                                 debug_seq=spec.debug_seq), storeBytes=8, byteEnable=0xFF)
            await tb.doorbell(write.pack(), spec.request_id, spec.qpn, spec.payload_length,
                              spec.remote_addr, spec.local_addr)

    async def observe_requests():
        # Single ordered consumer for every M0 burst. Emit one canonical
        # request_accepted on isFirst; validate continuation identity via the
        # same expected message/chunk sequence without duplicate events.
        for msg, chunk in all_chunks:
            await tb.observe_request(type("Expected", (), {"msg": msg, "chunk_index": chunk["dma_seq"]})(), expected_by_msg[msg],
                                     emit_event=bool(chunk["is_first"]))
            if chunk["is_last"] == 1:
                pass

    async def collect_dma():
        nonlocal chunk_cursor
        active = OrderedDict()
        completed = 0
        completed_messages = set()
        total = len(all_chunks)
        while completed < total:
            while await tb.dma_out.not_empty() and len(active) < cfg.dma_outstanding:
                actual = DmaReadRequest.unpack(await tb.dma_out.first())
                msg, expected = all_chunks[chunk_cursor]
                checks = {"wqeTag": expected["request_id"], "chunkSeq": expected["dma_seq"],
                    "physAddr": expected["physical_addr"], "len": expected["length"],
                    "isFirst": expected["is_first"], "isLast": expected["is_last"]}
                for name, value in checks.items():
                    assert int(getattr(actual, name)) == value, (chunk_cursor, name, int(getattr(actual, name)), value)
                tb.events.emit("dma_req_first" if int(actual.isFirst) else "dma_req_beat", "m1.dma_request",
                    {"msg": msg, "qp": expected_by_msg[msg]["qpn"], "index": int(actual.chunkSeq),
                     "request_id": int(actual.wqeTag), "physical_addr": int(actual.physAddr), "bytes": int(actual.len),
                     "semantic_request_sha256": __import__("e1_tb").digest(expected_by_msg[msg])})
                if int(actual.isLast):
                    tb.events.emit("dma_req_last", "m1.dma_request", {"msg": msg, "qp": expected_by_msg[msg]["qpn"],
                        "request_id": expected["request_id"],
                        "index": int(actual.chunkSeq), "bytes": int(actual.len)})
                await tb.dma_out.deq()
                active[int(actual.tag)] = [actual, msg, list(completion_beats(actual)), cycle() + cfg.dma_latency]
                chunk_cursor += 1
                dma_high_water["value"] = max(dma_high_water["value"], len(active))
            ready = [tag for tag, (_, _, beats, ready_cycle) in active.items() if cycle() >= ready_cycle]
            if ready:
                tag = ready[-1] if cfg.completion_order == "reverse_batch" else ready[0]
                actual, msg, beats, _ = active[tag]
                if cfg.stall == "bounded" and cycle() % cfg.stall_period == 0:
                    await RisingEdge(tb.clock)
                    continue
                await tb.completion.enq(beats.pop(0).pack())
                if not beats:
                    del active[tag]
                    completed += 1
                    if msg not in completed_messages:
                        completed_messages.add(msg)
                        tb.events.emit("dma_cpl_first", "m1.dma_completion",
                            {"msg": msg, "qp": expected_by_msg[msg]["qpn"], "index": int(actual.chunkSeq), "bytes": int(actual.len)})
                    if int(actual.isLast):
                        tb.events.emit("dma_cpl_last", "m1.dma_completion", {"msg": msg,
                            "qp": expected_by_msg[msg]["qpn"], "index": expected_by_msg[msg]["psn_count"] - 1,
                            "bytes": expected_by_msg[msg]["payload_length"]})
            else:
                if chunk_cursor < total and len(active) >= cfg.dma_outstanding:
                    dma_input_blocked_cycles["value"] += 1
                await RisingEdge(tb.clock)

    async def collect_outputs():
        from openrdma_flow_tb.tx.model.m2 import MessageContext, WIRE_LEGACY_PRIVATE, packetize
        contexts = {}
        for msg, s in enumerate(normalized.specs):
            sem = expected_by_msg[msg]
            contexts[msg] = MessageContext(requestId=s.request_id, qpn=s.qpn, destQpn=s.qpn,
                slotId=s.slot_id, debugSeq=s.debug_seq, pmtu=s.pmtu, startPsn=s.start_psn,
                psnCount=sem["psn_count"], remoteAddr=s.remote_addr, remoteKey=s.remote_key,
                len=s.payload_length, wireProfile=WIRE_LEGACY_PRIVATE, evProfileId=0, mrcMsn=0, mrcMsnValid=0)
        packets = [(msg, p) for msg in range(cfg.messages)
                   for p in packetize(contexts[msg], normalized.specs[msg].payload())]
        message_payload_hash = {msg: normalized.specs[msg].payload_sha256() for msg in range(cfg.messages)}
        queues = [Queue() for _ in range(4)]

        async def worker(channel):
            while True:
                item = await queues[channel].get()
                if item is None:
                    return
                msg, packet = item
                frame = await collect_frame(tb, channel)
                expected = expected_frame(packet.descriptor, packet.payload, CFG)
                assert frame == expected, (msg, int(packet.descriptor.packetIndex), "frame mismatch")
                attrs = {"msg": msg, "qp": int(packet.descriptor.qpn),
                    "index": int(packet.descriptor.packetIndex),
                    "payload_sha256": message_payload_hash[msg]}
                if int(packet.descriptor.packetIndex) == 0:
                    tb.events.emit("payload_first", "m2.m3_payload", {**attrs, "bytes": 0,
                        "first_packet_bytes": len(packet.payload)})
                elif not int(packet.descriptor.isLast):
                    tb.events.emit("payload_beat", "m2.m3_payload", {**attrs, "bytes": len(packet.payload)})
                if int(packet.descriptor.isLast):
                    tb.events.emit("payload_last", "m2.m3_payload", {**attrs,
                        "bytes": normalized.specs[msg].payload_length,
                        "last_packet_bytes": len(packet.payload)})

        workers = [cocotb.start_soon(worker(i)) for i in range(4)]
        for msg, packet in packets:
            commit = TxCommit.unpack(await pipe_get(tb.commits, tb.clock))
            d = packet.descriptor
            assert (int(commit.requestId), int(commit.qpn), int(commit.psn), int(commit.packetIndex)) == (int(d.requestId), int(d.qpn), int(d.psn), int(d.packetIndex))
            tb.events.emit("tx_commit", "m3.channel_buffer", {"msg": msg, "qp": int(commit.qpn),
                "index": int(commit.packetIndex), "psn": int(commit.psn), "channel": int(commit.channel)})
            await queues[int(commit.channel)].put((msg, packet))
        for queue in queues:
            await queue.put(None)
        for worker_task in workers:
            await worker_task

    tb.events.emit("measurement_begin", "test.measurement", {"warmup_messages": 0})
    tasks = [cocotb.start_soon(produce()), cocotb.start_soon(observe_requests()),
             cocotb.start_soon(collect_dma()), cocotb.start_soon(collect_outputs())]

    async def wait_all():
        for task in tasks:
            await task

    await with_timeout(wait_all(), 19_000_000, "ns")
    if tb.stall_monitor is not None:
        tb.stall_monitor.kill()
    metrics = tb.metric_summary()
    tb.events.emit("lifecycle", "test.abstract_dma_window", {
        "action": "high_water", "value": dma_high_water["value"],
        "unit": "outstanding_request", "scope": "test_side_only"})
    tb.events.emit("lifecycle", "test.abstract_dma_window", {
        "action": "input_blocked_cycles", "value": dma_input_blocked_cycles["value"],
        "unit": "cycle", "scope": "test_side_only",
        "definition": "driver idle cycles with pending DMA input and full abstract outstanding window"})
    if metrics:
        tb.events.emit("lifecycle", "wrapper.seam_metrics", {
            "action": "summary", "scope": "experiment_local_wrapper_only", **metrics})
    tb.events.emit("measurement_end", "test.measurement", {"drain_policy": "all_commits_and_frames"})
    out = Path(os.environ["E1_EVENTS"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(e, sort_keys=True, separators=(",", ":")) + "\n"
                           for e in tb.events.events))
