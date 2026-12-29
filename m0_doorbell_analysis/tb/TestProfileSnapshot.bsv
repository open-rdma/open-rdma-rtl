// Focused profile-snapshot test: delay the MR response while control software
// changes configureProfile. ParsedTxRequest must retain the profile captured
// when the decoded submission entered the frontend.
import Connectable :: *;
import FIFOF :: *;
import CommonTypes :: *;
import TxMvp :: *;
import TxMvpTypes :: *;
import TxTables :: *;

interface TestProfileSnapshot;
    interface PipeIn#(DecodedGdrpSubmission) submissionPipeIn;
    interface PipeIn#(SlotCfgReq) slotCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) slotCfgRespPipeOut;
    interface PipeIn#(QpCfgReq) qpCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) qpCfgRespPipeOut;
    interface PipeIn#(MrCfgReq) mrCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) mrCfgRespPipeOut;
    interface PipeOut#(ParsedTxRequest) parsedPipeOut;
    method Action configureProfile(Bool value);
    method Action holdMr(Bool value);
    method Bit#(1) mrPending;
endinterface

(* synthesize *)
module mkTestProfileSnapshot(TestProfileSnapshot);
    SubmissionFrontendIfc frontend <- mkSubmissionFrontend;
    ProcessSubmissionIfc processor <- mkProcessSubmission;
    SlotTableIfc slots <- mkSlotTable;
    MrTableIfc mrs <- mkMrTable;
    QpStateIfc qps <- mkQpState;
    FIFOF#(MrQueryResp) delayedMrQ <- mkSizedFIFOF(2);
    Reg#(Bool) holdMrReg <- mkReg(False);

    mkConnection(frontend.slotQuery, slots.query);
    mkConnection(frontend.workRequestOut, processor.workRequestIn);
    mkConnection(processor.qpReserve, qps.reserve);

    rule issueMrQuery;
        mrs.query.request.enq(processor.mrQuery.request.first);
        processor.mrQuery.request.deq;
    endrule
    rule captureMrResponse;
        delayedMrQ.enq(mrs.query.response.first);
        mrs.query.response.deq;
    endrule
    rule releaseMrResponse(!holdMrReg && delayedMrQ.notEmpty);
        processor.mrQuery.response.enq(delayedMrQ.first);
        delayedMrQ.deq;
    endrule

    method Action configureProfile(Bool value) = frontend.configureProfile(value);
    method Action holdMr(Bool value);
        holdMrReg <= value;
    endmethod
    method Bit#(1) mrPending = pack(delayedMrQ.notEmpty);

    interface submissionPipeIn = frontend.submissionIn;
    interface slotCfgReqPipeIn = slots.cfg.request;
    interface slotCfgRespPipeOut = slots.cfg.response;
    interface qpCfgReqPipeIn = qps.cfg.request;
    interface qpCfgRespPipeOut = qps.cfg.response;
    interface mrCfgReqPipeIn = mrs.cfg.request;
    interface mrCfgRespPipeOut = mrs.cfg.response;
    interface parsedPipeOut = processor.parsedOut;
endmodule
