package MrcFifos;

import Assert::*;
import FIFOF::*;
import ConfigReg::*;
import RWire::*;

// Readiness is a registered occupancy value, independent of the primitive's
// notFull/notEmpty scheduling order. No combinational bypass or ready chain.
module mkMrcFIFOF#(Integer depth)(FIFOF#(element))
    provisos (Bits#(element, width));
    staticAssert(depth > 0 && depth <= 15, "M3 shallow FIFO depth exceeds counter range");
    FIFOF#(element) fifo;
    if (depth == 2)
        fifo <- mkMrcRingFIFOF2;
    else if (depth <= 3)
        fifo <- mkMrcCounterFIFOF(depth, 2'b0);
    else if (depth <= 7)
        fifo <- mkMrcCounterFIFOF(depth, 3'b0);
    else
        fifo <- mkMrcCounterFIFOF(depth, 4'b0);
    return fifo;
endmodule

// Fixed data slots avoid dequeue-controlled movement across the wide bus.
module mkMrcRingFIFOF2(FIFOF#(element)) provisos (Bits#(element, width));
    Reg#(element) data0 <- mkRegU;
    Reg#(element) data1 <- mkRegU;
    Reg#(Bool) readSlot <- mkConfigReg(False);
    Reg#(Bool) writeSlot <- mkConfigReg(False);
    Reg#(UInt#(2)) occupied <- mkConfigReg(0);
    PulseWire pushed <- mkPulseWire;
    PulseWire popped <- mkPulseWire;

    rule updateOccupancy;
        if (pushed && !popped) occupied <= occupied + 1;
        else if (popped && !pushed) occupied <= occupied - 1;
    endrule

    method Action enq(element value) if (occupied < 2);
        if (writeSlot) data1 <= value;
        else data0 <= value;
        writeSlot <= !writeSlot;
        pushed.send;
    endmethod
    method element first if (occupied != 0);
        return readSlot ? data1 : data0;
    endmethod
    method Action deq if (occupied != 0);
        readSlot <= !readSlot;
        popped.send;
    endmethod
    method Bool notFull = occupied < 2;
    method Bool notEmpty = occupied != 0;
    method Action clear;
        readSlot <= False;
        writeSlot <= False;
        occupied <= 0;
    endmethod
endmodule

module mkMrcCounterFIFOF#(Integer depth, Bit#(countWidth) widthWitness)(FIFOF#(element))
    provisos (Bits#(element, width));
    FIFOF#(element) storage <- mkUGSizedFIFOF(depth);
    Reg#(UInt#(countWidth)) occupied <- mkConfigReg(0);
    PulseWire pushed <- mkPulseWire;
    PulseWire popped <- mkPulseWire;

    rule updateOccupancy;
        if (pushed && !popped)
            occupied <= occupied + 1;
        else if (popped && !pushed)
            occupied <= occupied - 1;
    endrule

    method Action enq(element value) if (occupied < fromInteger(depth));
        storage.enq(value);
        pushed.send;
    endmethod
    method element first if (occupied != 0);
        return storage.first;
    endmethod
    method Action deq if (occupied != 0);
        storage.deq;
        popped.send;
    endmethod
    method Bool notFull = occupied < fromInteger(depth);
    method Bool notEmpty = occupied != 0;
    method Action clear;
        storage.clear;
        occupied <= 0;
    endmethod
endmodule

endpackage
