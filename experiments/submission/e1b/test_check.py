"""Replay positive and corrupted E1-B traces; no simulator required."""
import json
import os
from pathlib import Path
import unittest

from check import analyze, load
from run import ROOT


class TraceControls(unittest.TestCase):
    def trace(self, path):
        root = Path(os.getenv('TRACE_ROOT', ROOT / 'results/experiments/E1-B/shared-20261229-r1'))
        directory = root / ('e1-10-' + path)
        return json.loads((directory / 'case.json').read_text()), load(directory / 'edges.tsv.gz')

    def test_known_good(self):
        for path in ('B0', 'B1', 'B2'):
            row, points = analyze(*self.trace(path))
            self.assertEqual(len(points), 32)
            self.assertEqual(row['fetch_words_per_msg'], 0 if path == 'B2' else 16)
            self.assertEqual(points[0]['accepted'], 0)

    def test_corrupted_port_words(self):
        for path, port, bit in [
            ('B0', 'wqeReadReqOut', 3), ('B1', 'wqeReadRespIn', 1),
            ('B2', 'submissionPipeIn', 24), ('B2', 'probeRequestPipeOut', 35),
            ('B2', 'dmaReadReqPipeOut', 37), ('B1', 'dmaCompletionPipeIn', 140),
            ('B2', 'txCommitPipeOut', 5), ('B0', 'channel0PipeOut', 135),
        ]:
            with self.subTest(port=port):
                case, edges = self.trace(path)
                t, value = edges[port][0]
                edges[port][0] = (t, value ^ (1 << bit))
                with self.assertRaises(AssertionError):
                    analyze(case, edges)

    def test_dropped_submission(self):
        case, edges = self.trace('B2')
        edges['submissionPipeIn'].pop()
        with self.assertRaises(AssertionError):
            analyze(case, edges)

    def test_early_completion(self):
        case, edges = self.trace('B1')
        t = edges['dmaReadReqPipeOut'][0][0]
        edges['dmaCompletionPipeIn'][0] = (t + 1, edges['dmaCompletionPipeIn'][0][1])
        with self.assertRaises(AssertionError):
            analyze(case, edges)

    def test_reject_mislabeled_pacing(self):
        case, edges = self.trace('B2')
        with self.assertRaises(AssertionError):
            analyze(dict(case, mode='matched39'), edges)


if __name__ == '__main__':
    unittest.main()
