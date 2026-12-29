package FullChainBenchmark;

import CommonTypes :: *;
import E2eTop :: *;
import FIFOF :: *;
import RetxTypes :: *;
import RxTypes :: *;
import TestGpuNs3Retx :: *;
import TestNs3Retx :: *;

module mkInputBoundary#(PipeIn#(t) sink)(PipeIn#(t)) provisos(Bits#(t, n));
    FIFOF#(t) q <- mkFIFOF;
    rule forwardInput;
        sink.enq(q.first);
        q.deq;
    endrule
    return toPipeIn(q);
endmodule

module mkOutputBoundary#(PipeOut#(t) source)(PipeOut#(t)) provisos(Bits#(t, n));
    FIFOF#(t) q <- mkFIFOF;
    rule forwardOutput;
        q.enq(source.first);
        source.deq;
    endrule
    return toPipeOut(q);
endmodule

// These simulation aliases already have an internal producer/consumer. Keep
// the BFM port names but never permit a bypass or a second dequeue.
function PipeIn#(t) closedInput();
    return (interface PipeIn;
        method Action enq(t value) if (False); noAction; endmethod
        method Bit#(1) notFull = 0;
    endinterface);
endfunction

function PipeOut#(t) closedOutput() provisos(Bits#(t, n));
    return (interface PipeOut;
        method t first if (False); return unpack(0); endmethod
        method Action deq if (False); noAction; endmethod
        method Bit#(1) notEmpty = 0;
    endinterface);
endfunction

// Serialize setup commands so that start cannot overtake configuration.
typedef union tagged {
    RxEpoch Epoch;
    RxNetworkConfig Network;
    Tuple2#(RxQpIndex, RxQpConfig) Qp;
    RxQpConfig QpZero;
    void Start;
    Tuple2#(Bit#(32), Bit#(32)) Sessions;
    Tuple2#(Bit#(2), RetxQpConfigHw) RetxQp;
    RetxQpConfigHw RetxZero;
    Bit#(16) RetxEpoch;
} SetupCommand deriving(Bits);

(* synthesize *)
module mkFullChainBenchmark(TestGpuNs3Retx);
    let dut <- mkTestGpuNs3Retx;
    let linkIfc = dut.core.link;
    FIFOF#(SetupCommand) setupQ <- mkFIFOF;
    rule applyEpoch (setupQ.first matches tagged Epoch .v);
        linkIfc.configureEpoch(v);
        setupQ.deq;
    endrule
    rule applyNetwork (setupQ.first matches tagged Network .v);
        linkIfc.configureNetwork(v);
        setupQ.deq;
    endrule
    rule applyQp (setupQ.first matches tagged Qp {.i, .v});
        linkIfc.configureQp(i, v);
        setupQ.deq;
    endrule
    rule applyQpZero (setupQ.first matches tagged QpZero .v);
        linkIfc.configureQp0(v);
        setupQ.deq;
    endrule
    rule applyStart (setupQ.first matches tagged Start);
        linkIfc.start;
        setupQ.deq;
    endrule
    rule applySessions (setupQ.first matches tagged Sessions {.h, .n});
        linkIfc.configureRetx(h, n);
        setupQ.deq;
    endrule
    rule applyRetxQp (setupQ.first matches tagged RetxQp {.i, .v});
        linkIfc.configureRetxQpAt(i, v);
        setupQ.deq;
    endrule
    rule applyRetxZero (setupQ.first matches tagged RetxZero .v);
        linkIfc.configureRetxQp0(v);
        setupQ.deq;
    endrule
    rule applyRetxEpoch (setupQ.first matches tagged RetxEpoch .v);
        linkIfc.setRetxEpoch(v);
        setupQ.deq;
    endrule

    let boundary_doorbellPipeIn <- mkInputBoundary(dut.doorbellPipeIn);
    let boundary_slotCfgReqPipeIn <- mkInputBoundary(dut.core.slotCfgReqPipeIn);
    let boundary_slotCfgRespPipeOut <- mkOutputBoundary(dut.core.slotCfgRespPipeOut);
    let boundary_qpCfgReqPipeIn <- mkInputBoundary(dut.core.qpCfgReqPipeIn);
    let boundary_qpCfgRespPipeOut <- mkOutputBoundary(dut.core.qpCfgRespPipeOut);
    let boundary_mrCfgReqPipeIn <- mkInputBoundary(dut.core.mrCfgReqPipeIn);
    let boundary_mrCfgRespPipeOut <- mkOutputBoundary(dut.core.mrCfgRespPipeOut);
    let boundary_pgtCfgReqPipeIn <- mkInputBoundary(dut.core.pgtCfgReqPipeIn);
    let boundary_pgtCfgRespPipeOut <- mkOutputBoundary(dut.core.pgtCfgRespPipeOut);
    let boundary_dmaReadReqPipeOut <- mkOutputBoundary(dut.core.dmaReadReqPipeOut);
    let boundary_dmaCompletionPipeIn <- mkInputBoundary(dut.core.dmaCompletionPipeIn);
    let boundary_dmaMessageDonePipeOut <- mkOutputBoundary(dut.core.dmaMessageDonePipeOut);
    let boundary_txCommitPipeOut <- mkOutputBoundary(dut.core.txCommitPipeOut);
    let boundary_txConfigIn <- mkInputBoundary(linkIfc.txConfigIn);
    let boundary_txConfigOut <- mkOutputBoundary(linkIfc.txConfigOut);
    let boundary_txSourceRouteConfigIn <- mkInputBoundary(linkIfc.txSourceRouteConfigIn);
    let boundary_txChannel0Out <- mkOutputBoundary(linkIfc.txChannel0Out);
    let boundary_txChannel1Out <- mkOutputBoundary(linkIfc.txChannel1Out);
    let boundary_txChannel2Out <- mkOutputBoundary(linkIfc.txChannel2Out);
    let boundary_txChannel3Out <- mkOutputBoundary(linkIfc.txChannel3Out);
    let boundary_txEgressOut <- mkOutputBoundary(linkIfc.txEgressOut);
    let boundary_rxLane0 <- mkInputBoundary(linkIfc.rxLane0);
    let boundary_rxLane1 <- mkInputBoundary(linkIfc.rxLane1);
    let boundary_rxLane2 <- mkInputBoundary(linkIfc.rxLane2);
    let boundary_rxLane3 <- mkInputBoundary(linkIfc.rxLane3);
    let boundary_rxDmaRequest0 <- mkOutputBoundary(linkIfc.rxDmaRequest0);
    let boundary_rxDmaRequest1 <- mkOutputBoundary(linkIfc.rxDmaRequest1);
    let boundary_rxDmaRequest2 <- mkOutputBoundary(linkIfc.rxDmaRequest2);
    let boundary_rxDmaRequest3 <- mkOutputBoundary(linkIfc.rxDmaRequest3);
    let boundary_rxDmaPayload0 <- mkOutputBoundary(linkIfc.rxDmaPayload0);
    let boundary_rxDmaPayload1 <- mkOutputBoundary(linkIfc.rxDmaPayload1);
    let boundary_rxDmaPayload2 <- mkOutputBoundary(linkIfc.rxDmaPayload2);
    let boundary_rxDmaPayload3 <- mkOutputBoundary(linkIfc.rxDmaPayload3);
    let boundary_rxDmaCompletion0 <- mkInputBoundary(linkIfc.rxDmaCompletion0);
    let boundary_rxDmaCompletion1 <- mkInputBoundary(linkIfc.rxDmaCompletion1);
    let boundary_rxDmaCompletion2 <- mkInputBoundary(linkIfc.rxDmaCompletion2);
    let boundary_rxDmaCompletion3 <- mkInputBoundary(linkIfc.rxDmaCompletion3);
    let boundary_rxCompletionOut <- mkOutputBoundary(linkIfc.rxCompletionOut);
    let boundary_rxErrorsOut <- mkOutputBoundary(linkIfc.rxErrorsOut);
    let boundary_rxFeedbackObsOut <- mkOutputBoundary(linkIfc.rxFeedbackObsOut);
    let boundary_rxTxFeedbackOut <- mkOutputBoundary(linkIfc.rxTxFeedbackOut);
    let boundary_rxEcnOut <- mkOutputBoundary(linkIfc.rxEcnOut);
    let boundary_rxOrderedCreditOut <- mkOutputBoundary(linkIfc.rxOrderedCreditOut);
    let boundary_retxSnapshotReqIn <- mkInputBoundary(linkIfc.retxSnapshotReqIn);
    let boundary_retxReportHeaderOut <- mkOutputBoundary(linkIfc.retxReportHeaderOut);
    let boundary_retxReportEntryOut <- mkOutputBoundary(linkIfc.retxReportEntryOut);
    let boundary_retxNotificationOut <- mkOutputBoundary(linkIfc.retxNotificationOut);
    let boundary_retxOnDemandIn <- mkInputBoundary(linkIfc.retxOnDemandIn);
    let boundary_retxOnDemandOut <- mkOutputBoundary(linkIfc.retxOnDemandOut);
    let boundary_retxRetryIn <- mkInputBoundary(linkIfc.retxRetryIn);
    let boundary_retxResultOut <- mkOutputBoundary(linkIfc.retxResultOut);
    let boundary_retxReleaseOut <- mkOutputBoundary(linkIfc.retxReleaseOut);

    interface doorbellPipeIn = boundary_doorbellPipeIn;
    interface TestNs3Retx core;
        interface submissionPipeIn = closedInput();
        interface slotCfgReqPipeIn = boundary_slotCfgReqPipeIn;
        interface slotCfgRespPipeOut = boundary_slotCfgRespPipeOut;
        interface qpCfgReqPipeIn = boundary_qpCfgReqPipeIn;
        interface qpCfgRespPipeOut = boundary_qpCfgRespPipeOut;
        interface mrCfgReqPipeIn = boundary_mrCfgReqPipeIn;
        interface mrCfgRespPipeOut = boundary_mrCfgRespPipeOut;
        interface pgtCfgReqPipeIn = boundary_pgtCfgReqPipeIn;
        interface pgtCfgRespPipeOut = boundary_pgtCfgRespPipeOut;
        interface dmaReadReqPipeOut = boundary_dmaReadReqPipeOut;
        interface dmaCompletionPipeIn = boundary_dmaCompletionPipeIn;
        interface dmaMessageDonePipeOut = boundary_dmaMessageDonePipeOut;
        interface txCommitPipeOut = boundary_txCommitPipeOut;
        interface E2eTopIfc link;
            method Action configureEpoch(v) = setupQ.enq(tagged Epoch v);
            method Action configureNetwork(v) = setupQ.enq(tagged Network v);
            method Action configureQp(i, v) = setupQ.enq(tagged Qp tuple2(i, v));
            method Action configureQp0(v) = setupQ.enq(tagged QpZero v);
            method Action start = setupQ.enq(tagged Start);
            method Action configureRetx(h, n) = setupQ.enq(tagged Sessions tuple2(h, n));
            method Action configureRetxQpAt(i, v) = setupQ.enq(tagged RetxQp tuple2(i, v));
            method Action configureRetxQp0(v) = setupQ.enq(tagged RetxZero v);
            method Action setRetxEpoch(v) = setupQ.enq(tagged RetxEpoch v);
            interface txContextIn = closedInput();
            interface txPayloadIn = closedInput();
            interface txConfigIn = boundary_txConfigIn;
            interface txConfigOut = boundary_txConfigOut;
            interface txSourceRouteConfigIn = boundary_txSourceRouteConfigIn;
            interface txChannel0Out = boundary_txChannel0Out;
            interface txChannel1Out = boundary_txChannel1Out;
            interface txChannel2Out = boundary_txChannel2Out;
            interface txChannel3Out = boundary_txChannel3Out;
            interface txCommitOut = closedOutput();
            interface txEgressOut = boundary_txEgressOut;
            interface rxLane0 = boundary_rxLane0;
            interface rxLane1 = boundary_rxLane1;
            interface rxLane2 = boundary_rxLane2;
            interface rxLane3 = boundary_rxLane3;
            interface rxDmaRequest0 = boundary_rxDmaRequest0;
            interface rxDmaRequest1 = boundary_rxDmaRequest1;
            interface rxDmaRequest2 = boundary_rxDmaRequest2;
            interface rxDmaRequest3 = boundary_rxDmaRequest3;
            interface rxDmaPayload0 = boundary_rxDmaPayload0;
            interface rxDmaPayload1 = boundary_rxDmaPayload1;
            interface rxDmaPayload2 = boundary_rxDmaPayload2;
            interface rxDmaPayload3 = boundary_rxDmaPayload3;
            interface rxDmaCompletion0 = boundary_rxDmaCompletion0;
            interface rxDmaCompletion1 = boundary_rxDmaCompletion1;
            interface rxDmaCompletion2 = boundary_rxDmaCompletion2;
            interface rxDmaCompletion3 = boundary_rxDmaCompletion3;
            interface rxCompletionOut = boundary_rxCompletionOut;
            interface rxErrorsOut = boundary_rxErrorsOut;
            interface rxFeedbackObsOut = boundary_rxFeedbackObsOut;
            interface rxTxFeedbackOut = boundary_rxTxFeedbackOut;
            interface rxEcnOut = boundary_rxEcnOut;
            interface rxOrderedCreditOut = boundary_rxOrderedCreditOut;
            interface retxSnapshotReqIn = boundary_retxSnapshotReqIn;
            interface retxReportHeaderOut = boundary_retxReportHeaderOut;
            interface retxReportEntryOut = boundary_retxReportEntryOut;
            interface retxNotificationOut = boundary_retxNotificationOut;
            interface retxOnDemandIn = boundary_retxOnDemandIn;
            interface retxOnDemandOut = boundary_retxOnDemandOut;
            interface retxRetryIn = boundary_retxRetryIn;
            interface retxResultOut = boundary_retxResultOut;
            interface retxReleaseOut = boundary_retxReleaseOut;
        endinterface
    endinterface
endmodule

endpackage
