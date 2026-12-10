import CommonTypes::*;
import TxPacketCountPipeline::*;

(* synthesize *)
module mkTestQpPacketCount(ServerP#(QpCountReq, QpCountResp));
    let dut <- mkQpPacketCountPipeline;
    return dut;
endmodule
