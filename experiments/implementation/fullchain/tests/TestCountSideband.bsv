package TestCountSideband;

import TxCountSideband :: *;
import TxTypes :: *;
import FIFOF :: *;

(* synthesize *)
module mkTestCountSideband(Empty);
    TxCountSidebandIfc dut <- mkTxCountSideband;
    FIFOF#(MessageContext) expected <- mkSizedFIFOF(16);
    Reg#(Bit#(18)) cycle <- mkReg(0);
    Reg#(Bit#(17)) sent <- mkReg(0);
    Reg#(Bit#(17)) received <- mkReg(0);
    Reg#(Bit#(32)) rng <- mkReg(1234);

    rule tick;
        cycle <= cycle + 1;
        if (cycle == '1) begin
            $display("TIMEOUT");
            $finish(1);
        end
    endrule

    rule send (sent < 65536 && cycle[4:0] != 1);
        MessageContext ctx = unpack(0);
        ctx.wireProfile = sent[0] == 0 ? WIRE_LEGACY_PRIVATE : WIRE_MRC_IPV4_ECMP_NO_ICRC;
        ctx.pmtu = sent[3:1] % 5;
        TxLength limit = zeroExtend(packetPayloadLimitForProfile(ctx.wireProfile, ctx.pmtu, 1));
        ctx.len = case (sent[7:4])
            0: 0;
            1: 1;
            2: limit - 1;
            3: limit;
            4: limit + 1;
            5: '1;
            default: truncate(rng);
        endcase;
        ctx.psnCount = '1;
        dut.put(ctx);
        expected.enq(ctx);
        rng <= rng * 1664525 + 1013904223;
        sent <= sent + 1;
    endrule

    rule check (cycle[3:0] < 10);
        let count <- dut.get;
        let ctx = expected.first;
        expected.deq;
        if (count != packetCountForContext(ctx)) begin
            $display("MISMATCH index=%d len=%d pmtu=%d count=%d", received, ctx.len, ctx.pmtu, count);
            $finish(1);
        end
        received <= received + 1;
    endrule

    rule finish (received == 65536);
        $display("PASS 65536 ordered packet counts");
        $finish(0);
    endrule
endmodule

endpackage
