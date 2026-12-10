package DmaEngineBenchmark;

import FIFOF::*;
import SpecialFIFOs::*;
import Connectable::*;
import CommonTypes::*;
import DmaTypes::*;
import DmaEngine::*;

interface DmaEngineBenchmarkIfc;
    interface PipeIn#(DmaChunkReq) chunkPipeIn;
    interface PipeOut#(DmaReadRequest) dmaReadReqPipeOut;
    interface PipeIn#(DmaCompletionBeat) dmaCompletionPipeIn;
    interface PipeOut#(DmaPayloadBeat) payloadPipeOut;
    interface PipeOut#(DmaMessageDone) messageDonePipeOut;
endinterface

// Registered input boundaries prevent virtual pin placement from limiting the core.
// Payload/done retain the production handshake: a buffered payload dequeue must
// not release a message ID before the external consumer accepts its last beat.
(* synthesize *)
module mkDmaEngineBenchmark(DmaEngineBenchmarkIfc);
    let core <- mkDmaEngine;
    FIFOF#(DmaChunkReq) chunks <- mkFIFOF;
    FIFOF#(DmaCompletionBeat) completions <- mkPipelineFIFOF;
    FIFOF#(DmaReadRequest) requests <- mkFIFOF;
    mkConnection(toPipeOut(chunks), core.chunkIn);
    mkConnection(toPipeOut(completions), core.dmaCompletionIn);
    mkConnection(core.dmaReadReqOut, toPipeIn(requests));

    interface chunkPipeIn = toPipeIn(chunks);
    interface dmaReadReqPipeOut = toPipeOut(requests);
    interface dmaCompletionPipeIn = toPipeIn(completions);
    interface payloadPipeOut = core.payloadOut;
    interface messageDonePipeOut = core.messageDoneOut;
endmodule

endpackage
