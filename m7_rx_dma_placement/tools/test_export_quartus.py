"""Private FIFO mapping must not mutate the BSC installation or lose ports."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("export_quartus", Path(__file__).with_name("export_quartus.py"))
export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export)


class ExportTest(unittest.TestCase):
    def test_private_fifo_and_registered_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            top = root / "mkM7CoreBenchmark.v"
            top.write_text("module mkM7CoreBenchmark(CLK, RST_N, x, y);\n"
                           "input CLK;\ninput RST_N;\ninput [7 : 0] x;\noutput [7 : 0] y;\nendmodule\n")
            fifo = root / "SizedFIFO.v"
            original = "reg [p1width - 1 : 0] arr[0:p2depth2];\n"
            fifo.write_text(original)
            output = root / "bundle"
            sources = {top.name: top, fifo.name: fifo}
            export.publish_bundle(output, sources, "mkM7CoreBenchmark", True, True)
            self.assertEqual(fifo.read_text(), original)
            self.assertIn('(* ramstyle = "logic" *)', (output / "rtl/SizedFIFO.v").read_text())
            wrapper = (output / "rtl/m7_core_benchmark.v").read_text()
            self.assertIn(".RST_N(reset_n_q)", wrapper)
            self.assertIn("always @(posedge CLK) reset_n_q <= RST_N;", wrapper)
            self.assertIn(".x(x)", wrapper)
            self.assertIn(".y(y)", wrapper)
            self.assertIn("m7_core_benchmark.v", (output / "m7.f").read_text())
            self.assertIn("m7_core_benchmark.v", (output / "m7.qip").read_text())
            export.publish_bundle(output, sources, "mkM7CoreBenchmark", True, True)

    def test_unrecognized_fifo_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fifo = root / "SizedFIFO.v"
            fifo.write_text("// unknown primitive format\n")
            with self.assertRaises(RuntimeError):
                export.publish_bundle(root / "bundle", {fifo.name: fifo}, "unused", True)


if __name__ == "__main__":
    unittest.main()
