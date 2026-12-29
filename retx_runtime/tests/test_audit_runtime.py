"""Audit F01-F04 regressions; all clocks are virtual nanoseconds."""
import unittest

from runtime import PendingRetry, Runtime, TIMEOUT_NS, STALE_NS
from test_runtime import hole, notification, report


class AuditRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.rt = Runtime(host_session_id=0x1234, nic_session_id=0x0BAD)

    def submit(self, qpn=0, psn=101, rid=9):
        key = (qpn, 1, psn)
        self.rt.pending[key] = PendingRetry(
            key=key, report_generation=1, trigger=2,
            state="submitted", request_id=rid)
        return self.rt.pending[key]

    def result(self, status=2, sequence=1, **overrides):
        values = dict(host_session_id=0x1234, nic_session_id=0x0BAD,
                      retry_request_id=9, qpn=0, qp_epoch=1, psn=101,
                      report_generation=1, status=status,
                      result_sequence=sequence)
        values.update(overrides)
        return values

    def ingest(self, **overrides):
        values, data = report(**overrides)
        self.assertTrue(self.rt.ingest_report(
            notification(values), data, [hole(values["sack_base"])]))
        return values

    def test_f01_two_phase_idempotence_and_reordering(self):
        for status in (2, 4, 5):
            with self.subTest(status=status):
                self.setUp()
                p = self.submit()
                accepted = self.result(status=1, sequence=0)
                final = self.result(status=status)
                self.rt.on_result(accepted)
                self.rt.on_result(accepted)
                self.rt.on_result(final)
                expected = "terminal" if status == 2 else "pending"
                self.assertEqual(p.state, expected)
                self.assertEqual(p.attempt, 0 if status == 2 else 1)
                self.rt.on_result(final)
                self.rt.on_result(self.result(status=5, sequence=2))
                self.rt.on_result(accepted)
                self.assertEqual(p.state, expected)
                self.assertEqual(p.attempt, 0 if status == 2 else 1)
                self.assertEqual(self.rt.stats["results_terminal"], 1)

    def test_f01_terminal_first_and_interleaved_requests(self):
        a = self.submit()
        b = self.submit(qpn=7, psn=102, rid=10)
        self.rt.on_result(self.result())
        self.rt.on_result(self.result(status=1, sequence=0, qpn=7,
                                      psn=102, retry_request_id=10))
        self.rt.on_result(self.result(status=1, sequence=0))
        self.rt.on_result(self.result(qpn=7, psn=102, retry_request_id=10))
        self.assertEqual((a.state, b.state), ("terminal", "terminal"))
        self.assertEqual(self.rt.stats["results_terminal"], 2)

    def test_f01_terminal_attempt_waits_for_next_deadline(self):
        self.ingest(sack_bitmap=0b1110, hole_count=1, hole_entries_included=1)
        request = self.rt.plan_retries(0)[0]
        final = self.result(retry_request_id=request["retry_request_id"])
        self.rt.on_result(final)
        self.rt.on_result(final)
        self.assertEqual(self.rt.plan_retries(0), [])
        self.ingest(report_generation=2, sack_bitmap=0b1110,
                    hole_count=1, hole_entries_included=1)
        self.assertEqual(self.rt.plan_retries(0), [])
        self.rt.now_ns = TIMEOUT_NS
        self.assertEqual(len(self.rt.service()), 1)

    def test_f01_retry_limit_is_not_reopened_by_polling(self):
        self.ingest(sack_bitmap=0b1110, hole_count=1, hole_entries_included=1)
        request = self.rt.plan_retries(0)[0]
        p = self.rt.pending[(0, 1, 101)]
        p.attempt = 2
        self.rt.on_result(self.result(status=4, retry_request_id=request["retry_request_id"]))
        self.assertEqual((p.state, p.attempt), ("terminal", 3))
        self.assertEqual(self.rt.plan_retries(0), [])

    def test_f02_identity_rejected_before_dedup(self):
        for changed in (dict(host_session_id=0x5678),
                        dict(nic_session_id=0xDEAD), dict(qpn=7),
                        dict(qp_epoch=0), dict(psn=102),
                        dict(report_generation=0)):
            with self.subTest(changed=changed):
                self.setUp()
                p = self.submit()
                self.rt.on_result(self.result(**changed))
                self.assertEqual(p.state, "submitted")
                self.assertFalse(self.rt.results_seen)
                self.rt.on_result(self.result())
                self.assertEqual(p.state, "terminal")

    def test_f02_missing_identity_fails_closed(self):
        p = self.submit()
        incomplete = self.result()
        del incomplete["psn"]
        self.rt.on_result(incomplete)
        self.assertEqual(p.state, "submitted")
        self.assertFalse(self.rt.results_seen)

    def test_f03_interleaved_global_generations(self):
        for generation, qpn in enumerate((0, 7, 2, 3) * 3, 1):
            self.ingest(qpn=qpn, report_generation=generation,
                        sack_bitmap=0b1110, hole_count=1,
                        hole_entries_included=1)
            self.assertFalse(self.rt.caches[qpn].needs_refresh)
            self.assertEqual([d["psn"] for d in self.rt.decisions(qpn)], [101])
        self.assertNotIn("generation_gap", self.rt.stats)

    def test_f03_gap_stale_duplicate_wrap_and_epoch(self):
        self.ingest(report_generation=0xFFFFFFFE)
        self.ingest(qpn=7, report_generation=0xFFFFFFFF)
        self.ingest(report_generation=0)
        self.assertFalse(self.rt.caches[0].needs_refresh)
        for gen in (0, 0xFFFFFFFF):
            values, data = report(report_generation=gen)
            self.assertFalse(self.rt.ingest_notification(notification(values), data))
        self.ingest(qpn=7, report_generation=2)
        self.assertTrue(self.rt.caches[7].needs_refresh)
        self.assertTrue(self.rt.caches[0].needs_refresh)
        self.ingest(report_generation=3, qp_epoch=2)
        self.assertFalse(self.rt.caches[0].needs_refresh)
        values, data = report(report_generation=4, qp_epoch=1)
        self.assertFalse(self.rt.ingest_notification(notification(values), data))
        self.assertEqual(self.rt.caches[0].report["qp_epoch"], 2)

    def test_f04_no_progress_polling_cannot_postpone_timeout(self):
        emitted = []
        for gen in range(1, 21):
            self.rt.now_ns = (gen - 1) * 16000
            self.ingest(report_generation=gen, sack_bitmap=0,
                        hole_count=1, hole_entries_included=1)
            emitted.extend(self.rt.service())
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["trigger_reason"], 3)
        self.assertEqual(self.rt.deadlines[0], TIMEOUT_NS)

    def test_f04_tail_and_single_packet_loss(self):
        for outstanding, bitmap, psn in ((4, 0b0111, 104), (1, 0, 101)):
            with self.subTest(outstanding=outstanding):
                self.setUp()
                values, data = report(outstanding_count=outstanding,
                                      sack_valid_bits=outstanding,
                                      sack_bitmap=bitmap, hole_count=1,
                                      hole_entries_included=1)
                self.assertTrue(self.rt.ingest_report(notification(values), data,
                                                      [hole(psn)]))
                self.assertEqual(self.rt.plan_retries(0), [])
                self.rt.now_ns = TIMEOUT_NS
                requests = self.rt.service()
                self.assertEqual([(r["psn"], r["trigger_reason"]) for r in requests],
                                 [(psn, 3)])

    def test_f04_ack_progress_cancel_and_epoch_rearm(self):
        self.ingest(sack_bitmap=0)
        self.rt.now_ns = 16000
        self.ingest(report_generation=2, ack_psn=101, sack_base=102,
                    outstanding_base=102, sack_bitmap=0)
        self.assertEqual(self.rt.deadlines[0], 16000 + TIMEOUT_NS)
        self.rt.now_ns = 32000
        self.ingest(report_generation=3, ack_psn=101, sack_base=102,
                    outstanding_base=102, sack_bitmap=0)
        self.assertEqual(self.rt.deadlines[0], 16000 + TIMEOUT_NS)
        self.ingest(report_generation=4, outstanding_count=0, hole_count=0,
                    hole_entries_included=0, sack_valid_bits=0, sack_bitmap=0)
        self.assertFalse(self.rt.deadline_armed[0])
        self.assertNotIn(0, self.rt.deadlines)
        self.ingest(report_generation=5, qp_epoch=2, sack_bitmap=0)
        self.assertEqual(self.rt.deadlines[0], 32000 + TIMEOUT_NS)

    def test_f04_backoff_cannot_bypass_stale_metadata(self):
        self.ingest(sack_bitmap=0, hole_count=1, hole_entries_included=1)
        p = self.submit()
        self.rt.on_result(self.result(status=4))
        self.rt.now_ns = p.next_attempt_at
        self.assertEqual(self.rt.service(), [])
        self.assertTrue(self.rt.ondemand_requests)
        self.ingest(report_generation=2, sack_bitmap=0,
                    hole_count=1, hole_entries_included=1)
        requests = self.rt.service()
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["report_generation"], 2)
        self.rt.on_result(self.result(retry_request_id=requests[0]["retry_request_id"],
                                      report_generation=2))
        self.assertEqual(p.state, "terminal")

    def test_f04_sent_rearms_once_but_accepted_does_not(self):
        self.ingest(sack_bitmap=0, hole_count=1, hole_entries_included=1)
        self.rt.now_ns = TIMEOUT_NS
        request = self.rt.service()[0]
        final = self.result(retry_request_id=request["retry_request_id"])
        self.rt.now_ns += 100
        self.rt.on_result(dict(final, status=1, result_sequence=0))
        self.assertEqual(self.rt.deadlines[0], TIMEOUT_NS)
        self.rt.on_result(final)
        deadline = self.rt.now_ns + TIMEOUT_NS
        self.assertEqual(self.rt.deadlines[0], deadline)
        self.rt.now_ns += 100
        self.rt.on_result(final)
        self.assertEqual(self.rt.deadlines[0], deadline)

    def test_f04_stale_refresh_preserves_expired_deadline(self):
        self.ingest(sack_bitmap=0, hole_count=1, hole_entries_included=1)
        self.rt.now_ns = STALE_NS + 1
        self.assertEqual(self.rt.service(), [])
        self.assertEqual(self.rt.ondemand_requests[-1]["reason"], 2)
        self.ingest(report_generation=2, sack_bitmap=0,
                    hole_count=1, hole_entries_included=1)
        self.assertEqual(len(self.rt.service()), 1)


if __name__ == "__main__":
    unittest.main()
