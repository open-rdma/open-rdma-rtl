package TestRxRqDivide;
import RxRqBitmapManager::*;
import TxTypes::*;

(* synthesize *)
module mkTestRxRqDivide(Empty);
    Reg#(Bit#(3)) pmtu <- mkReg(0);
    Reg#(Bit#(19)) index <- mkReg(0);
    Reg#(Bit#(4)) step <- mkReg(0);
    Reg#(Bit#(26)) quotient <- mkRegU;
    Reg#(Bit#(14)) remainder <- mkRegU;
    Reg#(Bit#(26)) numerator <- mkRegU;
    Reg#(Bit#(15)) divisor <- mkRegU;
    Reg#(Bit#(15)) twice <- mkRegU;
    Reg#(Bit#(15)) thrice <- mkRegU;
    Reg#(Bit#(32)) checked <- mkReg(0);

    rule start(step == 0);
        Bit#(13) limit = contPayloadLimit(pmtu);
        Bit#(26) value = 0;
        // Every candidate message length for first256KiB, plus 16*1024
        // deterministic samples spanning the complete25-bit message range.
        if (index < 262144) value = zeroExtend(index);
        else begin
            Bit#(26) mixed = zeroExtend(index - 262144) * 26'd2053;
            value = zeroExtend(mixed[24:0]);
        end
        Bit#(26) inputValue = value + 15;
        quotient <= inputValue;
        numerator <= inputValue;
        remainder <= 0;
        Bit#(15) wide = zeroExtend(limit);
        divisor <= wide;
        twice <= wide << 1;
        thrice <= (wide << 1) + wide;
        step <= 1;
    endrule
    rule divide(step > 0 && step <= 13);
        match {.q, .r} = rxRqDivideRadix4(quotient, remainder, divisor, twice, thrice);
        quotient <= q;
        remainder <= r;
        step <= step + 1;
    endrule
    rule check(step == 14);
        Bit#(26) expected = numerator / zeroExtend(divisor);
        Bit#(26) expectedRem = numerator % zeroExtend(divisor);
        if (quotient != expected || zeroExtend(remainder) != expectedRem) begin
            $display("FAIL division pmtu=%d numerator=%d quotient=%d expected=%d remainder=%d", pmtu, numerator, quotient, expected, remainder);
            $finish(1);
        end
        checked <= checked + 1;
        step <= 0;
        if (index == 278527) begin
            index <= 0;
            pmtu <= pmtu + 1;
            if (pmtu == 7) begin
                $display("PASS: 2228224 radix4 quotient/remainder cases checked");
                $finish(0);
            end
        end
        else index <= index + 1;
    endrule
endmodule
endpackage
