package RxPacketBufferBenchmark;
import Vector::*;
import FIFOF::*;
import CommonTypes::*;
import RxTypes::*;
import RxPacketBuffer::*;

interface RxPacketBufferBenchmarkIfc;
    interface PipeIn#(RxWireBeat) lane0In;
    interface PipeIn#(RxWireBeat) lane1In;
    interface PipeIn#(RxWireBeat) lane2In;
    interface PipeIn#(RxWireBeat) lane3In;
    interface PipeOut#(RxBufferedFrame) lane0Frame;
    interface PipeOut#(RxBufferedFrame) lane1Frame;
    interface PipeOut#(RxBufferedFrame) lane2Frame;
    interface PipeOut#(RxBufferedFrame) lane3Frame;
    interface PipeIn#(RxPayloadReadRequest) lane0ReadIn;
    interface PipeIn#(RxPayloadReadRequest) lane1ReadIn;
    interface PipeIn#(RxPayloadReadRequest) lane2ReadIn;
    interface PipeIn#(RxPayloadReadRequest) lane3ReadIn;
    interface PipeOut#(RxPayloadReadResponse) lane0ReadOut;
    interface PipeOut#(RxPayloadReadResponse) lane1ReadOut;
    interface PipeOut#(RxPayloadReadResponse) lane2ReadOut;
    interface PipeOut#(RxPayloadReadResponse) lane3ReadOut;
    interface PipeIn#(RxBufferRelease) lane0ReleaseIn;
    interface PipeIn#(RxBufferRelease) lane1ReleaseIn;
    interface PipeIn#(RxBufferRelease) lane2ReleaseIn;
    interface PipeIn#(RxBufferRelease) lane3ReleaseIn;
    interface PipeOut#(RxError) lane0Error;
    interface PipeOut#(RxError) lane1Error;
    interface PipeOut#(RxError) lane2Error;
    interface PipeOut#(RxError) lane3Error;
endinterface

// FIFO2 boundaries isolate virtual stimulus/observation pins from core timing.
// No stimulus is tied off: every lane and every payload bit remains observable.
(* synthesize *)
module mkRxPacketBufferBenchmark(RxPacketBufferBenchmarkIfc);
    let core <- mkRxPacketBuffer;
    Vector#(RxLaneCount, FIFOF#(RxWireBeat)) inputs <- replicateM(mkFIFOF);
    Vector#(RxLaneCount, FIFOF#(RxBufferedFrame)) frames <- replicateM(mkFIFOF);
    Vector#(RxLaneCount, FIFOF#(RxPayloadReadRequest)) reads <- replicateM(mkFIFOF);
    Vector#(RxLaneCount, FIFOF#(RxPayloadReadResponse)) responses <- replicateM(mkFIFOF);
    Vector#(RxLaneCount, FIFOF#(RxBufferRelease)) releases <- replicateM(mkFIFOF);
    Vector#(RxLaneCount, FIFOF#(RxError)) errors <- replicateM(mkFIFOF);
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        rule inputBeat;
            core.ports[i].enq(inputs[i].first);
            inputs[i].deq;
        endrule
        rule outputFrame;
            frames[i].enq(core.frames[i].first);
            core.frames[i].deq;
        endrule
        rule inputRead;
            core.readRequests[i].enq(reads[i].first);
            reads[i].deq;
        endrule
        rule outputRead;
            responses[i].enq(core.readResponses[i].first);
            core.readResponses[i].deq;
        endrule
        rule inputRelease;
            core.releases[i].enq(releases[i].first);
            releases[i].deq;
        endrule
        rule outputError;
            errors[i].enq(core.errors[i].first);
            core.errors[i].deq;
        endrule
    end
    interface lane0In = toPipeIn(inputs[0]);
    interface lane1In = toPipeIn(inputs[1]);
    interface lane2In = toPipeIn(inputs[2]);
    interface lane3In = toPipeIn(inputs[3]);
    interface lane0Frame = toPipeOut(frames[0]);
    interface lane1Frame = toPipeOut(frames[1]);
    interface lane2Frame = toPipeOut(frames[2]);
    interface lane3Frame = toPipeOut(frames[3]);
    interface lane0ReadIn = toPipeIn(reads[0]);
    interface lane1ReadIn = toPipeIn(reads[1]);
    interface lane2ReadIn = toPipeIn(reads[2]);
    interface lane3ReadIn = toPipeIn(reads[3]);
    interface lane0ReadOut = toPipeOut(responses[0]);
    interface lane1ReadOut = toPipeOut(responses[1]);
    interface lane2ReadOut = toPipeOut(responses[2]);
    interface lane3ReadOut = toPipeOut(responses[3]);
    interface lane0ReleaseIn = toPipeIn(releases[0]);
    interface lane1ReleaseIn = toPipeIn(releases[1]);
    interface lane2ReleaseIn = toPipeIn(releases[2]);
    interface lane3ReleaseIn = toPipeIn(releases[3]);
    interface lane0Error = toPipeOut(errors[0]);
    interface lane1Error = toPipeOut(errors[1]);
    interface lane2Error = toPipeOut(errors[2]);
    interface lane3Error = toPipeOut(errors[3]);
endmodule
endpackage
