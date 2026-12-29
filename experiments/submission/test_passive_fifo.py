"""Negative controls for independent passive FIFO state conservation."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/'tools'))
from check_passive_fifo import fifo_check
from passive_fifo import inject, scoped_changes


class PassiveFifoTests(unittest.TestCase):
    def rows(self):
        return [dict(time_ns=t,resetn=r,q_enq=e,q_deq=d,q_occupied=o,
                     q_empty_n=int(o>0),q_full_n=int(o<2))
                for t,r,e,d,o in [(0,0,0,0,0),(2,1,1,0,0),(4,1,1,0,1),
                                  (6,1,0,1,2),(8,1,0,1,1),(10,1,0,0,0)]]

    def check(self,rows):return fifo_check(rows,'q',2,occupied='q_occupied')

    def test_conservation_reset_and_highwater(self):
        r=self.check(self.rows());self.assertEqual(r['status'],'PASS')
        self.assertEqual(r['high_water'],2);self.assertEqual(r['final_occupancy'],0)
        self.assertEqual(r['measurement_enqueues'],2);self.assertEqual(r['measurement_dequeues'],2)

    def test_missing_enqueue_rejected(self):
        rows=self.rows();rows[1]['q_enq']=0
        self.assertEqual(self.check(rows)['status'],'FAIL')

    def test_bad_occupancy_rejected(self):
        rows=self.rows();rows[3]['q_occupied']=1
        self.assertEqual(self.check(rows)['status'],'FAIL')

    def test_bad_ready_rejected(self):
        rows=self.rows();rows[3]['q_full_n']=1
        self.assertEqual(self.check(rows)['status'],'FAIL')

    def test_missing_reset_rejected(self):
        self.assertEqual(self.check(self.rows()[1:])['status'],'FAIL')

    def test_appended_sampler_does_not_modify_dut(self):
        text='module tiny(input CLK, input RST_N);\nendmodule\n'
        r=inject(text,'tiny',[('resetn','RST_N')])
        self.assertEqual(r[:r.index('// BEGIN E1')].strip(),text[:text.index('endmodule')].strip())
        self.assertNotIn('<=',r)

    def test_dependency_source_changes_rejected(self):
        before={'files':{'shared/foo.bsv':'a'}};after={'files':{'shared/foo.bsv':'b'}}
        with self.assertRaises(RuntimeError):scoped_changes(before,after)

    def test_bounded_latency_scan_is_opt_in(self):
        from model_wqe import SimConfig, WQEError
        with self.assertRaises(WQEError):SimConfig(dma_latency=50).validate()
        for latency in (0,1,50,200,400,1024):
            SimConfig(dma_latency=latency,dma_latency_scan=True).validate()
        for latency in (-1,1025):
            with self.assertRaises(WQEError):SimConfig(dma_latency=latency,dma_latency_scan=True).validate()
        with self.assertRaises(WQEError):SimConfig(dma_latency_scan=1).validate()

    def test_other_experiment_changes_disclosed(self):
        before={'files':{'experiments/reliability/a.py':'a'}}
        after={'files':{'experiments/reliability/a.py':'b'}}
        self.assertIn('experiments/reliability/a.py',scoped_changes(before,after))


if __name__=='__main__':unittest.main()
