package DoorbellBenchmark;
import CommonTypes::*;
import DoorbellIngress::*;
import FIFOF::*;
import TxMvpTypes::*;

interface DoorbellBenchmarkIfc;
    interface PipeIn#(SlotCfgReq) slotCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) slotCfgRespPipeOut;
    interface PipeIn#(QpCfgReq) qpCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) qpCfgRespPipeOut;
    interface PipeIn#(MrCfgReq) mrCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) mrCfgRespPipeOut;
    interface PipeIn#(PgtCfgReq) pgtCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) pgtCfgRespPipeOut;
    interface PipeIn#(GdrpDoorbellWrite) submissionPipeIn;
    interface PipeOut#(TxDmaReadRequest) dmaReadReqPipeOut;
endinterface

// Registered boundaries retain every configuration/data bit and backpressure.
(* synthesize *)
module mkDoorbellBenchmark(DoorbellBenchmarkIfc);
    let core <- mkDoorbellTxMvp(64'h1000);
    FIFOF#(SlotCfgReq) slotReq <- mkFIFOF;
    FIFOF#(TxCfgResp) slotResp <- mkFIFOF;
    FIFOF#(QpCfgReq) qpReq <- mkFIFOF;
    FIFOF#(TxCfgResp) qpResp <- mkFIFOF;
    FIFOF#(MrCfgReq) mrReq <- mkFIFOF;
    FIFOF#(TxCfgResp) mrResp <- mkFIFOF;
    FIFOF#(PgtCfgReq) pgtReq <- mkFIFOF;
    FIFOF#(TxCfgResp) pgtResp <- mkFIFOF;
    FIFOF#(GdrpDoorbellWrite) submissions <- mkFIFOF;
    FIFOF#(TxDmaReadRequest) dma <- mkFIFOF;
    rule inputSlot;
        core.slotConfig.request.enq(slotReq.first); slotReq.deq;
    endrule
    rule outputSlot;
        slotResp.enq(core.slotConfig.response.first); core.slotConfig.response.deq;
    endrule
    rule inputQp;
        core.qpConfig.request.enq(qpReq.first); qpReq.deq;
    endrule
    rule outputQp;
        qpResp.enq(core.qpConfig.response.first); core.qpConfig.response.deq;
    endrule
    rule inputMr;
        core.mrConfig.request.enq(mrReq.first); mrReq.deq;
    endrule
    rule outputMr;
        mrResp.enq(core.mrConfig.response.first); core.mrConfig.response.deq;
    endrule
    rule inputPgt;
        core.pgtConfig.request.enq(pgtReq.first); pgtReq.deq;
    endrule
    rule outputPgt;
        pgtResp.enq(core.pgtConfig.response.first); core.pgtConfig.response.deq;
    endrule
    rule inputSubmission;
        core.doorbellIn.enq(submissions.first); submissions.deq;
    endrule
    rule outputDma;
        dma.enq(core.dmaReadReqOut.first); core.dmaReadReqOut.deq;
    endrule
    interface slotCfgReqPipeIn = toPipeIn(slotReq);
    interface slotCfgRespPipeOut = toPipeOut(slotResp);
    interface qpCfgReqPipeIn = toPipeIn(qpReq);
    interface qpCfgRespPipeOut = toPipeOut(qpResp);
    interface mrCfgReqPipeIn = toPipeIn(mrReq);
    interface mrCfgRespPipeOut = toPipeOut(mrResp);
    interface pgtCfgReqPipeIn = toPipeIn(pgtReq);
    interface pgtCfgRespPipeOut = toPipeOut(pgtResp);
    interface submissionPipeIn = toPipeIn(submissions);
    interface dmaReadReqPipeOut = toPipeOut(dma);
endmodule
endpackage
