import RetxTypes::*;
import RetxStateManager::*;
import Vector::*;
import FIFOF::*;

interface E4ReplayLookupIfc;
    method Bit#(64) probe(Vector#(64, Jnl) rows, Bit#(32) handle);
endinterface

// P4: production generation-qualified replay lookup, isolated from the large
// manager so SAT explores all 64 row handles rather than timing out in FSM.
(* synthesize *)
module mkE4ReplayLookup(E4ReplayLookupIfc);
    method probe(rows, handle) = replayHandleHits(rows, handle);
endmodule

// P5: production M9 three-entry control queue (used by packet reserve).
(* synthesize *)
module mkE4SmallQueue3(FIFOF#(Bit#(32)));
    let dut <- mkRetxSmallQueue3;
    return dut;
endmodule

(* synthesize *)
module mkE4Retx(RetxStateManagerIfc);
    let dut <- mkRetxStateManager;
    return dut;
endmodule
