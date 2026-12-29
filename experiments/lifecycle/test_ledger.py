"""Semantic mutations on a passing trace, without touching archived files."""
import copy
import json
import os
from pathlib import Path
import unittest

from check import ledger, verify


class LedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root=Path(os.environ['LIFECYCLE_RUN'])
        verify(root)
        cls.events=[json.loads(x) for x in (root/'events.jsonl').read_text().splitlines()]
        cls.log=(root/'simulation.log').read_text()

    def test_mutations(self):
        for event, key, value in [('lease_done','tag',64), ('releaseOut','qpEpoch',0),
                                  ('m3BeatOut','data',0), ('feedbackIn','qpEpoch',2),
                                  ('packetGrantOut','replayHandle',64),('reportHeaderOut','hole_count',0)]:
            with self.subTest(event=event):
                bad=copy.deepcopy(self.events)
                next(x for x in bad if x['epoch']==2 and x['event']==event)[key]=value
                with self.assertRaises(ValueError):
                    ledger(bad,self.log)

    def test_physical_ownership(self):
        for old, new in [('retired 128 0','retired 64 0'), ('retire 128 0','retire 64 0'),
                         ('allocate 128 256','allocate 128 0'), ('beat 1 1','beat 1 0'),
                         ('retired 128 0',''), ('retire 128 0','retired 128 0')]:
            with self.subTest(old=old,new=new):
                self.assertIn(old,self.log)
                with self.assertRaises(ValueError):
                    ledger(self.events,self.log.replace(old,new,1))
