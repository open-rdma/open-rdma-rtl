package RetxTop;

import RetxTypes::*;
import CommonTypes::*;
import Connectable::*;
import FIFOF::*;
import RetxStateManager::*;
import RetxReportEngine::*;
import RetxRetryEngine::*;

// Current seam composition: M9 facts -> M10 Report; M11 Admission -> M9;
// M11 exposes abstract M3 descriptor/beat Pipes. No runtime or real M3/M6 wiring yet.
interface RetxTopIfc;
    method Action configure(Bit#(32) hostSession, Bit#(32) nicSession);
    method Action configureQpAt(Bit#(2) idx, RetxQpConfigHw cfg);
    method Action resetQp(Bit#(24) qpn);
    interface PipeIn#(RetxWqeRegisterHw) wqeRegisterIn;
    interface PipeOut#(RetxWqeRegisterRespHw) wqeRegisterRespOut;
    interface PipeIn#(RetxPacketReserveHw) packetReserveIn;
    interface PipeOut#(RetxPacketGrantHw) packetGrantOut;
    interface PipeIn#(RetxSentEventHw) sentEventIn;
    interface PipeIn#(RetxFeedbackEventHw) feedbackIn;
    interface PipeIn#(RetxSnapshotReqHw) snapshotReqIn;
    interface PipeOut#(RetxReportHeader) reportHeaderOut;
    interface PipeOut#(RetxHoleEntry) reportEntryOut;
    interface PipeOut#(RetxNotificationHw) notificationOut;
    interface PipeIn#(RetxOnDemandReqHw) onDemandIn;
    interface PipeOut#(RetxOnDemandReqHw) onDemandOut;
    interface PipeIn#(RetxRetryEntry) retryIn;
    interface PipeIn#(RetxFetchBeatHw) fetchBeatIn;
    interface PipeOut#(RetxFetchReqHw) fetchReqOut;
    interface PipeOut#(RetxM3DescHw) m3DescOut;
    interface PipeOut#(RetxM3BeatHw) m3BeatOut;
    interface PipeOut#(RetxRetryResultHw) resultOut;
    interface PipeOut#(Bit#(32)) retryDoneOut;
    interface PipeOut#(RetxRecordTerminateHw) releaseOut;
    interface PipeOut#(Tuple2#(Bit#(32), Bit#(13))) replayAllocateOut;
    interface PipeOut#(Bit#(32)) replayRetireOut;
    interface PipeIn#(Bit#(32)) replayRetiredIn;
    method Bool resetComplete(Bit#(24) qpn);
endinterface

(* synthesize *)
module mkRetxTop(RetxTopIfc);
    RetxStateManagerIfc state <- mkRetxStateManager;
    RetxReportEngineIfc report <- mkRetxReportEngine;
    RetxRetryEngineIfc retry <- mkRetxRetryEngine;

    // Registered inter-module boundaries break long valid/ready control paths.
    FIFOF#(RetxSnapshotHdrHw) snapshotHeaderBridge <- mkFIFOF;
    FIFOF#(RetxHoleEntry) snapshotEntryBridge <- mkFIFOF;
    mkConnection(state.snapshotHdrOut, toPipeIn(snapshotHeaderBridge));
    mkConnection(toPipeOut(snapshotHeaderBridge), report.snapshotIn);
    mkConnection(state.snapshotEntryOut, toPipeIn(snapshotEntryBridge));
    mkConnection(toPipeOut(snapshotEntryBridge), report.entryIn);

    // One source dequeue feeds both M9 and the external observation tap.  The
    // tap must not steal lease-done events from the state manager.
    FIFOF#(Bit#(32)) retryDoneMirror <- mkSizedFIFOF(4);
    rule tapRetryDone ((retry.retryDoneOut.notEmpty == 1) && (state.retryDoneIn.notFull == 1)
                       && retryDoneMirror.notFull);
        let handle = retry.retryDoneOut.first;
        retry.retryDoneOut.deq;
        state.retryDoneIn.enq(handle);
        retryDoneMirror.enq(handle);
    endrule

    mkConnection(retry.admissionReqOut, state.admissionReqIn);
    mkConnection(state.admissionGrantOut, retry.admissionGrantIn);

    method Action configure(Bit#(32) hostS, Bit#(32) nicS);
        report.configure(nicS, hostS);
        retry.configure(hostS, nicS);
    endmethod
    method Action configureQpAt(Bit#(2) idx, RetxQpConfigHw cfg) = state.configureQpAt(idx, cfg);
    method Action resetQp(Bit#(24) qpn) = state.resetQp(qpn);

    interface wqeRegisterIn = state.wqeRegisterIn;
    interface wqeRegisterRespOut = state.wqeRegisterRespOut;
    interface packetReserveIn = state.packetReserveIn;
    interface packetGrantOut = state.packetGrantOut;
    interface sentEventIn = state.sentEventIn;
    interface feedbackIn = state.feedbackIn;
    interface snapshotReqIn = state.snapshotReqIn;
    interface reportHeaderOut = report.reportHeaderOut;
    interface reportEntryOut = report.reportEntryOut;
    interface notificationOut = report.notificationOut;
    interface onDemandIn = report.onDemandIn;
    interface onDemandOut = report.onDemandOut;
    interface retryIn = retry.retryIn;
    interface fetchBeatIn = retry.fetchBeatIn;
    interface fetchReqOut = retry.fetchReqOut;
    interface m3DescOut = retry.m3DescOut;
    interface m3BeatOut = retry.m3BeatOut;
    interface resultOut = retry.resultOut;
    interface retryDoneOut = toPipeOut(retryDoneMirror);
    interface releaseOut = state.releaseOut;
    interface replayAllocateOut = state.replayAllocateOut;
    interface replayRetireOut = state.replayRetireOut;
    interface replayRetiredIn = state.replayRetiredIn;
    method Bool resetComplete(Bit#(24) qpn) = state.resetComplete(qpn);
endmodule

endpackage
