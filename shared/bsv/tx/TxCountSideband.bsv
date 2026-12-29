package TxCountSideband;

import FIFOF :: *;
import TxTypes :: *;

// Ordered sideband for the lifecycle and WQE consumers. Legacy PSN grants
// can exceed the actual packet count, so counting cannot use ctx.psnCount.
interface TxCountSidebandIfc;
    method Action put(MessageContext ctx);
    method ActionValue#(TxPsnCount) get;
endinterface

// Let n = floor((len + 15)/4) for legacy or floor((len - 1)/4) for
// MRC and d = continuation capacity / 4. For all 25-bit lengths, n < 2^24
// and d < 2^11. Rounding the reciprocal up adds < 2^-11 to n/d, less
// than the minimum distance 1/d to the next integer. Thus no correction.
function Bit#(30) reciprocal(Integer d);
    return fromInteger(((2 ** 35) + d - 1) / d);
endfunction

module mkTxCountSideband(TxCountSidebandIfc);
    FIFOF#(Tuple3#(Bit#(24), Bit#(30), Bool)) operands <- mkFIFOF;
    FIFOF#(Tuple3#(Bit#(39), Bit#(39), Bool)) products <- mkFIFOF;
    FIFOF#(TxPsnCount) counts <- mkFIFOF;

    rule multiply;
        match {.n, .scale, .zero} = operands.first;
        Bit#(39) low = zeroExtend(n) * zeroExtend(scale[14:0]);
        Bit#(39) high = zeroExtend(n) * zeroExtend(scale[29:15]);
        products.enq(tuple3(low, high, zero));
        operands.deq;
    endrule

    rule combine;
        match {.low, .high, .zero} = products.first;
        Bit#(39) scaled = high + zeroExtend(low[38:15]);
        counts.enq(zero ? 0 : 1 + truncate(scaled >> 20));
        products.deq;
    endrule

    method Action put(MessageContext ctx);
        Bool mrc = ctx.wireProfile == WIRE_MRC_IPV4_ECMP_NO_ICRC;
        Bit#(26) num = mrc ? zeroExtend(ctx.len) - 1 : zeroExtend(ctx.len) + 15;
        Bit#(30) scale = case (ctx.pmtu)
            0: mrc ? reciprocal(64)   : reciprocal(61);
            1: mrc ? reciprocal(128)  : reciprocal(125);
            2: mrc ? reciprocal(256)  : reciprocal(253);
            3: mrc ? reciprocal(512)  : reciprocal(509);
            4: mrc ? reciprocal(1024) : reciprocal(1021);
            default: mrc ? 0 : reciprocal(2045);
        endcase;
        operands.enq(tuple3(num[25:2], scale, ctx.len == 0 || scale == 0));
    endmethod

    method ActionValue#(TxPsnCount) get;
        counts.deq;
        return counts.first;
    endmethod
endmodule

endpackage
