package SlotMapping;
import BRAMCore::*;
import FIFOF::*;
import Assert::*;
import Vector::*;
import CommonTypes::*;
import TxMvpTypes::*;
import TxTables::*;

(* synthesize *)
module mkSlotRegisters(SlotTableIfc);
    let original <- mkSlotTable;
    return original;
endmodule

// Same external slot service, synchronous single-port read. Legal experiments
// quiesce the data plane before configuration (no read/write collision claim).
(* synthesize *)
module mkSlotRam(SlotTableIfc);
    BRAM_PORT#(TxSlotIndex, PayloadSlot) slots <- mkBRAMCore1(16, False);
    Vector#(16, Reg#(Bool)) initialized <- replicateM(mkReg(False));
    FIFOF#(SlotQueryReq) requests <- mkSizedFIFOF(2);
    FIFOF#(SlotQueryResp) responses <- mkSizedFIFOF(2);
    FIFOF#(SlotCfgReq) writes <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) acks <- mkSizedFIFOF(2);
    Reg#(Maybe#(TxSlotId)) pending <- mkReg(tagged Invalid);

    rule configure (!isValid(pending));
        let w = writes.first;
        writes.deq;
        slots.put(True, w.index, w.entry);
        initialized[w.index] <= w.entry.valid == 1;
        acks.enq(TxCfgResp { success: 1 });
    endrule
    rule issue (!isValid(pending) && !writes.notEmpty);
        let id = requests.first.slotId;
        TxSlotIndex index = truncate(id);
        dynamicAssert(id < 16, "TX MVP slot index out of range");
        dynamicAssert(initialized[index], "TX MVP queried invalid slot");
        requests.deq;
        slots.put(False, index, unpack(0));
        pending <= tagged Valid id;
    endrule
    rule collect (pending matches tagged Valid .id);
        responses.enq(SlotQueryResp { slotId: id, entry: slots.read });
        pending <= tagged Invalid;
    endrule
    interface query = toServerP(toPipeIn(requests), toPipeOut(responses));
    interface cfg = toServerP(toPipeIn(writes), toPipeOut(acks));
endmodule
endpackage
