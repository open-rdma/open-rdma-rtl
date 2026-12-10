"""400 MHz re-analysis must alter STA only and preserve implementation artifacts."""
import inspect
import unittest

import resignoff


class ResignoffScopeTests(unittest.TestCase):
    def test_no_implementation_rebuild(self):
        source = inspect.getsource(resignoff)
        self.assertNotIn('"quartus_fit"', source)
        self.assertNotIn('"quartus_syn"', source)
        self.assertIn('"native-sta"', source)
        self.assertIn('"timing-report"', source)
        self.assertIn('"implementation-original.qsf"', source)

    def test_provenance_and_xml_verified(self):
        source = inspect.getsource(resignoff)
        self.assertIn('name.endswith(".bsv")', source)
        self.assertIn('manifest["rtl_sha256"]', source)
        self.assertIn('verify_xml(xml)', source)
        self.assertIn('inspect_reports(output, args.target_mhz)', source)


if __name__ == "__main__":
    unittest.main()
