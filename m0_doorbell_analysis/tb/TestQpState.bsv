import CommonTypes::*;
import TxTables::*;

(* synthesize *)
module mkTestQpState(QpStateIfc);
    let dut <- mkQpState;
    return dut;
endmodule
