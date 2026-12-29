"""Corruption controls for current exact-transaction and physical-edge evidence."""
from __future__ import annotations

import ast
import copy
import hashlib
import json
import shutil
import tempfile
import unittest
import zlib
from pathlib import Path

from checker import oracle_run
from check_diagnostic import validate

ROOT = Path(__file__).resolve().parents[2]
E2 = ROOT / "results/experiments/E2"


def load(path):
    return json.loads(path.read_text())


def save(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")


def events(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def save_events(path, values):
    path.write_text("".join(json.dumps(value, sort_keys=True) + "\n" for value in values))


class TempEvidence(unittest.TestCase):
    source_name = ""

    def setUp(self):
        source = E2 / self.source_name
        self.assertTrue(source.is_dir(), f"required real fixture absent: {source}")
        self.temp = tempfile.TemporaryDirectory()
        self.run = Path(self.temp.name) / "run"
        shutil.copytree(source, self.run)

    def tearDown(self):
        self.temp.cleanup()


class ExactStaleTest(TempEvidence):
    source_name = "20261226-stale-active-exact-disk-transaction-r1"

    def assert_rejected(self, fragment):
        result = oracle_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any(fragment in error for error in result["errors"]), result["errors"])

    def resync_saved_hash(self):
        # Deliberately update even the asserted file hashes, so the negative
        # controls exercise byte/transaction identity, not only an easy checksum.
        path = self.run / "stale-report-saved.json"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        log = events(self.run / "events.jsonl")
        for event in log:
            if event["event"] in {"stale_report_saved", "stale_report_reinjected", "stale_report_rejected"}:
                event["attrs"]["saved_sha256"] = digest
        save_events(self.run / "events.jsonl", log)
        result = load(self.run / "stale-report-reinjection.json")
        for value in result["rejections"]:
            value["saved_sha256"] = digest
        result["result"]["saved_sha256"] = digest
        save(self.run / "stale-report-reinjection.json", result)

    def test_real_exact_active_transaction_passes(self):
        self.assertEqual(oracle_run(self.run)["status"], "PASS")

    def test_missing_saved_file_is_structured_failure(self):
        (self.run / "stale-report-saved.json").unlink()
        self.assert_rejected("invalid/missing saved transaction")

    def test_malformed_saved_json_is_structured_failure(self):
        (self.run / "stale-report-saved.json").write_text("{broken")
        self.assert_rejected("invalid/missing saved transaction")

    def test_changed_header_byte_even_with_recomputed_crc_rejected(self):
        path = self.run / "stale-report-saved.json"
        value = load(path)
        raw = bytearray.fromhex(value["report_header_hex"])
        raw[12] ^= 1
        raw[60:64] = b"\x00" * 4
        raw[60:64] = (zlib.crc32(raw) & 0xFFFFFFFF).to_bytes(4, "little")
        value["report_header_hex"] = raw.hex()
        save(path, value)
        self.resync_saved_hash()
        self.assert_rejected("bytes do not match structured transaction")

    def test_hole_bytes_corruption_rejected(self):
        path = self.run / "stale-report-saved.json"
        value = load(path)
        raw = bytearray.fromhex(value["hole_entries_hex"][0])
        raw[3] ^= 1
        value["hole_entries_hex"][0] = raw.hex()
        save(path, value)
        self.resync_saved_hash()
        self.assert_rejected("bytes do not match structured transaction")

    def test_notification_changed_on_disk_rejected(self):
        path = self.run / "stale-report-saved.json"
        value = load(path)
        value["notification"]["qpEpoch"] += 1
        save(path, value)
        self.resync_saved_hash()
        self.assert_rejected("notification identity")

    def test_generation_in_structured_header_rejected(self):
        path = self.run / "stale-report-saved.json"
        value = load(path)
        value["header"]["report_generation"] += 10
        save(path, value)
        self.resync_saved_hash()
        self.assert_rejected("bytes do not match structured transaction")

    def test_newer_report_was_not_ingested_rejected(self):
        path = self.run / "events.jsonl"
        log = events(path)
        log = [e for e in log if not (e["event"] == "report_ingested" and e["attrs"]["report_generation"] == 2)]
        save_events(path, log)
        self.assert_rejected("newer report was not ingested")

    def test_post_completion_cannot_be_labeled_active(self):
        path = self.run / "events.jsonl"
        log = events(path)
        for event in log:
            if event["event"] == "cqe" and event["attrs"]["msg"] == 1:
                event["seq"] = 0
        save_events(path, log)
        self.assert_rejected("not before genuine recovery")

    def test_active_runtime_change_rejected(self):
        path = self.run / "events.jsonl"
        log = events(path)
        active = next(e for e in log if e["event"] == "stale_report_rejected" and e["attrs"]["hole_pending"])
        active["attrs"]["runtime_after"]["deadline"] += 1
        save_events(path, log)
        artifact = load(self.run / "stale-report-reinjection.json")
        artifact["rejections"][0] = active["attrs"]
        save(self.run / "stale-report-reinjection.json", artifact)
        self.assert_rejected("changed active runtime state")

    def test_extra_retry_request_rejected(self):
        path = self.run / "events.jsonl"
        log = events(path)
        retry = copy.deepcopy(next(e for e in log if e["event"] == "retry_fetch"))
        retry["seq"] += 1
        log.append(retry)
        save_events(path, log)
        self.assert_rejected("exactly one genuine retry request")


class BurstRawBytesTest(TempEvidence):
    source_name = "20261226-burst2-mixed4-occurrence-r2"

    def test_two_contiguous_drops_recover_with_real_retries(self):
        result = oracle_run(self.run)
        self.assertEqual(result["status"], "PASS", result["errors"])
        self.assertEqual(result["network_drops"], 2)
        self.assertEqual(result["dma_bytes"], 6336)

    def test_missing_one_dropped_psn_retry_rejected(self):
        path = self.run / "events.jsonl"
        log = events(path)
        log = [e for e in log if not (e["event"] == "retry_commit" and e["attrs"]["psn"] == 259)]
        save_events(path, log)
        self.assertEqual(oracle_run(self.run)["status"], "FAIL")

    def test_changed_dma_bytes_with_updated_digest_rejected(self):
        path = self.run / "events.jsonl"
        log = events(path)
        part = next(e["attrs"] for e in log if e["event"] == "rx_dma_cpl")
        raw = bytearray.fromhex(part["data_hex"])
        raw[0] ^= 0x80
        part["data_hex"] = raw.hex()
        part["data_sha256"] = hashlib.sha256(raw).hexdigest()
        save_events(path, log)
        result = oracle_run(self.run)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("reassembled DMA data" in e for e in result["errors"]))

    def test_original_and_retry_arrivals_have_real_occurrence_identity(self):
        log = events(self.run / "events.jsonl")
        counts = {}
        for event in (e for e in log if e["event"] == "network_arrival"):
            a = event["attrs"]
            key = a["msg"], a["psn"]
            self.assertEqual(a["occurrence"], counts.get(key, 0))
            self.assertEqual(a["index"], a["packet_index"] + a["occurrence"] * 1_000_000)
            counts[key] = counts.get(key, 0) + 1
        self.assertTrue(any(value > 1 for value in counts.values()))


class RisingEdgeObservationTest(TempEvidence):
    source_name = "20261226-burst3-mixed4-edge-observed"

    def test_real_unique_full_handle_lifecycle_passes(self):
        result = validate(self.run)
        self.assertEqual(result["status"], "PASS", result["errors"])
        self.assertEqual(result["full_handles"], 29)
        self.assertGreater(result["slot_reuses"], 0)

    def test_duplicate_ack_cannot_be_collapsed(self):
        path = self.run / "replay-lifecycle.jsonl"
        log = events(path)
        log.append(copy.deepcopy(next(e for e in log if e["event"] == "m9_retired_ack_consume")))
        save_events(path, log)
        self.assertEqual(validate(self.run)["status"], "FAIL")

    def test_missing_physical_retire_rejected(self):
        path = self.run / "replay-lifecycle.jsonl"
        log = events(path)
        log.remove(next(e for e in log if e["event"] == "replay_store_retire"))
        save_events(path, log)
        self.assertEqual(validate(self.run)["status"], "FAIL")

    def test_wrong_timestamp_scale_rejected(self):
        path = self.run / "m6-internal.jsonl"
        log = events(path)
        for event in log:
            event["cycle"] *= 1000
        save_events(path, log)
        self.assertEqual(validate(self.run)["status"], "FAIL")

    def test_live_allocation_bit_after_store_retire_rejected(self):
        path = self.run / "m6-internal.jsonl"
        log = events(path)
        retired = next(e for e in events(self.run / "replay-lifecycle.jsonl") if e["event"] == "replay_store_retire")
        sample = next(e for e in log if e["cycle"] == retired["cycle"])
        sample["replay_allocated_after"] |= 1 << (retired["handle"] & 63)
        save_events(path, log)
        self.assertEqual(validate(self.run)["status"], "FAIL")


class HarnessOwnershipTest(unittest.TestCase):
    def test_exactly_one_dma_consumer_task_per_lane(self):
        path = ROOT / "experiments/reliability/cocotb/tests/test_continuous.py"
        tree = ast.parse(path.read_text())
        starts = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Attribute) and n.func.attr == "start_soon"
                  and n.args and isinstance(n.args[0], ast.Call)
                  and isinstance(n.args[0].func, ast.Name) and n.args[0].func.id == "dma_lane"]
        self.assertEqual(len(starts), 1, "two consumers race the same real DMA FIFO")


if __name__ == "__main__":
    unittest.main()
