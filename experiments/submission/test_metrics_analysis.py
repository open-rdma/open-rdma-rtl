"""Unit controls for metrics/BDP analysis selection and plateau semantics."""
from __future__ import annotations
import sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'experiments/submission/tools'))
sys.path.insert(0,str(ROOT/'shared/python'))
from analyze_metrics_bdp import plateau_pairs
from openrdma_flow_tb.evidence import read_json, read_jsonl

class MetricsAnalysisTests(unittest.TestCase):
    def test_strictly_increasing_rates_have_no_plateau(self):
        rows=[{'config':{'dma_outstanding':o},'payload_goodput_bits_per_cycle':v}
              for o,v in ((1,10.0),(2,20.0),(4,40.0),(8,80.0))]
        self.assertEqual(plateau_pairs(rows),[])

    def test_equal_adjacent_rates_form_plateau(self):
        rows=[{'config':{'dma_outstanding':o},'payload_goodput_bits_per_cycle':v}
              for o,v in ((1,10.0),(2,20.0),(4,20.0),(8,20.0))]
        self.assertEqual(plateau_pairs(rows),[[2,4],[4,8]])

    def test_metrics_figures_use_corrected_source_and_hashes(self):
        import hashlib
        root=ROOT/'results/experiments/E1/metrics-bdp-r3'
        source=root/'metrics-bdp-summary-analysis-r2.json'
        digest=hashlib.sha256(source.read_bytes()).hexdigest()
        figures=read_json(root/'plots/metrics-figures.json')
        self.assertEqual(figures['source'],source.name)
        self.assertEqual(figures['source_sha256'],digest)
        self.assertEqual(figures['analysis_revision'],'analysis-r2')
        for name,record in figures['figures'].items():
            path=root/record['path']
            self.assertEqual(record['sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
            svg=path.read_text()
            self.assertIn(source.name,svg)
            self.assertIn(digest,svg)
            self.assertIn('No saturation or exact BDP boundary',svg)

    def test_r3_raw_wrapper_scope_is_present_and_nonempty(self):
        root=ROOT/'results/experiments/E1/metrics-bdp-r3'
        expected={1:(1858,2335,2335),2:(889,1148,1148),4:(453,603,603),8:(303,394,394)}
        for outstanding,values in expected.items():
            events=read_jsonl(root/f'l100-o{outstanding}/events.jsonl')
            wrapper=[e for e in events if e['event']=='lifecycle' and e['endpoint']=='wrapper.seam_metrics'
                     and e['attrs'].get('action')=='summary' and e['attrs'].get('scope')=='wrapper_seam_only']
            self.assertEqual(len(wrapper),1)
            attrs=wrapper[0]['attrs']
            self.assertEqual((attrs['metricRequestForwardBlocked'],attrs['metricContextForwardBlocked'],
                              attrs['metricChunkForwardBlocked']),values)

if __name__=='__main__':unittest.main()
