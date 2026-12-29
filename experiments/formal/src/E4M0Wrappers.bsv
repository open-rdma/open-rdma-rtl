import CommonTypes::*;
import TxMvpTypes::*;
import TxPacketCountPipeline::*;
import DoorbellIngress::*;
import TxTables::*;

// Real DUT wrappers. Formal inputs are separate from production RTL.
(* synthesize *)
module mkE4Decoder(DoorbellDecoderIfc);
    let dut <- mkDoorbellDecoder(64'h0000000010000000);
    return dut;
endmodule

(* synthesize *)
module mkE4QpState(QpStateIfc);
    let dut <- mkQpState;
    return dut;
endmodule
