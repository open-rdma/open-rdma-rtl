"""Static invariants for real experiment-local capacity derivations."""
import unittest
from derive_dma import derive as dma
from derive_qp import derive as qp
from derive_m3depth import derive as channel


class FunctionalDerivationTests(unittest.TestCase):
    def test_dma_tag_abi_and_bounded_cursor(self):
        for n in (1,2,4,8):
            text=dma(n)["DmaEngine.bsv"]
            self.assertIn("DmaSlot slot = retire.tag[2:0];", text)
            self.assertIn("DmaGeneration tagGeneration = retire.tag[15:3];", text)
            self.assertIn(f"allocCursor <= (slot + 1) & 3'd{n-1};", text)
            self.assertIn(f"Vector#({n}, Reg#(DmaTag)) ctxTag", text)
            self.assertIn("Vector#(8, Reg#(DmaWqeTag)) activeTag", text)
            self.assertIn('"DMA_ASSERT_SLOT_RANGE"', text)

    def test_qp_span_vectors_and_config_rejection(self):
        for n in (1,2,4):
            files=qp(n)
            self.assertIn(f"relativeOffset < 64'd{n*8}",files["DoorbellIngress.bsv"])
            self.assertIn(f"Vector#({n}, Reg#(QpEntry))",files["TxTables.bsv"])
            self.assertIn(f"zeroExtend(req.index) < 24'd{n}",files["TxTables.bsv"])
            self.assertIn("typedef Bit#(2) TxQpIndex;",files["TxMvpTypes.bsv"])

    def test_channel_credit_bank_and_metadata_capacity(self):
        for d in (1,2,4):
            text=channel(d)
            self.assertIn(f"mkBRAMCore2({32*d}, False)",text)
            self.assertIn(f"FIFOF#(BufferedPacket) packetQ <- mkMrcFIFOF({d});",text)
        self.assertIn("accepted0 <= 0;",channel(1))
        self.assertIn("Reg#(Bit#(2)) accepted0",channel(4))


if __name__=="__main__": unittest.main()
