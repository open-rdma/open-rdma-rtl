// E1 experiment-local observation wrapper around the existing M0 -> M3 chain.
// Production modules are instantiated unchanged.  It exposes the raw doorbell
// as a PipeIn so cocotb can timestamp the exact RDY/EN handshake.  This is
// simulation observability, not a claim about an on-chip register interface.
import CommonTypes :: *;
import Assert :: *;
import Connectable :: *;
import FIFOF :: *;
import DmaPhaseAIntegration :: *;
import DmaTypes :: *;
import DoorbellIngress :: *;
import M0MessageAdapter :: *;
import MrcTxTypes :: *;
import TxTypes :: *;
import TxMvpTypes :: *;

interface E1M0DoorbellChain;
    interface PipeIn#(GdrpDoorbellWrite) submissionPipeIn;
    interface PipeIn#(SlotCfgReq) slotCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) slotCfgRespPipeOut;
    interface PipeIn#(QpCfgReq) qpCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) qpCfgRespPipeOut;
    interface PipeIn#(MrCfgReq) mrCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) mrCfgRespPipeOut;
    interface PipeIn#(PgtCfgReq) pgtCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) pgtCfgRespPipeOut;
    interface PipeOut#(TxDmaReadRequest) probeRequestPipeOut;
    interface PipeOut#(MessageContext) probeContextPipeOut;
    interface PipeOut#(DmaReadRequest) dmaReadReqPipeOut;
    interface PipeIn#(DmaCompletionBeat) dmaCompletionPipeIn;
    interface PipeOut#(EthPacket) channel0PipeOut;
    interface PipeOut#(EthPacket) channel1PipeOut;
    interface PipeOut#(EthPacket) channel2PipeOut;
    interface PipeOut#(EthPacket) channel3PipeOut;
    interface PipeOut#(TxCommit) txCommitPipeOut;
    interface PipeOut#(TxEgressEvent) txEgressPipeOut;
    interface PipeOut#(DmaMessageDone) dmaMessageDonePipeOut;
    interface PipeIn#(MrcSourceProfileConfig) sourceRouteConfigPipeIn;
    interface PipeIn#(MrcEvEntryConfig) evEntryConfigPipeIn;
    interface PipeIn#(MrcPathTableEntry) pathTableConfigPipeIn;
    interface PipeIn#(MrcEvPolicyConfig) evPolicyConfigPipeIn;
    interface PipeIn#(MrcPortStatusUpdate) portStatusPipeIn;
    interface PipeIn#(MrcPathFeedback) pathFeedbackPipeIn;
    interface PipeOut#(MrcProbeRequest) probePipeOut;
    interface PipeOut#(MrcNoPathEvent) noPathPipeOut;
    interface PipeIn#(MrcTxCfgReq) configPipeIn;
    interface PipeOut#(CfgResp) configRespPipeOut;
    // Read-only experiment metrics. These observe externally visible ready /
    // backpressure at the wrapper seams; they are not internal FIFO occupancy.
    method UInt#(32) metricCycles;
    method UInt#(32) metricRequestForwardBlocked;
    method UInt#(32) metricContextForwardBlocked;
    method UInt#(32) metricChunkForwardBlocked;
    method UInt#(32) metricForwardedRequests;
    method UInt#(32) metricForwardedContexts;
endinterface

(* synthesize *)
module mkE1M0DoorbellChain(E1M0DoorbellChain);
    DoorbellTxMvpIfc m0 <- mkDoorbellTxMvp(64'h0000_0000_0000_1000);
    let glue <- mkM0MessageAdapter;
    let chain <- mkDmaPhaseAIntegration;
    // Whole-run observation capacity: E1 supports at most 128 messages x 16
    // chunks (16KiB/1KiB) = 2048 request records. The probe therefore cannot
    // fill or backpressure production for any legal E1 workload. A counter
    // fail-stops if a future workload exceeds the documented capacity.
    FIFOF#(TxDmaReadRequest) requestProbe <- mkSizedFIFOF(4096);
    FIFOF#(MessageContext) contextProbe <- mkSizedFIFOF(256);
    Reg#(UInt#(32)) observedRequests <- mkReg(0);
    Reg#(UInt#(32)) observedContexts <- mkReg(0);
    Reg#(UInt#(32)) rMetricCycles <- mkReg(0);
    Reg#(UInt#(32)) rMetricRequestForwardBlocked <- mkReg(0);
    Reg#(UInt#(32)) rMetricContextForwardBlocked <- mkReg(0);
    Reg#(UInt#(32)) rMetricChunkForwardBlocked <- mkReg(0);
    Reg#(UInt#(32)) rMetricForwardedRequests <- mkReg(0);
    Reg#(UInt#(32)) rMetricForwardedContexts <- mkReg(0);
    rule countMetrics;
        rMetricCycles <= rMetricCycles + 1;
        if (m0.dmaReadReqOut.notEmpty == 1 &&
            !(requestProbe.notFull && glue.requestIn.notFull == 1))
            rMetricRequestForwardBlocked <= rMetricRequestForwardBlocked + 1;
        if (glue.contextOut.notEmpty == 1 &&
            !(contextProbe.notFull && chain.contextIn.notFull == 1))
            rMetricContextForwardBlocked <= rMetricContextForwardBlocked + 1;
        if (glue.chunkOut.notEmpty == 1 && !(chain.chunkIn.notFull == 1))
            rMetricChunkForwardBlocked <= rMetricChunkForwardBlocked + 1;
    endrule
    // Single forwarding rule owns both source dequeue and probe enqueue.
    // Capacity exceeds every legal E1 workload, so this cannot backpressure.
    rule forwardRequest (m0.dmaReadReqOut.notEmpty == 1 && requestProbe.notFull && glue.requestIn.notFull == 1);
        requestProbe.enq(m0.dmaReadReqOut.first);
        glue.requestIn.enq(m0.dmaReadReqOut.first);
        m0.dmaReadReqOut.deq;
        observedRequests <= observedRequests + 1;
        rMetricForwardedRequests <= rMetricForwardedRequests + 1;
        dynamicAssert(observedRequests < 4096, "E1_REQUEST_PROBE_CAPACITY_EXCEEDED");
    endrule
    rule forwardContext (glue.contextOut.notEmpty == 1 && contextProbe.notFull && chain.contextIn.notFull == 1);
        contextProbe.enq(glue.contextOut.first);
        chain.contextIn.enq(glue.contextOut.first);
        glue.contextOut.deq;
        observedContexts <= observedContexts + 1;
        rMetricForwardedContexts <= rMetricForwardedContexts + 1;
        dynamicAssert(observedContexts < 256, "E1_CONTEXT_PROBE_CAPACITY_EXCEEDED");
    endrule
    // The forwarding rules above own source dequeue; explicit glue connections
    // below enqueue into the production FIFOs, giving one producer and one
    // consumer for each seam.
    mkConnection(glue.chunkOut, chain.chunkIn);
    interface submissionPipeIn = m0.doorbellIn;
    interface slotCfgReqPipeIn = m0.slotConfig.request;
    interface slotCfgRespPipeOut = m0.slotConfig.response;
    interface qpCfgReqPipeIn = m0.qpConfig.request;
    interface qpCfgRespPipeOut = m0.qpConfig.response;
    interface mrCfgReqPipeIn = m0.mrConfig.request;
    interface mrCfgRespPipeOut = m0.mrConfig.response;
    interface pgtCfgReqPipeIn = m0.pgtConfig.request;
    interface pgtCfgRespPipeOut = m0.pgtConfig.response;
    interface probeRequestPipeOut = toPipeOut(requestProbe);
    interface probeContextPipeOut = toPipeOut(contextProbe);
    interface dmaReadReqPipeOut = chain.dmaReadReqOut;
    interface dmaCompletionPipeIn = chain.dmaCompletionIn;
    interface channel0PipeOut = chain.channel0Out;
    interface channel1PipeOut = chain.channel1Out;
    interface channel2PipeOut = chain.channel2Out;
    interface channel3PipeOut = chain.channel3Out;
    interface txCommitPipeOut = chain.txCommitOut;
    interface txEgressPipeOut = chain.txEgressOut;
    interface dmaMessageDonePipeOut = chain.dmaMessageDoneOut;
    interface sourceRouteConfigPipeIn = chain.sourceRouteConfigIn;
    interface evEntryConfigPipeIn = chain.evEntryConfigIn;
    interface pathTableConfigPipeIn = chain.pathTableConfigIn;
    interface evPolicyConfigPipeIn = chain.evPolicyConfigIn;
    interface portStatusPipeIn = chain.portStatusIn;
    interface pathFeedbackPipeIn = chain.pathFeedbackIn;
    interface probePipeOut = chain.probeOut;
    interface noPathPipeOut = chain.noPathOut;
    interface configPipeIn = chain.configServer.request;
    interface configRespPipeOut = chain.configServer.response;
    method metricCycles = rMetricCycles;
    method metricRequestForwardBlocked = rMetricRequestForwardBlocked;
    method metricContextForwardBlocked = rMetricContextForwardBlocked;
    method metricChunkForwardBlocked = rMetricChunkForwardBlocked;
    method metricForwardedRequests = rMetricForwardedRequests;
    method metricForwardedContexts = rMetricForwardedContexts;
endmodule
