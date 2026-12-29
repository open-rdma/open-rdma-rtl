"""Unit tests for the frozen first-party full-WQE B0/B1 model.

Run from the repository root with the shared Python path and the pinned
cocotb-2 interpreter:
  PYTHONPATH=shared/python /home/ziheng/.venvs/rdma-cocotb2/bin/python3 \
      -m unittest discover -s experiments/submission -p test_wqe_model.py -v
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import unittest

from openrdma_flow_tb.evidence import aggregate_events
from model_wqe import (
    MAGIC, NIC_DECODE_INSTRUCTIONS, PMTU_BYTES, PRODUCER_CONSTRUCTION_INSTRUCTIONS,
    SCHEMA_VERSION, WQE_SIZE, MemoryModel, RequestSpec, SimConfig, WQEError, Workload,
    compare_semantics, data_byte, dma_chunks, logical_payload, make_workload,
    pack_wqe, packet_payload_lengths, schema, semantic_request, simulate, unpack_wqe,
    validate_wqe_address,
)


def request(**changes: int) -> RequestSpec:
    values = dict(request_id=7, qpn=2, slot_id=9, debug_seq=3,
                  payload_length=300, pmtu=2, start_psn=0xABCDE1,
                  remote_addr=0x200000000000, remote_key=0xDEADBEEF,
                  local_addr=0x100000000040)
    values.update(changes)
    return RequestSpec(**values)


class CodecTests(unittest.TestCase):
    def test_frozen_size_schema_and_little_endian_magic(self) -> None:
        info = schema()
        self.assertEqual(info["size_bytes"], 128)
        self.assertEqual(info["alignment_bytes"], 8)
        self.assertFalse(info["standard_ib_wqe"])
        self.assertEqual(len(info["fields"]), 20)
        raw = pack_wqe(request())
        self.assertEqual(len(raw), 128)
        self.assertEqual(int.from_bytes(raw[:4], "little"), MAGIC)
        self.assertEqual(raw[4], SCHEMA_VERSION)
        self.assertEqual(raw[0x40:], bytes(64))

    def test_documented_field_offsets(self) -> None:
        spec = request()
        raw = pack_wqe(spec)
        self.assertEqual(int.from_bytes(raw[8:11], "little"), spec.qpn)
        word1 = int.from_bytes(raw[8:16], "little")
        self.assertEqual((word1 >> 24) & 0x3FFFF, spec.slot_id)
        self.assertEqual(int.from_bytes(raw[16:20], "little"), spec.payload_length)
        self.assertEqual((int.from_bytes(raw[20:24], "little") >> 0) & 7, spec.pmtu)
        self.assertEqual(int.from_bytes(raw[24:27], "little"), spec.start_psn)
        self.assertEqual(int.from_bytes(raw[32:40], "little"), spec.remote_addr)
        self.assertEqual(int.from_bytes(raw[40:48], "little"), spec.local_addr)

    def test_round_trip_preserves_semantics(self) -> None:
        for size in (64, 128, 1024, 4096, 16384):
            for pmtu in PMTU_BYTES:
                with self.subTest(size=size, pmtu=pmtu):
                    spec = request(payload_length=size, pmtu=pmtu)
                    decoded = unpack_wqe(pack_wqe(spec), expected=spec)
                    self.assertEqual(decoded, spec)
                    self.assertEqual(semantic_request(decoded), semantic_request(spec))

    def test_exact_shared_payload_function(self) -> None:
        self.assertEqual(data_byte(0), 0x47)
        self.assertEqual(data_byte(1), 0xE5)
        payload = logical_payload(0x1000, 4097)
        self.assertEqual(payload[:4], bytes((0x47, 0xE5, 0x83, 0x21)))
        self.assertEqual(len(payload), 4097)
        self.assertEqual(request(local_addr=0x1000, payload_length=4097).payload_sha256(),
                         __import__("hashlib").sha256(payload).hexdigest())

    def test_header_aware_packet_count(self) -> None:
        spec = request(payload_length=64, pmtu=4)
        self.assertEqual(spec.psn_count, 1)
        spec = request(payload_length=4069, pmtu=4)  # 4096 - 28 + 1
        self.assertEqual(spec.psn_count, 2)
        spec = request(payload_length=8153, pmtu=4)  # first + two continuations
        self.assertEqual(spec.psn_count, 3)

    def test_dma_chunks_match_shared_boundaries_and_digests(self) -> None:
        spec = request(payload_length=4097, local_addr=0x100000000F00)
        chunks = dma_chunks(spec)
        self.assertEqual([c["length"] for c in chunks], [256, 1024, 1024, 1024, 769])
        self.assertEqual([c["message_offset"] for c in chunks],
                         [0, 256, 1280, 2304, 3328])
        self.assertEqual([c["is_first"] for c in chunks], [1, 0, 0, 0, 0])
        self.assertEqual([c["is_last"] for c in chunks], [0, 0, 0, 0, 1])
        self.assertEqual(b"".join(logical_payload(c["physical_addr"], c["length"])
                                  for c in chunks), spec.payload())
        for chunk in chunks:
            self.assertEqual(chunk["remote_addr"],
                             spec.remote_addr + chunk["message_offset"])

    def test_semantic_records_are_deterministic_and_order_independent(self) -> None:
        spec = request()
        record = semantic_request(spec)
        without_digests = dict(record)
        without_digests.pop("control_sha256")
        without_digests.pop("payload_sha256")
        reordered = dict(reversed(list(without_digests.items())))
        import json
        import hashlib
        expected = hashlib.sha256(json.dumps(reordered, sort_keys=True,
                                             separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(record["control_sha256"], expected)


class CorruptionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = pack_wqe(request())

    def test_truncated_and_long_wqe(self) -> None:
        for size in (0, 1, 8, 64, 127, 129, 256):
            with self.subTest(size=size), self.assertRaises(WQEError):
                unpack_wqe(self.raw[:size] if size <= 128 else self.raw + bytes(size - 128))

    def test_wrong_type(self) -> None:
        for value in (None, "x" * 128, list(self.raw)):
            with self.subTest(value=type(value)), self.assertRaises(WQEError):
                unpack_wqe(value)

    def test_bad_magic_version_flags_and_reserved(self) -> None:
        mutations = [(0, "magic"), (4, "version"), (5, "flags"), (6, "reserved"),
                     (23, "reserved"), (24, "reserved"), (31, "reserved"),
                     (64, "reserved_tail")]
        for offset, label in mutations:
            with self.subTest(label=label, offset=offset):
                corrupted = bytearray(self.raw)
                corrupted[offset] ^= 1
                with self.assertRaises(WQEError):
                    unpack_wqe(corrupted)

    def test_each_integrity_word_is_checked(self) -> None:
        for offset in range(48, 56):
            corrupted = bytearray(self.raw)
            corrupted[offset] ^= 0x80
            with self.subTest(offset=offset), self.assertRaisesRegex(WQEError, "fingerprint"):
                unpack_wqe(corrupted)

    def test_semantic_field_corruption_fails_fingerprint(self) -> None:
        for offset in (8, 16, 20, 24, 27, 32, 40):
            corrupted = bytearray(self.raw)
            corrupted[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(WQEError):
                unpack_wqe(corrupted)

    def test_out_of_range_and_invalid_requests(self) -> None:
        invalid = [request(qpn=4), request(slot_id=16), request(pmtu=5),
                   request(payload_length=0), request(payload_length=(1 << 25) + 1),
                   request(request_id=65536), request(remote_key=-1),
                   request(start_psn=1 << 24), request(debug_seq=16),
                   request(local_addr=(1 << 64) - 1)]
        for spec in invalid:
            with self.subTest(spec=spec), self.assertRaises(WQEError):
                pack_wqe(spec)

    def test_expected_mismatch(self) -> None:
        with self.assertRaisesRegex(WQEError, "expected request"):
            unpack_wqe(self.raw, expected=request(request_id=8))

    def test_memory_alignment_initialization_and_overflow(self) -> None:
        memory = MemoryModel()
        with self.assertRaises(WQEError):
            memory.read(0, 1)
        memory.write(0x1000, b"abcd", alignment=4)
        self.assertEqual(memory.read(0x1000, 4), b"abcd")
        with self.assertRaises(WQEError):
            memory.read(0x1001, 1, alignment=4)
        with self.assertRaises(WQEError):
            memory.write(0x1001, b"x", alignment=4)
        with self.assertRaises(WQEError):
            memory.write((1 << 64) - 1, b"xx")
        with self.assertRaises(WQEError):
            memory.read(0x1000, 1, alignment=3)
        with self.assertRaises(WQEError):
            validate_wqe_address(0x1001)
        with self.assertRaises(WQEError):
            validate_wqe_address((1 << 64) - 4)


class WorkloadTests(unittest.TestCase):
    def test_required_matrix_is_accepted(self) -> None:
        for messages in (32, 128):
            for size in (64, 128, 1024, 4096, 16384):
                for qps in (1, 2, 4):
                    for outstanding in (1, 2, 4, 8):
                        for latency in (0, 20, 100):
                            for order in ("in_order", "reverse_batch"):
                                for stall in ("none", "bounded"):
                                    with self.subTest(messages=messages, size=size, qps=qps,
                                                      outstanding=outstanding, latency=latency,
                                                      order=order, stall=stall):
                                        config = SimConfig(messages=messages, payload_size=size,
                                                           qps=qps, dma_outstanding=outstanding,
                                                           dma_latency=latency, completion_order=order,
                                                           stall=stall)
                                        workload = make_workload(config)
                                        self.assertEqual(len(workload.specs), messages)
                                        self.assertEqual({s.qpn for s in workload.specs}, set(range(qps)))

    def test_qp_interleaving_slot_reuse_and_psn_allocation(self) -> None:
        workload = make_workload(SimConfig(messages=32, qps=4, payload_size=16384))
        self.assertEqual([s.qpn for s in workload.specs[:8]], [0, 1, 2, 3, 0, 1, 2, 3])
        self.assertEqual(len({s.slot_id for s in workload.specs}), 16)
        for qpn in range(4):
            qp_specs = [s for s in workload.specs if s.qpn == qpn]
            expected = 0
            for spec in qp_specs:
                self.assertEqual(spec.start_psn, expected)
                expected = (expected + spec.psn_count) & 0xFFFFFF
        self.assertGreater(workload.specs[0].psn_count, 1)

    def test_config_validation(self) -> None:
        invalid = [dict(messages=0), dict(messages=65537), dict(payload_size=0),
                   dict(qps=3), dict(dma_outstanding=3), dict(dma_latency=1),
                   dict(completion_order="random"), dict(stall="random"),
                   dict(stall_period=0), dict(pmtu=9), dict(wqe_base=0x1001),
                   dict(payload_base=0x000400000000), dict(payload_lane_offset=-1)]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(WQEError):
                make_workload(SimConfig(**changes))


class SimulationTests(unittest.TestCase):
    def run_sim(self, **changes: object):
        workload = make_workload(SimConfig(**changes))
        return simulate("B0", workload), workload

    def test_b0_b1_identical_semantics_and_shared_nic_schedule(self) -> None:
        workload = make_workload(SimConfig(messages=32, payload_size=4096, qps=2,
                                           dma_outstanding=4, dma_latency=20,
                                           completion_order="reverse_batch", stall="bounded"))
        b0 = simulate("B0", workload)
        b1 = simulate("B1", workload)
        self.assertTrue(compare_semantics(workload, workload))
        self.assertEqual(b0.semantic_requests, b1.semantic_requests)
        self.assertEqual(b0.dma_chunks, b1.dma_chunks)
        def shared(events):
            selected = [e for e in events if e["endpoint"].startswith(("nic.", "m0.", "m1.", "m3.", "harness"))]
            for event in selected:
                if event["event"] == "doorbell_accepted":
                    event["attrs"] = dict(event["attrs"])
                    event["attrs"].pop("producer", None)
            return selected
        self.assertEqual(shared(b0.events), shared(b1.events))
        self.assertEqual(b0.summary["measurement_cycles"], b1.summary["measurement_cycles"])
        self.assertEqual(b0.summary["steady_doorbell_ii_cycles"], b1.summary["steady_doorbell_ii_cycles"])
        for result in (b0, b1):
            self.assertEqual(aggregate_events(result.events)["status"], "PASS")
        self.assertEqual(b0.path, "B0")
        self.assertEqual(b1.path, "B1")

    def test_evidence_aggregator_accepts_events(self) -> None:
        result, _ = self.run_sim(messages=32, payload_size=1024)
        oracle = aggregate_events(result.events, clock_period_ns=2.0)
        self.assertEqual(oracle["status"], "PASS", oracle["errors"])
        self.assertEqual(oracle["messages"], {"accepted": 32, "payload_completed": 32,
                                              "committed": 32, "payload_bytes": 32768})
        self.assertEqual(result.evidence_aggregate()["status"], "PASS")
        seqs = [event["seq"] for event in result.events]
        self.assertEqual(seqs, list(range(len(seqs))))
        self.assertTrue(all(event["time_unit"] == "cycle" for event in result.events))

    def test_control_accounting_is_explicit(self) -> None:
        result, workload = self.run_sim(messages=32, payload_size=4096, qps=4,
                                        dma_latency=100, completion_order="reverse_batch")
        ops = result.summary["control_operations"]
        self.assertEqual(ops["host.cpu:source_instruction"]["count"], 32 * 20)
        self.assertEqual(ops["host.cpu:wqe_store"]["count"], 32 * 16)
        self.assertEqual(ops["host.cpu:wqe_store"]["bytes"], 32 * 128)
        self.assertEqual(ops["host.cpu:dbrec_store"]["count"], 32)
        self.assertEqual(ops["host.cpu:doorbell_store"]["count"], 32)
        self.assertEqual(ops["nic.wqe_fetch:dependent_read"]["count"], 32 * 8)
        self.assertEqual(ops["nic.wqe_fetch:dependent_read"]["bytes"], 32 * 128)
        self.assertEqual(ops["nic.decode:decode_instruction"]["count"], 32 * 8)
        self.assertEqual(ops["host.cpu:host_transfer"]["count"], 32)
        self.assertEqual(ops["host.cpu:host_transfer"]["bytes"], 32 * 128)
        self.assertNotIn("host.cpu:gpu_transfer", ops)
        self.assertEqual(result.summary["control_instruction_counts"]["producer_construction_total"],
                         32 * PRODUCER_CONSTRUCTION_INSTRUCTIONS)
        self.assertEqual(result.summary["control_instruction_counts"]["nic_decode_total"],
                         32 * NIC_DECODE_INSTRUCTIONS)
        # Both paths must NIC-fetch the whole WQE, regardless of producer.
        gpu = simulate("B1", workload)
        gpu_ops = gpu.summary["control_operations"]
        self.assertEqual(gpu_ops["nic.wqe_fetch:dependent_read"]["bytes"], 32 * 128)
        self.assertEqual(gpu_ops["device.gpu:wqe_store"]["bytes"], 32 * 128)
        self.assertEqual(gpu_ops["device.gpu:gpu_transfer"]["bytes"], 32 * 128)
        self.assertEqual(gpu.summary["control_bytes_per_request"]["host_transfer"], 0)
        self.assertEqual(gpu.summary["control_bytes_per_request"]["gpu_transfer"], 128)
        self.assertEqual(gpu_ops["nic.wqe_fetch:dependent_read"]["count"], 32 * 8)

    def test_full_wqe_fetch_decode_and_payload_events(self) -> None:
        result, workload = self.run_sim(messages=1, payload_size=64, dma_latency=0,
                                        stall="none")
        kinds = [event["event"] for event in result.events]
        self.assertEqual(kinds.count("doorbell_accepted"), 1)
        self.assertEqual(kinds.count("request_accepted"), 1)
        self.assertEqual(kinds.count("dma_req_first"), 1)
        self.assertEqual(kinds.count("dma_req_last"), 1)
        self.assertEqual(kinds.count("dma_cpl_first"), 1)
        self.assertEqual(kinds.count("dma_cpl_last"), 1)
        self.assertEqual(kinds.count("payload_first"), 1)
        self.assertEqual(kinds.count("payload_last"), 1)
        self.assertEqual(kinds.count("tx_commit"), 1)  # 64 B is one packet
        self.assertTrue(any(e["event"] == "doorbell_accepted"
                            and e["endpoint"] == "m0.decoder_input" for e in result.events))
        self.assertTrue(any(e["event"] == "request_accepted"
                            and e["endpoint"] == "m0.request_output" for e in result.events))
        # Request acceptance is after eight fetches and eight decode cycles.
        doorbell = next(e["time"] for e in result.events if e["event"] == "doorbell_accepted")
        accepted = next(e["time"] for e in result.events if e["event"] == "request_accepted")
        self.assertEqual(accepted - doorbell, 15)  # same-cycle first fetch + 7 fetch + 8 decode
        self.assertEqual(result.memory.read(workload.specs[0].local_addr, 64),
                         workload.specs[0].payload())

    def test_canonical_event_endpoints_and_fingerprints(self) -> None:
        workload = make_workload(SimConfig(messages=4, payload_size=4096, pmtu=2,
                                           dma_outstanding=4, completion_order="reverse_batch"))
        result = simulate("B0", workload)
        for msg, spec in enumerate(workload.specs):
            semantic_hash = hashlib.sha256(json.dumps(
                semantic_request(spec), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            chunks_hash = hashlib.sha256(json.dumps(
                dma_chunks(spec), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            doorbell = next(e for e in result.events if e["event"] == "doorbell_accepted"
                            and e["attrs"]["msg"] == msg)
            accepted = next(e for e in result.events if e["event"] == "request_accepted"
                            and e["attrs"]["msg"] == msg)
            first_dma = next(e for e in result.events if e["event"] == "dma_req_first"
                             and e["attrs"]["msg"] == msg)
            payload_last = next(e for e in result.events if e["event"] == "payload_last"
                                and e["attrs"]["msg"] == msg)
            self.assertEqual(doorbell["endpoint"], "m0.decoder_input")
            self.assertEqual(accepted["endpoint"], "m0.request_output")
            self.assertEqual(accepted["attrs"]["semantic_request_sha256"], semantic_hash)
            self.assertEqual(first_dma["attrs"]["semantic_request_sha256"], semantic_hash)
            self.assertEqual(first_dma["attrs"]["dma_chunks_sha256"], chunks_hash)
            self.assertEqual(payload_last["attrs"]["payload_sha256"], spec.payload_sha256())
            self.assertNotIn("msg", first_dma["attrs"].get("extra", {}))

    def test_tx_commit_is_per_packet_with_psn(self) -> None:
        spec = request(payload_length=4096, pmtu=2)
        self.assertEqual(packet_payload_lengths(spec.payload_length, spec.pmtu),
                         [996, 1012, 1012, 1012, 64])
        workload = make_workload(SimConfig(messages=1, payload_size=4096, pmtu=2,
                                           payload_lane_offset=0, dma_latency=0))
        result = simulate("B0", workload)
        commits = [e for e in result.events if e["event"] == "tx_commit"]
        self.assertEqual(len(commits), spec.psn_count)
        self.assertEqual([e["attrs"]["index"] for e in commits], list(range(spec.psn_count)))
        self.assertEqual([e["attrs"]["psn"] for e in commits],
                         [(workload.specs[0].start_psn + i) & 0xFFFFFF
                          for i in range(workload.specs[0].psn_count)])
        self.assertEqual(sum(e["attrs"]["bytes"] for e in commits), spec.payload_length)
        self.assertTrue(all(e["attrs"]["packet_count"] == spec.psn_count for e in commits))
        self.assertEqual(aggregate_events(result.events)["status"], "PASS")

    def test_tx_commit_preserves_nonzero_and_wrapping_start_psn(self) -> None:
        config = SimConfig(messages=1, payload_size=4096, pmtu=2, payload_lane_offset=0,
                           dma_latency=0)
        base = make_workload(config).specs[0]
        for start_psn in (0xABCDE1, 0xFFFFFE):
            with self.subTest(start_psn=start_psn):
                spec = dataclasses.replace(base, start_psn=start_psn)
                result = simulate("B0", Workload((spec,), config))
                commits = [e for e in result.events if e["event"] == "tx_commit"]
                self.assertEqual([e["attrs"]["psn"] for e in commits],
                                 [(start_psn + i) & 0xFFFFFF for i in range(spec.psn_count)])
                self.assertEqual([e["attrs"]["index"] for e in commits],
                                 list(range(spec.psn_count)))

    def test_dma_latency_and_completion_order(self) -> None:
        zero, _ = self.run_sim(messages=32, payload_size=4096, dma_latency=0,
                               dma_outstanding=4, completion_order="in_order")
        slow, _ = self.run_sim(messages=32, payload_size=4096, dma_latency=100,
                               dma_outstanding=4, completion_order="in_order")
        self.assertGreater(slow.summary["measurement_cycles"], zero.summary["measurement_cycles"])
        reverse, _ = self.run_sim(messages=32, payload_size=4096, dma_latency=20,
                                  dma_outstanding=4, completion_order="reverse_batch")
        in_order, _ = self.run_sim(messages=32, payload_size=4096, dma_latency=20,
                                   dma_outstanding=4, completion_order="in_order")
        self.assertEqual(reverse.semantic_requests, in_order.semantic_requests)
        self.assertEqual(reverse.dma_chunks, in_order.dma_chunks)
        for result in (reverse, in_order):
            self.assertEqual(aggregate_events(result.events)["status"], "PASS")
            for msg in range(32):
                offsets = [e["attrs"]["message_offset"] for e in result.events
                           if e["event"].startswith("payload") and e["attrs"]["msg"] == msg]
                self.assertEqual(offsets, sorted(offsets))
        def completion_seqs(result):
            return [(e["attrs"]["msg"], e["attrs"]["index"]) for e in result.events
                    if e["event"] == "dma_cpl_first" or e["event"] == "dma_cpl"]
        self.assertNotEqual(completion_seqs(reverse)[:4], completion_seqs(in_order)[:4])

    def test_bounded_stall_is_not_free(self) -> None:
        none, _ = self.run_sim(messages=128, payload_size=4096, stall="none")
        bounded, _ = self.run_sim(messages=128, payload_size=4096, stall="bounded")
        self.assertGreater(bounded.summary["measurement_cycles"], none.summary["measurement_cycles"])
        self.assertEqual(none.semantic_requests, bounded.semantic_requests)

    def test_maximum_cycle_limit_and_bad_path(self) -> None:
        with self.assertRaisesRegex(WQEError, "max_cycles"):
            simulate("B0", make_workload(SimConfig(messages=32, max_cycles=10)))
        with self.assertRaises(WQEError):
            simulate("B2", make_workload(SimConfig(messages=1)))
        with self.assertRaises(WQEError):
            simulate("B1", make_workload(SimConfig(messages=1)), producer="cpu")

    def test_payload_dma_is_gated_on_completed_request(self) -> None:
        result, workload = self.run_sim(messages=4, payload_size=16384, dma_outstanding=8,
                                        dma_latency=100, completion_order="reverse_batch")
        for msg in range(4):
            accepted = next(e["time"] for e in result.events
                            if e["event"] == "request_accepted" and e["attrs"]["msg"] == msg)
            first_req = next(e["time"] for e in result.events
                             if e["event"] == "dma_req_first" and e["attrs"]["msg"] == msg)
            self.assertGreaterEqual(first_req, accepted)
            chunks = dma_chunks(workload.specs[msg])
            issued = [e["attrs"]["index"] for e in result.events
                      if e["event"] in ("dma_req_first", "dma_req_beat")
                      and e["attrs"]["msg"] == msg]
            self.assertEqual(len(issued), len(chunks))
            self.assertEqual(set(issued), set(range(len(chunks))))
            self.assertEqual(issued[:8], list(reversed(range(min(8, len(chunks))))))

    def test_nic_service_rate_sensitivity(self) -> None:
        slow_workload = make_workload(SimConfig(messages=16, payload_size=4096,
                                                nic_wqe_fetch_bytes_per_cycle=8,
                                                nic_decode_cycles=20))
        fast_workload = make_workload(SimConfig(messages=16, payload_size=4096,
                                                nic_wqe_fetch_bytes_per_cycle=128,
                                                nic_decode_cycles=2))
        slow = simulate("B0", slow_workload)
        fast = simulate("B0", fast_workload)
        self.assertGreater(slow.summary["measurement_cycles"], fast.summary["measurement_cycles"])
        self.assertEqual(slow.summary["nic_dependent_wqe_read_operations_per_request"], 16)
        self.assertEqual(fast.summary["nic_dependent_wqe_read_operations_per_request"], 1)
        self.assertEqual(slow.summary["nic_dependent_wqe_read_bytes_per_request"], 128)
        self.assertEqual(fast.summary["nic_dependent_wqe_read_bytes_per_request"], 128)
        self.assertEqual(slow.semantic_requests, fast.semantic_requests)
        self.assertEqual(slow.dma_chunks, fast.dma_chunks)
        for result in (slow, fast):
            self.assertEqual(aggregate_events(result.events)["status"], "PASS")

    def test_service_rate_validation(self) -> None:
        for changes in (dict(nic_wqe_fetch_bytes_per_cycle=7),
                        dict(nic_decode_cycles=0),
                        dict(producer_wqe_transfer_bytes_per_cycle=7)):
            with self.subTest(changes=changes), self.assertRaises(WQEError):
                make_workload(SimConfig(**changes))

    def test_full_matrix_simulation_smoke(self) -> None:
        # One representative for every required payload/QP/outstanding/latency
        # dimension, alternating completion order and stall settings.
        index = 0
        for size in (64, 128, 1024, 4096, 16384):
            for qps in (1, 2, 4):
                for outstanding in (1, 2, 4, 8):
                    for latency in (0, 20, 100):
                        config = SimConfig(messages=32, payload_size=size, qps=qps,
                                           dma_outstanding=outstanding, dma_latency=latency,
                                           completion_order="reverse_batch" if index % 2 else "in_order",
                                           stall="bounded" if index % 3 == 0 else "none")
                        result = simulate("B0", make_workload(config))
                        self.assertEqual(aggregate_events(result.events)["status"], "PASS")
                        index += 1

    def test_determinism(self) -> None:
        workload = make_workload(SimConfig(messages=32, payload_size=128, qps=2,
                                           dma_outstanding=8, dma_latency=100,
                                           completion_order="reverse_batch", stall="bounded"))
        first = simulate("B0", workload)
        second = simulate("B0", workload)
        self.assertEqual(first.events, second.events)
        self.assertEqual(first.summary, second.summary)


if __name__ == "__main__":
    unittest.main()
