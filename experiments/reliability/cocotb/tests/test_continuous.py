"""E2 continuous/reliability stimulus using the production M2-M11 E2E RTL.

This is an experiment harness, not a second retry implementation.  It imports
E2eTB for real pipes/wire/RX models, and uses E2eCpu for the production codec
and retx_runtime policy.  Only the recovery controller (delay, sink stops) is
experiment-local.  Endpoint provenance is explicit in events.jsonl:

* context/payload inputs are declared doorbell/request equivalents at the M2
  experiment boundary.  M0/M1 are NOT in this RTL top.
* tx_commit/tx_eof are M3 outputs; network_inject is the test wire model.
* retry_commit is M3 tx_commit with trafficClass=RETRY after M11 admission;
  retry_sent is the real RetxResult SENT output.
* release is M9 RetxRecordTerminateHw, not physical replay-store retirement.

The checkpoint at 64 messages and tail at N make this harness fail-closed and
pilotable even if recovery cannot make progress.  Every completed run has a
final report oracle; a killed/failed run preserves its partial events/log.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge

from openrdma_flow_tb.evidence import sha256_file
from openrdma_flow_tb.rx.model.types import RxDmaCompletion, RxError, RxQpConfig
from openrdma_flow_tb.tx.model.m2 import (
    WIRE_LEGACY_PRIVATE, MessageContext, message_beats, packet_lengths, packetize,
)

from e2e_cpu import E2eCpu
from e2e_layouts import pack_named, unpack_named
from event_sink import EventSink, cocotb_clock_cycles, payload_digest
from openrdma_flow_tb.cocotb_bsv import ActionMethod, PipeIn, PipeOut
from openrdma_flow_tb.rx.bfm.common import pipe_get, pipe_put, reset_dut
from runtime import TIMEOUT_NS
from test_e2e import (
    CFG, EPOCH, HOST_SESSION, INITIAL_PSN, MSG_A_ADDR, NIC_SESSION,
    PHYS_BASE, PMTU, QPN, RKEY, RX_NETWORK, VIRT_BASE,
    E2eTB, payload_bytes,
)

# The existing E2E test's 64 KiB region cannot contain a 320-message disjoint
# address sequence.  This experiment uses a larger configured virtual region;
# it does not change RTL or silently alias live message ranges.
REGION_BYTES = 0x10000000

QPNS = (7, 11, 19, 23)
LENGTHS = (64, 128, 1024, 5120)
SLOTS = (3, 5, 9, 17, 33)
ADDRESS_STRIDE = 0x2000
CHECKPOINT = 64


def config_from_env() -> dict:
    count = int(os.environ.get("E2_COUNT", "320"))
    scenario = os.environ.get("E2_SCENARIO", "no_loss")
    if scenario not in {
        "no_loss", "negative_no_retry", "single_loss", "burst_loss", "tail_loss",
        "duplicate", "out_of_window", "stale_report", "report_delay",
        "response_delay", "dma_reverse", "dma_delay", "concurrent_retry",
        "one_shot", "reuse", "runtime_scan", "stale_report_active",
    }:
        raise ValueError(f"unknown E2_SCENARIO={scenario}")
    if count <= 0:
        raise ValueError("E2_COUNT must be positive")
    if scenario in {"reuse", "one_shot"} and count != 320:
        raise ValueError("the reuse comparison requires E2_COUNT=320 for both arms")
    sizes = LENGTHS if os.environ.get("E2_ALL_SIZES", "0") == "1" else (128,)
    if not set(sizes) <= set(LENGTHS):
        raise ValueError("invalid E2_ALL_SIZES")
    seed = int(os.environ.get("E2_SEED", "20261223"))
    qp_count = int(os.environ.get("E2_QP_COUNT", "2" if os.environ.get("E2_QP4", "1") == "1" else "1"))
    if qp_count not in {1, 2, 4}:
        raise ValueError("E2_QP_COUNT must be 1, 2 or 4")
    qps = QPNS[:qp_count]
    if os.environ.get("E2_REQUIRE_ALL_SIZES", "0") == "1" and sizes != LENGTHS:
        raise ValueError("all-size gate requested but E2_ALL_SIZES is not enabled")
    return {
        "count": count, "scenario": scenario, "seed": seed, "qps": list(qps),
        "sizes": list(sizes), "initial_psn": int(os.environ.get("E2_INITIAL_PSN", "256")),
        "qp_slots": SLOTS[:len(qps)], "checkpoint_messages": CHECKPOINT,
        "pmtu": PMTU, "dma_latency_cycles": int(os.environ.get("E2_DMA_DELAY", "0")),
        "report_delay_cycles": int(os.environ.get("E2_REPORT_DELAY", "0")),
        "response_delay_cycles": int(os.environ.get("E2_RESPONSE_DELAY", "0")),
        "runtime_delay_ns": int(os.environ.get("E2_RUNTIME_DELAY_NS", "0")),
        "timeout_ns": TIMEOUT_NS,
        "loss_interval": int(os.environ.get("E2_LOSS_INTERVAL", "12")),
        "burst_size": int(os.environ.get("E2_BURST_SIZE", "3")),
        "timeout_ns_per_message": 2_000_000,
        "all_sizes_required": os.environ.get("E2_REQUIRE_ALL_SIZES", "0") == "1",
        "source_boundary": "M2 ingress to M3/M4-M11; not M0/M1 raw doorbell",
    }


def make_context(request_id: int, qpn: int, psn: int, length: int, address: int,
                 slot: int) -> MessageContext:
    return MessageContext(
        requestId=request_id, qpn=qpn, destQpn=qpn, slotId=slot,
        debugSeq=request_id & 0xF, pmtu=PMTU, startPsn=psn,
        psnCount=len(packet_lengths(length, PMTU, WIRE_LEGACY_PRIVATE)),
        remoteAddr=address, remoteKey=RKEY, len=length,
        wireProfile=WIRE_LEGACY_PRIVATE, evProfileId=0, mrcMsn=0, mrcMsnValid=0,
    )


class M6InternalTrace:
    """Read-only per-cycle observer for the pending-timeout diagnosis."""
    PREFIX = "mkTestE2e__DOT__dut__DOT__rx__DOT__window_"
    NAMES = (
        "phase", "qpReg", "packetReg", "scanPacketReg", "pendingScanQp",
        "pendingScanIndex", "scanAgeReg", "scanValidReg", "scanDisposition",
        "pendingValid_0", "pendingValid_1", "pendingValid_2", "pendingValid_3",
        "smallBusy_0", "smallBusy_1", "smallBusy_2", "smallBusy_3",
        "stateReg", "states_0", "states_1", "states_2", "states_3",
        "contextLastReg", "establishingReg", "nextPsnReg",
    )
    def __init__(self, dut):
        from cocotb.handle import _make_sim_object
        from cocotb.simulator import get_root_handle
        self.handles = {}
        root = get_root_handle(None)
        if root is None:
            raise RuntimeError("missing cocotb root handle")
        top_raw = root.get_handle_by_name("mkTestE2e")
        rx_raw = top_raw.get_handle_by_name("dut") if top_raw is not None else None
        rx_raw = rx_raw.get_handle_by_name("rx") if rx_raw is not None else None
        if rx_raw is None:
            # Last read-only fallback: Verilator's full-name lookup on the root.
            rx_raw = root.get_handle_by_name("$root.mkTestE2e.dut.rx")
        if rx_raw is None:
            raise RuntimeError("missing M6 diagnostic scope mkTestE2e.dut.rx")
        for name in self.NAMES:
            raw = rx_raw.get_handle_by_name(name)
            if raw is None:
                raise RuntimeError(f"missing M6 diagnostic signal: {name}")
            self.handles[name] = _make_sim_object(raw, f"mkTestE2e.dut.rx.{name}")
        self.path = Path(os.environ["E2_RUN_DIR"]) / "m6-internal.jsonl"
        self.stream = self.path.open("w")
        self.last = None
    def sample(self):
        values = {name: int(handle.value) for name, handle in self.handles.items()}
        if values == self.last:
            return
        self.last = values
        self.stream.write(json.dumps({"cycle": cocotb_clock_cycles(), **values},
                                     sort_keys=True, separators=(",", ":")) + "\n")
        self.stream.flush()
    def close(self):
        self.stream.close()


class ContinuousTB(E2eTB):
    """Adds only observability and controllable test-side services to E2eTB."""

    def __init__(self, dut, sink: EventSink, cfg: dict):
        super().__init__(dut)
        self.sink = sink
        self.cfg = cfg
        self.m6_trace = None
        # The C++ VPI shim writes the trace directly; Python internal-handle
        # discovery is not used by the trace binary.
        self.configure_retx_qp_at = ActionMethod(dut, "configureRetxQpAt", self.clock)
        self.configure_rx_qp = ActionMethod(dut, "configureQp", self.clock)
        self.clock = dut.CLK
        self.rng = random.Random(cfg["seed"])
        self.injections = []
        self.packet_records = {}
        self.tx_packet_counts = {}
        self.retry_packet_counts = {}
        self.release_records = []
        self.frame_records = []
        self.arrival_occurrences = {}
        self.dma_request_records = []
        self.dma_completed = {}
        self.completed_messages = set()
        self.last_report = None
        self.report_count = 0
        self.pending_original = []
        self._qpn_for_dma = {}
        self._message_complete_at = {}
        self._tasks_before_recovery = 0

    async def initialize(self, initial_psn=INITIAL_PSN):
        await self.configure_epoch(value=EPOCH)
        self.sink.emit("configure_epoch", "rx_configuration", attrs={"epoch": EPOCH})
        await self.configure_network(cfg=RX_NETWORK.pack())
        self.sink.emit("configure_network", "rx_configuration", attrs={"local_mac": RX_NETWORK.localMac})
        # Keep index 0 on the legacy convenience QP0 port and configure the
        # generic index 0 only for additional QPs. Reconfiguring slot zero via
        # a second interface is not part of the validated bring-up sequence.
        for idx, qpn in enumerate(self.cfg["qps"]):
            if idx == 0:
                await self.configure_qp0(cfg=RxQpConfig(
                    valid=1, qpn=qpn, initialPsn=initial_psn, pmtu=PMTU, rkey=RKEY,
                    virtualBase=VIRT_BASE, physicalBase=PHYS_BASE,
                    regionBytes=REGION_BYTES, remoteWrite=1,
                ).pack())
            else:
                await self.configure_rx_qp(index=idx, cfg=RxQpConfig(
                    valid=1, qpn=qpn, initialPsn=initial_psn, pmtu=PMTU, rkey=RKEY,
                    virtualBase=VIRT_BASE, physicalBase=PHYS_BASE,
                    regionBytes=REGION_BYTES, remoteWrite=1,
                ).pack())
            self.sink.emit("configure_qp", "rx_configuration", attrs={"index": idx, "qpn": qpn})
        await self.start()
        await self.configure_retx(hostSession=HOST_SESSION, nicSession=NIC_SESSION)
        for idx, qpn in enumerate(self.cfg["qps"]):
            await self.configure_retx_qp_at(idx=idx, cfg=pack_named("qp", dict(
                qpn=qpn, qpEpoch=EPOCH, initialPsn=initial_psn, enable=1,
            )))
        await self.set_retx_epoch(epoch=EPOCH)
        await self.configure_tx()
        for qpn in self.cfg["qps"]:
            self._qpn_for_dma[PHYS_BASE] = qpn
        # Replaced below with a map built from actual input contexts.
        self._qpn_for_dma = {}

    def remember_message(self, msg: int, qpn: int, address: int, payload: bytes):
        self._qpn_for_dma[address] = (qpn, msg, payload_digest(payload), len(payload))

    def note_context(self, context: MessageContext, msg: int, payload: bytes):
        self.sink.emit("doorbell_accepted", "experiment_m2_context_input", attrs={
            "msg": msg, "qp": int(context.qpn), "request_id": int(context.requestId),
            "payload_bytes": len(payload), "psn": int(context.startPsn),
            "payload_hex": payload.hex(), "packet_count": int(context.psnCount),
            "virtual_address": int(context.remoteAddr),
            "physical_address": PHYS_BASE + int(context.remoteAddr) - VIRT_BASE,
            "slot": int(context.slotId), "qpn_count": len(self.cfg["qps"]),
            "boundary": "M2 ingress equivalent; M0/M1 absent",
        })
        self.sink.emit("request_accepted", "experiment_m2_context_input", attrs={
            "msg": msg, "qp": int(context.qpn), "request_id": int(context.requestId),
            "payload_bytes": len(payload), "slot": int(context.slotId),
        })
        self.packet_records[msg] = []
        self.tx_packet_counts[msg] = len(packet_lengths(len(payload), PMTU, WIRE_LEGACY_PRIVATE))

    def inject(self, reason: str, frame, *, planned: bool = True):
        # Legacy BTH in this wire builder begins with opcode, pad, reserved16,
        # ACK byte, destQpn(3), PSN(3); Ethernet+IPv4+UDP is 42 bytes.
        wire_dest_qpn = int.from_bytes(frame.data[46:49], "big")
        wire_psn = int.from_bytes(frame.data[50:53], "big")
        wire_opcode = frame.data[42]
        wire_pad = frame.data[43]
        wire_reserved = frame.data[44:46]
        record = {
            "reason": reason, "planned": planned, "request_id": frame.request_id,
            "psn": frame.psn, "traffic_class": frame.traffic_class,
            "bytes": len(frame.data), "frame_sha256": payload_digest(frame.data),
            "wire_psn": wire_psn, "wire_dest_qpn": wire_dest_qpn,
            "wire_opcode": wire_opcode, "wire_pad": wire_pad,
            "wire_reserved_hex": wire_reserved.hex(),
            "bth_hex": frame.data[42:54].hex(),
            "ipv4_hex": frame.data[14:34].hex(),
            "m3_metadata_psn": frame.psn,
            "wire_metadata_psn_match": wire_psn == frame.psn,
        }
        self.injections.append(record)
        fault_kind = "duplicate" if reason in {"duplicate", "out_of_window_duplicate"} else "drop"
        self.sink.emit("fault_injected", "test_wire_model", attrs={
            **record, "expected_terminal": (
                "EXPECTED_INCOMPLETE" if self.cfg["scenario"] == "negative_no_retry"
                else "RECOVERED_OR_REJECTED"
            ), "recovery_allowed": self.cfg["scenario"] != "negative_no_retry",
            "fault_kind": fault_kind,
        })
        if fault_kind == "drop":
            self.sink.emit("network_drop", "test_wire_model", attrs={
                "msg": frame.request_id, "qp": int(self.messages[frame.request_id]["qpn"]),
                "psn": frame.psn, "wire_psn": wire_psn, "request_id": frame.request_id,
                "index": self.messages[frame.request_id]["psns"].index(frame.psn),
                "bytes": len(frame.data), "reason": reason,
            })

    def note_frame(self, channel: int, frame, delivered: bool, *, occurrence: int | None = None):
        # Legacy BTH in this wire builder begins with opcode, pad, reserved16,
        # ACK byte, destQpn(3), PSN(3); Ethernet+IPv4+UDP is 42 bytes.
        wire_dest_qpn = int.from_bytes(frame.data[46:49], "big")
        wire_psn = int.from_bytes(frame.data[50:53], "big")
        kind = "retry" if frame.traffic_class == 1 else "original"
        if frame.request_id not in self.messages:
            raise AssertionError(f"wire frame for unknown message {frame.request_id}")
        if wire_psn not in self.messages[frame.request_id]["psns"]:
            raise AssertionError(f"wire PSN {wire_psn} absent from msg {frame.request_id} PSN set")
        packet_index = self.messages[frame.request_id]["psns"].index(frame.psn)
        endpoint = "test_wire_model" if delivered else "fault_injector"
        event = "network_arrival" if delivered else "network_drop"
        identity = (frame.request_id, frame.psn)
        if delivered:
            actual_occurrence = self.arrival_occurrences.get(identity, 0)
            if occurrence is not None and occurrence != actual_occurrence:
                raise AssertionError("explicit arrival occurrence differs from observed count")
            occurrence = actual_occurrence
            self.arrival_occurrences[identity] = occurrence + 1
        else:
            occurrence = 0
        index = occurrence * 1_000_000 + packet_index
        attrs = {
            "msg": frame.request_id, "qp": int(self.messages[frame.request_id]["qpn"]),
            "psn": frame.psn, "request_id": frame.request_id, "bytes": len(frame.data),
            "packet_index": packet_index, "index": index, "occurrence": occurrence,
            "frame_sha256": payload_digest(frame.data), "channel": channel,
            "traffic_class": frame.traffic_class, "kind": kind,
            "wire_dest_qpn": wire_dest_qpn, "wire_psn": wire_psn,
            "wire_opcode": frame.data[42], "wire_pad": frame.data[43],
            "wire_reserved_hex": frame.data[44:46].hex(),
            "bth_hex": frame.data[42:54].hex(),
            "ipv4_hex": frame.data[14:34].hex(),
        }
        if delivered:
            self.sink.emit("network_inject", endpoint, attrs=attrs)
            self.sink.emit("network_arrival", endpoint, attrs=attrs)
            if kind == "retry":
                self.retry_packet_counts[frame.request_id] = self.retry_packet_counts.get(frame.request_id, 0) + 1
            else:
                # Increment per packet only, using a separate counter keyed by
                # the actual observed wire PSN.  The commit event supplies the
                # canonical message-level tx_commit identity.
                self.packet_records.setdefault(frame.request_id, []).append(attrs)
        self.frame_records.append({**attrs, "delivered": delivered})

    async def poll_report(self, expected_holes: int | None = None, *, qpn: int | None = None,
                           record: bool = True):
        if self.cfg["report_delay_cycles"]:
            for _ in range(self.cfg["report_delay_cycles"]):
                await RisingEdge(self.clock)
        if qpn is not None:
            self.cfg["poll_qpn"] = qpn
        # The caller selects the QP through cfg['poll_qpn']; notifications are
        # globally ordered and must not be inferred from a previous None.
        qpn = self.cfg.get("poll_qpn", self.cfg["qps"][0])
        await pipe_put(self.snapshot_req, self.clock, pack_named("snapreq", dict(
            qpn=qpn, qpEpoch=EPOCH, onDemand=1,
            requestId=0x100 + self.report_count,
        )))
        header = unpack_named("report", await pipe_get(
            self.report_header, self.clock, cycles=4_000_000))
        holes = [unpack_named("hole", await pipe_get(
            self.report_entry, self.clock, cycles=4_000_000))
            for _ in range(int(header["hole_entries_included"]))]
        notification = unpack_named("notification", await pipe_get(
            self.notification, self.clock, cycles=4_000_000))
        if int(header["qpn"]) != qpn:
            raise AssertionError(f"requested QP {qpn}, got report {header['qpn']}")
        if record:
            self.report_count += 1
            self.last_report = header
            from openrdma_flow.retx.codec import encode
            self.sink.emit("report_transaction", "nic_report_handshake", attrs={
                "header": header, "holes": holes, "notification": notification,
                "report_header_hex": encode("ReportHeader", header).hex(),
                "hole_entries_hex": [encode("HoleEntry", hole).hex() for hole in holes],
            })
            self.sink.emit("retry_decision", "cpu_report_observer", attrs={
                "qpn": qpn, "qp_epoch": int(header["qp_epoch"]),
                "report_generation": int(header["report_generation"]),
                "ack_psn": int(header["ack_psn"]), "sack_base": int(header["sack_base"]),
                "sack_valid_bits": int(header["sack_valid_bits"]),
                "sack_bitmap": int(header["sack_bitmap"]),
                "outstanding_base": int(header["outstanding_base"]),
                "hole_count": int(header["hole_count"]),
                "outstanding_count": int(header["outstanding_count"]),
                "hole_psns": [int(hole["psn"]) for hole in holes],
                "hole_packet_indices": [int(hole["packet_index"]) for hole in holes],
            })
        if expected_holes is not None and int(header["hole_count"]) != expected_holes:
            return None
        return header, holes, notification

    def observe_dma_request(self, request, data: bytes):
        address = int(request.addr)
        expected = self._qpn_for_dma.get(address)
        if expected is None:
            # DMA ranges use packet offsets.  Find the message range containing
            # this request, then verify the exact packet bytes against its input.
            candidates = [(base, item) for base, item in self._qpn_for_dma.items()
                          if PHYS_BASE + (base - VIRT_BASE) <= address <
                          PHYS_BASE + (base - VIRT_BASE) + item[3]]
            if len(candidates) != 1:
                raise AssertionError(f"cannot attribute DMA request {request}: {candidates}")
            base, item = candidates[0]
            offset = address - (PHYS_BASE + (base - VIRT_BASE))
            expected = (item[0], item[1], item[2], item[3], offset, data)
        qpn, msg, digest, length = expected[:4]
        if len(expected) == 6:
            payload = self.message_payloads[msg]
            if data != payload[expected[4]:expected[4] + len(data)]:
                raise AssertionError(
                    f"DMA payload corruption msg={msg} addr={address:#x} offset={expected[4]} "
                    f"len={len(data)} expected_sha256={payload_digest(payload[expected[4]:expected[4]+len(data)])} "
                    f"actual_sha256={payload_digest(data)} actual_hex={data.hex()}")
        record = {
            "msg": msg, "qp": int(request.qpn), "qpn_expected": qpn,
            "psn": int(request.psn), "global_seq": int(request.globalSeq),
            "index": int(request.globalSeq),
            "address": address, "bytes": len(data), "data_sha256": payload_digest(data),
            "data_hex": data.hex(), "lane": int(request.lane),
        }
        if int(request.qpn) != qpn:
            raise AssertionError(f"DMA QPN mismatch: {record}")
        self.dma_request_records.append(record)
        self.sink.emit("rx_dma_req", f"rx_dma_request{int(request.lane)}", attrs=record)

    def note_completion(self, cqe):
        attrs = {"qp": int(cqe.qpn), "last_psn": int(cqe.lastPsn),
                 "bytes": int(cqe.bytes), "success": int(cqe.success)}
        candidates = [(msg, item) for msg, item in self.messages.items()
                      if item["last_psn"] == int(cqe.lastPsn) and item["qpn"] == int(cqe.qpn)]
        if len(candidates) != 1:
            raise AssertionError(f"CQE cannot be matched to exactly one message: {attrs}, {candidates}")
        msg, item = candidates[0]
        if int(cqe.bytes) != len(item["payload"]) or int(cqe.success) != 1:
            raise AssertionError(f"bad CQE for msg={msg}: {attrs}")
        if msg in self.completed_messages:
            raise AssertionError(f"duplicate CQE msg={msg}")
        self.completed_messages.add(msg)
        attrs.update(msg=msg)
        self.sink.emit("rx_retire", "rx_completion", attrs=attrs)
        self.sink.emit("cqe", "rx_completion", attrs=attrs)
        self._message_complete_at[msg] = len(self.frame_records)


async def _continuous_scenario(dut):
    cfg = config_from_env()
    run_dir = Path(os.environ["E2_RUN_DIR"])
    # run_case.py has already created the evidence directory and manifest.
    run_dir.mkdir(parents=True, exist_ok=True)
    sink = EventSink(run_dir / "events.jsonl")
    tb = ContinuousTB(dut, sink, cfg)
    sink.emit("harness_created", "experiment_controller", attrs={"scenario": cfg["scenario"]})
    tb.messages = {}
    tb.message_payloads = {}
    await reset_dut(dut)
    await tb.initialize(cfg["initial_psn"])
    dut._log.info("E2 initialize returned")
    # Do not call start_background(): its unobservable consumers would race
    # the real-handshake observers below.  Only experiment-local tasks run.
    tb.start_background = lambda *a, **k: None
    cpu = E2eCpu(HOST_SESSION, NIC_SESSION)
    recovery_stopped = cfg["scenario"] == "negative_no_retry"
    stale_saved = None
    stale_reinjected = None
    stale_rejections = []
    timeout_recovery = False
    def runtime_stale_state(qpn):
        return json.loads(json.dumps({
            "report": cpu.runtime.caches[qpn].report,
            "global_generation": cpu.runtime.last_report_generation,
            "deadline": cpu.runtime.deadlines.get(qpn),
            "deadline_armed": cpu.runtime.deadline_armed.get(qpn),
            "retry_requests": cpu.runtime.retry_requests,
        }))

    def reinject_saved_report(*, hole_pending):
        from openrdma_flow.retx.codec import decode
        path = run_dir / "stale-report-saved.json"
        file_bytes = path.read_bytes()
        transaction = json.loads(file_bytes)
        header_bytes = bytes.fromhex(transaction["report_header_hex"])
        header = decode("ReportHeader", header_bytes)
        holes = [decode("HoleEntry", bytes.fromhex(value))
                 for value in transaction["hole_entries_hex"]]
        notification = transaction["notification"]
        qpn = int(notification["qpn"])
        before = runtime_stale_state(qpn)
        duplicate_before = cpu.runtime.stats.get("duplicate_report", 0)
        identity = {
            "report_generation": int(header["report_generation"]),
            "newer_report_generation": int(before["global_generation"]),
            "saved_sha256": hashlib.sha256(file_bytes).hexdigest(),
            "header_sha256": hashlib.sha256(header_bytes).hexdigest(),
            "hole_entries_hex": transaction["hole_entries_hex"],
            "notification": notification,
            "hole_pending": hole_pending,
            "runtime_before": before,
            "scope": "older already-seen report generation; same epoch and session",
        }
        tb.sink.emit("stale_report_reinjected", "cpu_runtime_disk_read", attrs=identity)
        accepted_flag = cpu.runtime.ingest_report({
            "version": 1, "qpn": qpn,
            "qp_epoch": int(notification["qpEpoch"]),
            "report_generation": int(notification["reportGeneration"]),
            "report_byte_length": int(notification["reportByteLength"]),
            "nic_session_id": int(notification["nicSessionId"]),
        }, header_bytes, holes)
        after = runtime_stale_state(qpn)
        result = {**identity, "accepted": accepted_flag,
                  "new_retry_requests": len(after["retry_requests"]) - len(before["retry_requests"]),
                  "duplicate_report_count": cpu.runtime.stats.get("duplicate_report", 0),
                  "runtime_after": after}
        tb.sink.emit("stale_report_rejected", "cpu_runtime", attrs=result)
        if accepted_flag or before != after:
            raise AssertionError("stale report changed active runtime state or retry requests")
        if result["duplicate_report_count"] != duplicate_before + 1:
            raise AssertionError("stale report did not traverse production duplicate gate")
        return result

    cfg["poll_qpn"] = cfg["qps"][0]
    sink.emit("measurement_begin", "experiment_controller", attrs={
        "messages": cfg["count"], "scope": cfg["source_boundary"],
        "checkpoint_messages": CHECKPOINT,
    })

    def drop_plan(frame):
        msg = frame.request_id
        scenario = cfg["scenario"]
        if frame.traffic_class != 0 or msg not in tb.messages:
            return False
        message = tb.messages[msg]
        # Original wire loss is planned by message ordinal.  Retries are not
        # selected by this function, so a retry can genuinely recover a hole.
        scenario_msg = msg if scenario != "one_shot" else 1
        if scenario == "runtime_scan":
            # One predeclared loss per run; runtime delay is the only scan axis.
            return msg == 1 and frame.psn == message["psns"][0]
        if scenario in {"no_loss", "dma_reverse", "dma_delay",
                        "one_shot", "reuse",
                        "duplicate", "out_of_window"}:
            return False
        if scenario == "stale_report" or scenario == "stale_report_active":
            return msg == 1 and frame.psn == message["psns"][0]
        if scenario in {"single_loss", "concurrent_retry", "report_delay", "response_delay"}:
            selected = msg in (1, CHECKPOINT + 1) if scenario == "concurrent_retry" else msg == 1
            return selected and frame.psn == message["psns"][0]
        if scenario == "negative_no_retry":
            return msg == 1
        if scenario == "burst_loss":
            # Uniform 128 B messages are single-packet: use consecutive
            # messages as a contiguous PSN burst. Mixed-size mode keeps the
            # original in-message burst plan.
            if not os.environ.get("E2_ALL_SIZES", "0") == "1":
                return 3 <= msg < 3 + cfg["burst_size"] and frame.psn == message["psns"][0]
            eligible = [number for number, item in tb.messages.items()
                        if len(item["psns"]) >= cfg["burst_size"]]
            if not eligible:
                return False
            target = min(eligible)
            cfg["burst_target_msg"] = target
            return msg == target and int.from_bytes(frame.data[50:53], "big") in message["psns"][:cfg["burst_size"]]
        if scenario == "tail_loss":
            return msg == cfg["count"] and frame.is_last == 1
        raise AssertionError(scenario)

    old_route = tb._route_channel
    stale_frames = []

    async def route_channel(channel):
        # Keep E2eTB's real frame capture, but make every fault/delivery visible.
        while True:
            frame = await tb._capture_frame(channel)
            tb.frames.append((channel, frame))
            should_drop = drop_plan(frame)
            if should_drop:
                tb.inject(cfg["scenario"], frame)
                tb.dropped.append(frame)
                tb.note_frame(channel, frame, delivered=False)
                continue
            if cfg["scenario"] == "out_of_window" and frame.request_id == 1 and frame.traffic_class == 0:
                # Keep msg1's original delivery; the stale occurrence is sent
                # only after msg2 has been accepted.
                stale_frames.append((channel, frame))
                tb.inject("out_of_window_duplicate", frame, planned=True)
                await tb._send_frame(channel, frame.data)
                tb.delivered.append((channel, frame))
                tb.note_frame(channel, frame, delivered=True)
                continue
            if cfg["scenario"] == "out_of_window" and frame.request_id == 2 and frame.traffic_class == 0 and stale_frames:
                # Deliver msg2 first, then the stale msg1 bytes. This keeps
                # msg1's real original path intact and isolates the rejection.
                await tb._send_frame(channel, frame.data)
                tb.delivered.append((channel, frame))
                tb.note_frame(channel, frame, delivered=True)
                stale_channel, stale = stale_frames.pop(0)
                await tb._send_frame(stale_channel, stale.data)
                tb.delivered.append((stale_channel, stale))
                tb.sink.emit("network_arrival", "fault_injector", attrs={
                    "msg": 1, "qp": tb.messages[1]["qpn"], "psn": stale.psn,
                    "wire_psn": stale.psn, "index": 1000000, "occurrence": 1,
                    "bytes": len(stale.data), "frame_sha256": payload_digest(stale.data),
                    "fault_kind": "out_of_window_duplicate",
                })
                continue
            await tb._send_frame(channel, frame.data)
            tb.delivered.append((channel, frame))
            tb.note_frame(channel, frame, delivered=True)
            if cfg["scenario"] == "duplicate" and frame.request_id == 1 and frame.traffic_class == 0:
                # The duplicate is the identical real wire bytes injected again.
                tb.inject("duplicate", frame, planned=True)
                await tb._send_frame(channel, frame.data)
                tb.note_frame(channel, frame, delivered=True, occurrence=1)

    tb._tasks = [cocotb.start_soon(route_channel(i)) for i in range(4)]

    # Real RX DMA payload/completion paths.  The standard service appends to
    # dma_writes but does not expose payloads individually, so this observer
    # reconstructs them from actual request/payload/completion handshakes.
    async def dma_lane(lane):
        while True:
            while not await tb.dma_requests[lane].not_empty():
                await RisingEdge(tb.clock)
            from openrdma_flow_tb.rx.model.types import RxDmaPayloadBeat, RxDmaWriteRequest
            request = RxDmaWriteRequest.unpack(await pipe_get(
                tb.dma_requests[lane], tb.clock, cycles=4_000_000))
            data = bytearray()
            while len(data) < int(request.bytes):
                beat = RxDmaPayloadBeat.unpack(await pipe_get(
                    tb.dma_payloads[lane], tb.clock, cycles=4_000_000))
                valid = int(beat.be).bit_count()
                data += int(beat.data).to_bytes(32, "little")[:valid]
            tb.dma_writes.append((request, bytes(data)))
            tb.observe_dma_request(request, bytes(data))
            if cfg["scenario"] == "dma_reverse" and int(request.globalSeq) < 7:
                # Hold earlier global sequences while later real requests can
                # complete first. The final request has no successor and must
                # complete normally to avoid a harness-created deadlock.
                await tb.wait_for(lambda: any(
                    int(other.globalSeq) > int(request.globalSeq)
                    for other, _data in tb.dma_writes
                ), "later DMA request before held completion", cycles=10_000)
            if cfg["dma_latency_cycles"]:
                for _ in range(cfg["dma_latency_cycles"]):
                    await RisingEdge(tb.clock)
            await pipe_put(tb.dma_completions[lane], tb.clock, RxDmaCompletion(
                globalSeq=int(request.globalSeq), epoch=int(request.epoch),
                lane=lane, success=1,
            ), cycles=4_000_000)
            record = next(item for item in tb.dma_request_records
                          if int(item["global_seq"]) == int(request.globalSeq))
            tb.sink.emit("rx_dma_cpl", f"rx_dma_request{lane}", attrs={
                **record, "completion_handshake": True,
            })
            tb.dma_completed[int(request.globalSeq)] = int(request.psn)

    tb._tasks.extend(cocotb.start_soon(dma_lane(i)) for i in range(4))

    async def observe_outputs():
        from openrdma_flow_tb.rx.model.types import RxCompletion, RxFeedback
        from openrdma_flow_tb.tx.model.m3 import TxCommit, TxEgressEvent
        from openrdma_flow_tb.rx.bfm.common import pipe_get
        while True:
            if await tb.tx_commit.not_empty():
                commit = TxCommit.unpack(await pipe_get(
                    tb.tx_commit, tb.clock, cycles=4_000_000))
                tb.commits.append(commit)
                msg = int(commit.requestId)
                kind = "retry_commit" if int(commit.trafficClass) == 1 else "tx_commit"
                attrs = {
                    "msg": msg, "qp": tb.messages[msg]["qpn"], "psn": int(commit.psn),
                    "packet_index": int(commit.packetIndex), "index": int(commit.packetIndex),
                    "traffic_class": int(commit.trafficClass),
                    "request_id": msg,
                }
                tb.sink.emit(kind, "m3_commit", attrs=attrs)
                if kind == "retry_commit":
                    # M3 accepted the M11-originated descriptor into its retry
                    # input.  It is not SENT until the result endpoint below.
                    tb.sink.emit("retry_admit", "m11_to_m3_bridge", attrs=attrs)
            if await tb.tx_egress.not_empty():
                egress = TxEgressEvent.unpack(await pipe_get(
                    tb.tx_egress, tb.clock, cycles=4_000_000))
                tb.egress.append(egress)
                msg = int(egress.requestId)
                eof_name = "retry_tx_eof" if int(egress.trafficClass) == 1 else "tx_eof"
                tb.sink.emit(eof_name, "m3_egress", attrs={
                    "msg": msg, "qp": tb.messages[msg]["qpn"], "psn": int(egress.psn),
                    "packet_index": int(egress.packetIndex), "index": int(egress.packetIndex),
                    "traffic_class": int(egress.trafficClass),
                })
            if await tb.rx_feedback.not_empty():
                feedback = RxFeedback.unpack(await pipe_get(
                    tb.rx_feedback, tb.clock, cycles=4_000_000))
                tb.feedback.append(feedback)
                tb.sink.emit("retry_decision", "rx_feedback_observer", attrs={
                    "index": int(feedback.triggerPsn),
                    "qp": int(feedback.qpn), "kind": int(feedback.kind),
                    "ack_psn": int(feedback.ackPsn), "sack_base": int(feedback.sackBase),
                    "sack_bitmap": int(feedback.sackBitmap), "trigger_psn": int(feedback.triggerPsn),
                })
            if await tb.cqe.not_empty():
                tb.note_completion(RxCompletion.unpack(await pipe_get(
                    tb.cqe, tb.clock, cycles=4_000_000)))
            if await tb.rx_errors.not_empty():
                from openrdma_flow_tb.rx.model.types import RxError
                error = RxError.unpack(await pipe_get(
                    tb.rx_errors, tb.clock, cycles=4_000_000))
                tb.errors.append(error)
                tb.sink.emit("rx_error", "rx_errors", attrs={
                    "error": str(error), "qp": int(error.qpn), "psn": int(error.psn),
                    "code": int(error.code), "index": int(error.psn),
                })
            if await tb.retx_result.not_empty():
                result = unpack_named("result", await pipe_get(
                    tb.retx_result, tb.clock, cycles=4_000_000))
                tb.retx_results.append(result)
                attrs = {
                    "msg": next((m for m, item in tb.messages.items()
                                 if int(result["psn"]) in item["psns"]
                                 and int(result["qpn"]) == item["qpn"]), int(result["psn"])),
                    "qp": int(result["qpn"]),
                    "psn": int(result["psn"]), "status": int(result["status"]),
                    "request_id": int(result["retryRequestId"]),
                    "index": int(result["retryRequestId"]),
                    "result_sequence": int(result["resultSequence"]),
                    "report_generation": int(result["reportGeneration"]),
                }
                event_name = "retry_sent" if int(result["status"]) == 2 else "retry_result"
                tb.sink.emit(event_name, "m11_result", attrs=attrs)
                cpu.on_result(result)
            if await tb.retx_release.not_empty():
                release = unpack_named("release", await pipe_get(
                    tb.retx_release, tb.clock, cycles=4_000_000))
                tb.retx_releases.append(release)
                matches = [msg for msg, item in tb.messages.items()
                           if int(release["psn"]) in item["psns"] and item["qpn"] == int(release["qpn"])]
                msg = matches[0] if len(matches) == 1 else None
                record = {
                    "action": "release", "resource": "m9_journal",
                    "qp": int(release["qpn"]), "qp_epoch": int(release["qpEpoch"]),
                    "psn": int(release["psn"]), "record_handle": int(release["recordHandle"]),
                    "index": int(release["psn"]),
                    "msg": msg, "physical_retirement_observed": False,
                }
                tb.release_records.append(record)
                tb.sink.emit("lifecycle", "m9_release", attrs=record)
            for auxiliary in (tb.rx_tx_feedback, tb.rx_ecn, tb.rx_credit, tb.on_demand_out):
                if await auxiliary.not_empty():
                    await pipe_get(auxiliary, tb.clock, cycles=4_000_000)
            await RisingEdge(tb.clock)

    tb._tasks.append(cocotb.start_soon(observe_outputs()))
    if tb.m6_trace is not None:
        async def trace_m6():
            while True:
                tb.m6_trace.sample()
                await RisingEdge(tb.clock)
        tb._tasks.append(cocotb.start_soon(trace_m6()))
    # The original background was not started, so all tasks in this list are
    # the explicit route/dma/observer tasks above.
    for _ in range(20):
        await RisingEdge(tb.clock)

    results_consumed = 0
    checkpoint_events = {}
    checkpoint_done = False
    try:
        for index in range(cfg["count"]):
            msg = index + 1
            qpn = cfg["qps"][index % len(cfg["qps"])]
            slot = cfg["qp_slots"][index % len(cfg["qp_slots"])]
            address = MSG_A_ADDR + index * ADDRESS_STRIDE
            # PSNs are assigned per packet, not per message.  Multi-packet
            # messages consume their full packet count before the next start.
            psn = (cfg["initial_psn"] + sum(
                item["packet_count"] for item in tb.messages.values() if item["qpn"] == qpn
            )) & 0xFFFFFF
            length = cfg["sizes"][index % len(cfg["sizes"])]
            address = MSG_A_ADDR + index * ADDRESS_STRIDE
            payload = payload_bytes(length, cfg["seed"] + msg)
            context = make_context(msg, qpn, psn, length, address, slot)
            packets = packetize(context, payload)
            tb.messages[msg] = {
                "qpn": qpn, "slot": slot, "psns": [int(p.descriptor.psn) for p in packets],
                "last_psn": int(packets[-1].descriptor.psn), "payload": payload,
                "address": address, "packet_count": len(packets),
            }
            tb.message_payloads[msg] = payload
            tb.remember_message(msg, qpn, address, payload)
            tb.note_context(context, msg, payload)
            # Lifecycle events are actual input-slot assignments and observed
            # M9 releases below, not invented allocate/retire ports.
            tb.sink.emit("lifecycle", "experiment_context_input", attrs={
                "action": "allocate_input_slot", "resource": "input_slot",
                "msg": msg, "qp": qpn, "slot": slot, "generation": index // len(cfg["qp_slots"]),
                "psn": psn, "payload_bytes": length,
            })
            beats = message_beats(payload, msg)
            await pipe_put(tb.tx_context, tb.clock, context.pack(), cycles=4_000_000)
            for beat_index, beat in enumerate(beats):
                await pipe_put(tb.tx_payload, tb.clock, beat.pack(), cycles=4_000_000)
                # The E2E journal has 16 packet slots.  For messages larger
                # than that window, throttle only on real releases of already
                # committed packets; this is explicit production backpressure.
                if len(beats) > 16 and beat_index in {3, 7, 11, 15, 19, 23, 27, 31, 35, 39}:
                    # Wait for actual release of every packet already
                    # observable in M3 before submitting more payload.  This
                    # deliberately caps in-flight packets below the 16-slot
                    # journal even for a 22-packet message.
                    await tb.wait_for(lambda: all(
                        any(int(release["psn"]) == psn for release in tb.retx_releases)
                        for psn in tb.messages[msg]["psns"][:beat_index // 2 + 1]
                    ), "bounded large-message journal drain", cycles=100_000)
            recovery_needed = (not recovery_stopped and cfg["scenario"] == "runtime_scan"
                               and msg == 1) or (
                not recovery_stopped and cfg["scenario"] not in {
                "no_loss", "duplicate", "out_of_window", "dma_reverse", "dma_delay",
                "stale_report", "one_shot", "reuse", "runtime_scan",
            } and not (cfg["scenario"] == "single_loss" and msg != 1))
            if cfg["scenario"] in {"stale_report", "stale_report_active"}:
                recovery_needed = msg == 1
            timeout_recovery = cfg["scenario"] == "runtime_scan" and msg == 1
            if cfg["scenario"] in {"stale_report", "stale_report_active"} and msg == 1:
                # Capture a genuine hole-bearing NIC report, its notification,
                # and exact host-ABI bytes.  Do not fabricate an old header.
                for _attempt in range(8):
                    if tb.dropped:
                        for _settle in range(200):
                            await RisingEdge(tb.clock)
                        try:
                            stale_saved = await tb.poll_report(qpn=qpn)
                        except Exception:
                            stale_saved = None
                        if stale_saved is not None:
                            header, holes, notification = stale_saved
                            if int(header["hole_count"]) == 1 and int(holes[0]["psn"]) == int(header["outstanding_base"]):
                                break
                    if _attempt < 7:
                        for _settle in range(200):
                            await RisingEdge(tb.clock)
                if stale_saved is None or int(stale_saved[0]["hole_count"]) != 1 or int(stale_saved[1][0]["psn"]) != int(stale_saved[0]["outstanding_base"]):
                    raise AssertionError("stale-report capture did not observe the real lost first packet")
                header, holes, notification = stale_saved
                from openrdma_flow.retx.codec import encode
                transaction = {
                    "evidence_version": 2,
                    "header": header, "holes": holes, "notification": notification,
                    "report_header_hex": encode("ReportHeader", header).hex(),
                    "hole_entries_hex": [encode("HoleEntry", hole).hex() for hole in holes],
                    "capture_cycle": cocotb_clock_cycles(),
                }
                saved_path = run_dir / "stale-report-saved.json"
                saved_path.write_text(json.dumps(transaction, sort_keys=True, indent=2) + "\n")
                tb.sink.emit("stale_report_saved", "nic_report_archive", attrs={
                    "evidence_version": 2, "report_generation": int(header["report_generation"]),
                    "saved_sha256": sha256_file(saved_path), "transaction": transaction,
                })
                # gen1 is genuinely accepted before gen2 so the later injection
                # exercises an old previously-seen report, not a fabricated age.
                assert cpu.ingest(header, holes, notification) == []
                tb.sink.emit("report_ingested", "cpu_runtime", attrs={
                    "report_generation": int(header["report_generation"]), "accepted": True,
                })
                if cfg["scenario"] == "stale_report_active":
                    newer = await tb.poll_report(qpn=qpn)
                    if int(newer[0]["report_generation"]) <= int(header["report_generation"]):
                        raise AssertionError("active stale test lacks a newer real generation")
                    if [int(h["psn"]) for h in newer[1]] != [int(h["psn"]) for h in holes]:
                        raise AssertionError("lost PSN no longer pending before stale injection")
                    assert cpu.ingest(*newer) == []
                    tb.sink.emit("report_ingested", "cpu_runtime", attrs={
                        "report_generation": int(newer[0]["report_generation"]), "accepted": True,
                    })
                    if tb.completed_messages:
                        raise AssertionError("active injection was postponed until after CQE")
                    stale_rejections.append(reinject_saved_report(hole_pending=True))
            if recovery_needed:
                # The first packet may be the only packet in its message, so
                # there is no guaranteed RX feedback after a drop.  The M9
                # snapshot plus runtime timeout is the discovery path.
                if cfg["scenario"] != "no_loss":
                    for _ in range(200):
                        await RisingEdge(tb.clock)
                origin = cpu.runtime.now_ns
                requests = []
                timeout_recovery = cfg["scenario"] == "runtime_scan"
                timeout_evidence = []
                holes_expected = None
                # Use the same sequence as the validated E2E timeout tests:
                # ingest a first report to arm/cache metadata, then poll fresh
                # reports while virtual time crosses the armed deadline.
                for step in range(5):
                    if timeout_recovery and step > 0:
                        # Keep every real report fresh, but call the production
                        # deadline service only after the configured software
                        # runtime delay. Before that call, service() must not
                        # have emitted a timeout request. This is a scan of
                        # software dispatch latency, not an RTL timeout change.
                        cpu.runtime.now_ns = (origin + cfg["runtime_delay_ns"]
                                              if step < 4 else origin + TIMEOUT_NS + cfg["runtime_delay_ns"])
                    else:
                        cpu.runtime.now_ns = origin + step * (TIMEOUT_NS // 4)
                    cfg["poll_qpn"] = qpn
                    report = await tb.poll_report()
                    header, holes, notification = report
                    before_ingest = list(cpu.runtime.retry_requests)
                    ingest_requests = cpu.ingest(header, holes, notification)
                    # ingest() may execute the normal report-driven policy.
                    # A timeout scan must wait for the deadline service seam,
                    # so assert that no retry was requested before dispatch.
                    if timeout_recovery and ingest_requests:
                        raise AssertionError("runtime scan retry bypassed deadline service")
                    requests.extend(ingest_requests)
                    if timeout_recovery:
                        # The production runtime is rearmed only on ACK progress;
                        # polling must leave the original 64us deadline intact.
                        deadline = cpu.runtime.deadlines.get(qpn)
                        armed = bool(cpu.runtime.deadline_armed.get(qpn))
                        if not armed or deadline != origin + TIMEOUT_NS:
                            raise AssertionError(
                                f"runtime scan deadline changed by polling: {deadline} armed={armed}")
                    service_requests = cpu.runtime.service()
                    requests.extend(service_requests)
                    timeout_evidence.append({
                        "step": step, "now_ns": cpu.runtime.now_ns,
                        "runtime_delay_ns": cfg["runtime_delay_ns"],
                        "deadline_ns": cpu.runtime.deadlines.get(qpn),
                        "deadline_armed": bool(cpu.runtime.deadline_armed.get(qpn)),
                        "needs_refresh": bool(cpu.runtime.caches[qpn].needs_refresh),
                        "report_generation": int(header["report_generation"]),
                        "ingest_request_count": len(ingest_requests),
                        "service_request_count": len(service_requests),
                        "request_count": len(requests),
                        "request_psns": [int(request["psn"]) for request in requests],
                        "timeout_expired": cpu.runtime.now_ns >= origin + TIMEOUT_NS,
                    })
                    tb.sink.emit("runtime_service", "cpu_runtime", attrs={
                        "qpn": qpn, **timeout_evidence[-1],
                    })
                    if timeout_recovery and service_requests:
                        if not service_requests or any(
                                int(request["trigger_reason"]) != 3 for request in service_requests):
                            raise AssertionError("runtime scan did not use timeout trigger 3")
                        break
                if timeout_recovery:
                    if not requests or len(requests) != 1:
                        raise AssertionError(f"runtime scan requires exactly one timeout request: {timeout_evidence}")
                    cfg["runtime_scan_evidence"] = timeout_evidence
                    tb.sink.emit("runtime_scan_result", "experiment_controller", attrs={
                        "qpn": qpn, "runtime_delay_ns": cfg["runtime_delay_ns"],
                        "timeout_ns": TIMEOUT_NS, "deadline_ns": origin + TIMEOUT_NS,
                        "recovery_latency_ns": cpu.runtime.now_ns - origin,
                        "request_count": len(requests), "trigger_reason": 3,
                        "psn": int(requests[0]["psn"]),
                    })
                for request in requests:
                    if cfg["response_delay_cycles"]:
                        for _ in range(cfg["response_delay_cycles"]):
                            await RisingEdge(tb.clock)
                    bits, _entry = cpu.retry_bits(request)
                    tb.sink.emit("retry_fetch", "m11_replay_fetch_request", attrs={
                        "msg": request["expected_request_id"], "qp": int(request["qpn"]),
                        "psn": int(request["psn"]), "record_handle": int(request["record_handle"]),
                        "index": int(request["retry_request_id"]),
                        "retry_request_id": int(request["retry_request_id"]),
                        "trigger_reason": int(request["trigger_reason"]),
                    })
                    await pipe_put(tb.retry_in, tb.clock, bits, cycles=4_000_000)
                if timeout_recovery:
                    # The timeout service is one point in software virtual
                    # time. Wait for that exact lost packet's real retry
                    # arrival before ingesting msg2; otherwise a later QP
                    # report can legitimately include both outstanding PSNs.
                    psn = int(requests[0]["psn"])
                    await tb.wait_for(lambda: any(
                        int(frame.psn) == psn and frame.traffic_class == 1
                        for frame in tb.dropped + [
                            frame for _channel, frame in tb.frames
                            if frame.traffic_class == 1]
                    ), "runtime-scan retry wire arrival before successor", cycles=100_000)
            if (not timeout_recovery and cfg["scenario"] in {
                "single_loss", "concurrent_retry", "burst_loss", "tail_loss",
                "negative_no_retry", "report_delay", "response_delay", "stale_report"}):
                await tb.wait_for(lambda: all(any(
                    int(release["psn"]) == psn for release in tb.retx_releases
                ) for psn in tb.messages[msg]["psns"]),
                    "post-recovery M9 releases", cycles=100_000)
            if msg == CHECKPOINT:
                checkpoint_done = True
                checkpoint_events = {
                    "message": msg, "events": sink._seq, "injections": len(tb.injections),
                    "dropped_frames": len(tb.dropped), "commits": len(tb.commits),
                    "delivered_frames": len(tb.delivered), "completed": len(tb.completed_messages),
                    "releases": len(tb.retx_releases),
                }
                (run_dir / "checkpoint.json").write_text(json.dumps(checkpoint_events, indent=2) + "\n")
                dut._log.info(f"E2 checkpoint: {checkpoint_events}")
                if msg == cfg["count"]:
                    break
            if msg % 64 == 0:
                dut._log.info(f"E2 progress {msg}/{cfg['count']}: commits={len(tb.commits)} "
                              f"delivered={len(tb.delivered)} dropped={len(tb.dropped)} "
                              f"releases={len(tb.retx_releases)}")

        # Drain the real terminal obligations, not a fabricated success marker.
        await tb.wait_for(lambda: len(tb.commits) >= sum(
            item["packet_count"] for item in tb.messages.values()
        ) + sum(tb.retry_packet_counts.values()), "all M3 commits", cycles=500_000)
        expected_terminal = 0 if cfg["scenario"] == "negative_no_retry" else cfg["count"]
        await tb.wait_for(lambda: len(tb.completed_messages) >= expected_terminal,
                          "terminal CQE set", cycles=500_000)
        if os.environ.get("E2_M6_TRACE") == "1":
            # Drain the independent store retirement handshake after CQE; CQE
            # alone does not guarantee that M9 has consumed every retired ACK.
            for _ in range(200):
                await RisingEdge(tb.clock)
        if not recovery_stopped:
            # Final reports prove that every planned hole was actually cleared.
            for qpn in cfg["qps"]:
                cfg["poll_qpn"] = qpn
                final = await tb.poll_report()
                assert final is not None
                header, holes, notification = final
                assert cpu.ingest(header, holes, notification) == []
        if cfg["scenario"] in {"stale_report", "stale_report_active"}:
            stale_rejections.append(reinject_saved_report(hole_pending=False))
            (run_dir / "stale-report-reinjection.json").write_text(json.dumps({
                "evidence_version": 2, "saved": "stale-report-saved.json",
                "active_reinjection": cfg["scenario"] == "stale_report_active",
                "result": stale_rejections[-1], "rejections": stale_rejections,
            }, sort_keys=True, indent=2) + "\n")
        if cfg["scenario"] == "negative_no_retry":
            assert len(tb.completed_messages) < cfg["count"]
            assert tb.dropped
        else:
            assert len(tb.completed_messages) == cfg["count"]
            release_packet_identities = [(int(r["recordHandle"]), int(r["psn"]))
                                         for r in tb.retx_releases]
            assert len(release_packet_identities) == len(set(release_packet_identities))
            assert len(tb.retx_releases) == sum(item["packet_count"] for item in tb.messages.values())
        expected_errors = [RxError(qpn=7, psn=cfg["initial_psn"], code=3)] if cfg["scenario"] == "out_of_window" else []
        stale_injections = [item for item in tb.injections if item["reason"] == "out_of_window_duplicate"]
        if cfg["scenario"] == "out_of_window" and len(stale_injections) != 1:
            raise AssertionError("out-of-window control did not inject exactly one stale occurrence")
        assert len(tb.errors) == len(expected_errors) and all(
            int(actual.qpn) == int(wanted.qpn) and int(actual.psn) == int(wanted.psn)
            and int(actual.code) == int(wanted.code)
            for actual, wanted in zip(tb.errors, expected_errors)
        ), tb.errors
        sink.emit("measurement_end", "experiment_controller", attrs={
            "messages": cfg["count"], "terminal_messages": len(tb.completed_messages),
            "dropped_frames": len(tb.dropped), "retry_commits": sum(tb.retry_packet_counts.values()),
            "terminal": "EXPECTED_INCOMPLETE" if recovery_stopped else "ALL_MESSAGES_COMPLETE",
        })
        sink.emit("terminal_state", "experiment_controller", attrs={
            "expected": "EXPECTED_INCOMPLETE" if recovery_stopped else "ALL_MESSAGES_COMPLETE",
            "actual": "EXPECTED_INCOMPLETE" if recovery_stopped else "ALL_MESSAGES_COMPLETE",
            "messages_accepted": cfg["count"], "messages_completed": len(tb.completed_messages),
            "dropped_frames": len(tb.dropped), "faults_injected": len(tb.injections),
            "release_records": len(tb.retx_releases),
            "scope": cfg["source_boundary"],
        })
    finally:
        sink.close()
        await tb.stop_background()
        if tb.m6_trace is not None:
            tb.m6_trace.close()
        # Write actual observations even when the cocotb assertion/checker
        # fails.  The independent oracle will reject inconsistencies.
        (run_dir / "observed.json").write_text(json.dumps({
            "config": cfg, "messages": len(tb.messages), "completed": len(tb.completed_messages),
            "dropped_frames": len(tb.dropped), "delivered_frames": len(tb.delivered),
            "commits": len(tb.commits), "releases": len(tb.retx_releases),
            "injections": tb.injections, "frames": tb.frame_records,
            "dma_requests": tb.dma_request_records,
            "checkpoint": checkpoint_events, "checkpoint_done": checkpoint_done,
            "runtime_stats": cpu.runtime.stats,
            "retry_results": tb.retx_results,
        }, indent=2) + "\n")


@cocotb.test(timeout_time=2_000_000_000, timeout_unit="ns")
async def test_continuous_reliability(dut):
    try:
        await _continuous_scenario(dut)
    except BaseException:
        import traceback
        traceback.print_exc()
        raise
