package TestReplay;
import RetxReplayStore::*;
(* synthesize *)
module mkTestReplay(RetxReplayStoreIfc);
    let dut <- mkRetxReplayStore;
    return dut;
endmodule
endpackage
