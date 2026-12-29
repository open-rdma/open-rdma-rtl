import RxTypes::*;
import RxOrderedQueueManager::*;

(* synthesize *)
module mkE4Ordered(RxOrderedQueueManagerIfc);
    let dut <- mkRxOrderedQueueManager;
    return dut;
endmodule
