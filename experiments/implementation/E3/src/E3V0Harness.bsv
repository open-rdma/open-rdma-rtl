// Functional harness for E3 V0 fetch/decode; no assertion suppression.
package E3V0Harness;
import Assert::*;
import FIFOF::*;
import CommonTypes::*;
import E3V0::*;
import TxMvpTypes::*;
import Vector::*;
interface E3V0HarnessIfc;
    interface PipeIn#(Bit#(64)) addressIn;
    interface PipeOut#(Bit#(64)) readReqOut;
    interface PipeIn#(E3V0ReadResp) readRespIn;
    interface PipeOut#(TxDmaReadRequest) requestOut;
endinterface
module mkE3V0Harness(E3V0HarnessIfc);
    let dut <- mkE3V0;
    interface addressIn = dut.wqeAddressIn;
    interface readReqOut = dut.wqeReadReqOut;
    interface readRespIn = dut.wqeReadRespIn;
    interface requestOut = dut.requestOut;
endmodule
endpackage
