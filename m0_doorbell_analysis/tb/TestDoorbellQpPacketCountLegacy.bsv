import CommonTypes::*;
import TxPacketCountPipeline::*;

(* synthesize *)
module mkTestDoorbellQpPacketCountLegacy(ServerP#(QpCountReq, QpCountResp));
    let dut <- mkQpPacketCountPipeline#(False);
    return dut;
endmodule
