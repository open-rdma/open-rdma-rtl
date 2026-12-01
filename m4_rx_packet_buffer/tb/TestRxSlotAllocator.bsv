package TestRxSlotAllocator;
import Assert::*;
import RxPacketBuffer::*;

(* synthesize *)
module mkTestRxSlotAllocator(Empty);
    Reg#(Bit#(16)) occupied <- mkReg(0);
    Reg#(Bool) slotsDone <- mkReg(False);
    Reg#(Bit#(13)) remaining <- mkReg(0);
    Reg#(Bit#(6)) incoming <- mkReg(0);
    rule verify(!slotsDone);
        Bit#(16) expected = 0;
        Bool selected = False;
        Bit#(4) expectedIndex = 0;
        for (Integer i = 0; i < 16; i = i + 1) begin
            if (!selected && occupied[i] == 0) begin
                expected[i] = 1;
                expectedIndex = fromInteger(i);
                selected = True;
            end
        end
        let actualMask = rxFreeSlotMask(occupied);
        let actualSlot = rxFindFreeSlot(occupied);
        dynamicAssert(actualMask == expected, "one-hot slot allocation mismatch");
        dynamicAssert(tpl_1(actualSlot) == selected, "slot availability mismatch");
        dynamicAssert(!selected || tpl_2(actualSlot) == expectedIndex, "slot index mismatch");
        if (occupied == '1) begin
            $display("PASS: 65536 occupied masks checked");
            slotsDone <= True;
        end
        occupied <= occupied + 1;
    endrule
    rule verifyBudget(slotsDone);
        dynamicAssert(rxBufferBytesFit(remaining, incoming) == (remaining >= zeroExtend(incoming)),
            "remaining-byte comparison mismatch");
        incoming <= incoming + 1;
        if (incoming == '1) begin
            remaining <= remaining + 1;
            if (remaining == '1) begin
                $display("PASS: 524288 byte-budget comparisons checked");
                $finish(0);
            end
        end
    endrule
endmodule
endpackage
