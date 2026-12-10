package RxTop;
import Vector::*;
import FIFOF::*;
import Connectable::*;
import CommonTypes::*;
import TxTypes::*;
import RxTypes::*;
import RxPacketBuffer::*;
import RxPacketParser::*;
import RxRqBitmapManager::*;
import RxDmaPlacement::*;
import RxOrderedQueueManager::*;

function Maybe#(Bit#(2)) rxPickReleaseSource(Bit#(3) ready, Bit#(2) cursor);
    Maybe#(Bit#(2)) result = tagged Invalid;
    for (Integer offset = 0; offset < 3; offset = offset + 1) begin
        Bit#(3) wide = zeroExtend(cursor) + fromInteger(offset);
        if (wide >= 3) wide = wide - 3;
        Bit#(2) source = truncate(wide);
        if (!isValid(result) && ready[source] == 1)
            result = tagged Valid source;
    end
    return result;
endfunction

// Thermometer priority state removes dynamic rotate/index/encode/decode logic.
// A zero masked set wraps to the lowest ready source; the result is one-hot.
function Bit#(11) rxErrorGrant(Bit#(11) ready, Bit#(11) priorityMask);
    Bit#(11) masked = ready & priorityMask;
    Bit#(11) candidates = masked != 0 ? masked : ready;
    Bit#(11) grant = 0;
    Bool earlier = False;
    for (Integer i = 0; i < 11; i = i + 1) begin
        grant[i] = pack(candidates[i] == 1 && !earlier);
        earlier = earlier || candidates[i] == 1;
    end
    return grant;
endfunction

interface RxTopIfc;
    method Action configureEpoch(RxEpoch value);
    method Action configureNetwork(RxNetworkConfig cfg);
    method Action configureQp(RxQpIndex index, RxQpConfig cfg);
    method Action start;
    method RxReceiveProgress receiveProgress(RxQpIndex index);
    method TxPsn dmaAckPsn(RxQpIndex index);
    method RxGlobalSeq nextGlobalSeq;
    method RxGlobalSeq retireHead;
    method Bool faulted;
    interface Vector#(4, PipeIn#(RxWireBeat)) ports;
    interface Vector#(4, PipeOut#(RxDmaWriteRequest)) dmaRequests;
    interface Vector#(4, PipeOut#(RxDmaPayloadBeat)) dmaPayloads;
    interface Vector#(4, PipeIn#(RxDmaCompletion)) dmaCompletions;
    interface PipeIn#(RxOrderedFlagIngress) orderedFlagIn;
    interface PipeOut#(RxFlagDmaRequest) flagDmaRequest;
    interface PipeIn#(RxFlagDmaResponse) flagDmaResponse;
    interface PipeOut#(RxOrderedCredit) orderedCredit;
    interface PipeOut#(RxCompletion) completion;
    interface PipeOut#(RxFeedback) feedback;
    interface PipeOut#(RxEcnEvent) ecn;
    interface PipeOut#(RxTxFeedback) txFeedback;
    interface PipeOut#(RxError) errors;
endinterface

(* synthesize, mutually_exclusive = "mergeBufferError0, mergeBufferError1, mergeBufferError2, mergeBufferError3, mergeParserError, mergeWindowError, mergeDmaError0, mergeDmaError1, mergeDmaError2, mergeDmaError3, mergeOrderedError" *)
module mkRxTop(RxTopIfc);
    let buffer <- mkRxPacketBuffer;
    let parser <- mkRxPacketParser;
    let window <- mkRxRqBitmapManager;
    let dma <- mkRxDmaPlacement;
    let ordered <- mkRxOrderedQueueManager;
    Reg#(Bool) running <- mkReg(False);
    Reg#(Bool) epochConfigured <- mkReg(False);
    Reg#(Bool) networkConfigured <- mkReg(False);
    Reg#(Bit#(4)) qpConfigured <- mkReg(0);
    Vector#(4, Reg#(TxQpn)) configuredQpn <- replicateM(mkReg(0));
    Bool uniqueQpn = True;
    for (Integer i = 0; i < 4; i = i + 1)
        for (Integer j = i + 1; j < 4; j = j + 1)
            if (qpConfigured[i] == 1 && qpConfigured[j] == 1
                    && configuredQpn[i] == configuredQpn[j])
                uniqueQpn = False;
    FIFOF#(RxError) errorQ <- mkSizedFIFOF(32);
    Reg#(Bit#(11)) errorPriorityMask <- mkReg('1);
    Reg#(Bool) errorSelected <- mkReg(False);
    Reg#(Bit#(11)) errorSelection <- mkRegU;
    Vector#(4, Reg#(Bit#(2))) releaseCursor <- replicateM(mkReg(0));
    Bool anyFault = window.faulted || dma.faulted || ordered.faulted;

    for (Integer i = 0; i < 4; i = i + 1) begin
        mkConnection(buffer.frames[i], parser.frames[i]);
        rule connectParsedPacket(!anyFault);
            window.packets[i].enq(parser.packets[i].first);
            parser.packets[i].deq;
        endrule
        mkConnection(window.admitted[i], dma.admitted[i]);
        mkConnection(dma.readRequests[i], buffer.readRequests[i]);
        mkConnection(buffer.readResponses[i], dma.readResponses[i]);

        let selectedRelease = rxPickReleaseSource(
            {dma.releases[i].notEmpty, window.releases[i].notEmpty,
                parser.releases[i].notEmpty}, releaseCursor[i]);
        rule mergeParserRelease(isValid(selectedRelease)
                && fromMaybe(0, selectedRelease) == 0);
            buffer.releases[i].enq(parser.releases[i].first);
            parser.releases[i].deq;
            releaseCursor[i] <= 1;
        endrule
        rule mergeWindowRelease(isValid(selectedRelease)
                && fromMaybe(0, selectedRelease) == 1);
            buffer.releases[i].enq(window.releases[i].first);
            window.releases[i].deq;
            releaseCursor[i] <= 2;
        endrule
        rule mergeDmaRelease(isValid(selectedRelease)
                && fromMaybe(0, selectedRelease) == 2);
            buffer.releases[i].enq(dma.releases[i].first);
            dma.releases[i].deq;
            releaseCursor[i] <= 0;
        endrule
    end
    mkConnection(dma.retireOut, ordered.retireIn);

    function Bit#(11) errorReadyMask();
        Bit#(11) ready = 0;
        ready[0] = buffer.errors[0].notEmpty;
        ready[1] = buffer.errors[1].notEmpty;
        ready[2] = buffer.errors[2].notEmpty;
        ready[3] = buffer.errors[3].notEmpty;
        ready[4] = parser.errorOut.notEmpty;
        ready[5] = window.errorOut.notEmpty;
        ready[6] = dma.errors[0].notEmpty;
        ready[7] = dma.errors[1].notEmpty;
        ready[8] = dma.errors[2].notEmpty;
        ready[9] = dma.errors[3].notEmpty;
        ready[10] = ordered.errorOut.notEmpty;
        return ready;
    endfunction
    // Only these merge rules consume each source head. Hold the one-hot
    // selection across backpressure; advance fairness only on an actual merge.
    rule selectError(!errorSelected);
        let grant = rxErrorGrant(errorReadyMask(), errorPriorityMask);
        if (grant != 0) begin
            errorSelection <= grant;
            errorSelected <= True;
        end
    endrule
    let selectedError = errorSelection;

    rule mergeBufferError0(errorSelected && selectedError[0] == 1);
        errorQ.enq(buffer.errors[0].first); buffer.errors[0].deq; errorPriorityMask <= '1 << 1;
        errorSelected <= False;
    endrule
    rule mergeBufferError1(errorSelected && selectedError[1] == 1);
        errorQ.enq(buffer.errors[1].first); buffer.errors[1].deq; errorPriorityMask <= '1 << 2;
        errorSelected <= False;
    endrule
    rule mergeBufferError2(errorSelected && selectedError[2] == 1);
        errorQ.enq(buffer.errors[2].first); buffer.errors[2].deq; errorPriorityMask <= '1 << 3;
        errorSelected <= False;
    endrule
    rule mergeBufferError3(errorSelected && selectedError[3] == 1);
        errorQ.enq(buffer.errors[3].first); buffer.errors[3].deq; errorPriorityMask <= '1 << 4;
        errorSelected <= False;
    endrule
    rule mergeParserError(errorSelected && selectedError[4] == 1);
        errorQ.enq(parser.errorOut.first); parser.errorOut.deq; errorPriorityMask <= '1 << 5;
        errorSelected <= False;
    endrule
    rule mergeWindowError(errorSelected && selectedError[5] == 1);
        errorQ.enq(window.errorOut.first); window.errorOut.deq; errorPriorityMask <= '1 << 6;
        errorSelected <= False;
    endrule
    rule mergeDmaError0(errorSelected && selectedError[6] == 1);
        errorQ.enq(dma.errors[0].first); dma.errors[0].deq; errorPriorityMask <= '1 << 7;
        errorSelected <= False;
    endrule
    rule mergeDmaError1(errorSelected && selectedError[7] == 1);
        errorQ.enq(dma.errors[1].first); dma.errors[1].deq; errorPriorityMask <= '1 << 8;
        errorSelected <= False;
    endrule
    rule mergeDmaError2(errorSelected && selectedError[8] == 1);
        errorQ.enq(dma.errors[2].first); dma.errors[2].deq; errorPriorityMask <= '1 << 9;
        errorSelected <= False;
    endrule
    rule mergeDmaError3(errorSelected && selectedError[9] == 1);
        errorQ.enq(dma.errors[3].first); dma.errors[3].deq; errorPriorityMask <= '1 << 10;
        errorSelected <= False;
    endrule
    rule mergeOrderedError(errorSelected && selectedError[10] == 1);
        errorQ.enq(ordered.errorOut.first); ordered.errorOut.deq; errorPriorityMask <= '1;
        errorSelected <= False;
    endrule

    Vector#(4, PipeIn#(RxWireBeat)) wireInputs;
    for (Integer i = 0; i < 4; i = i + 1) begin
        wireInputs[i] = interface PipeIn;
            method Action enq(RxWireBeat beat)
                    if (running && !anyFault && buffer.ports[i].notFull == 1);
                buffer.ports[i].enq(beat);
            endmethod
            method Bit#(1) notFull = pack(running && !anyFault
                && buffer.ports[i].notFull == 1);
        endinterface;
    end

    method Action configureEpoch(RxEpoch value) if (!running);
        dma.configureEpoch(value);
        ordered.configureEpoch(value);
        epochConfigured <= True;
    endmethod
    method Action configureNetwork(RxNetworkConfig cfg) if (!running);
        parser.configure(cfg);
        networkConfigured <= True;
    endmethod
    method Action configureQp(RxQpIndex index, RxQpConfig cfg) if (!running);
        window.configure(index, cfg);
        ordered.configure(index, cfg);
        Bit#(4) configured = qpConfigured;
        configured[index] = pack(cfg.valid);
        qpConfigured <= configured;
        configuredQpn[index] <= cfg.qpn;
    endmethod
    method Action start if (!running && epochConfigured
            && networkConfigured && qpConfigured != 0 && uniqueQpn);
        running <= True;
        window.start;
        ordered.start;
    endmethod
    method RxReceiveProgress receiveProgress(RxQpIndex index) = window.progress(index);
    method TxPsn dmaAckPsn(RxQpIndex index) = ordered.dmaAckPsn(index);
    method RxGlobalSeq nextGlobalSeq = window.nextGlobalSeq;
    method RxGlobalSeq retireHead = dma.retireHead;
    method Bool faulted = anyFault;
    interface ports = wireInputs;
    interface dmaRequests = dma.requests;
    interface dmaPayloads = dma.payloads;
    interface dmaCompletions = dma.completions;
    interface orderedFlagIn = interface PipeIn;
        method Action enq(RxOrderedFlagIngress value)
                if (!anyFault && ordered.orderedFlagIn.notFull == 1);
            ordered.orderedFlagIn.enq(value);
        endmethod
        method Bit#(1) notFull = pack(!anyFault
            && ordered.orderedFlagIn.notFull == 1);
    endinterface;
    interface flagDmaRequest = interface PipeOut;
        method RxFlagDmaRequest first
                if (!anyFault && ordered.flagRequestOut.notEmpty == 1);
            return ordered.flagRequestOut.first;
        endmethod
        method Action deq
                if (!anyFault && ordered.flagRequestOut.notEmpty == 1);
            ordered.flagRequestOut.deq;
        endmethod
        method Bit#(1) notEmpty = pack(!anyFault
            && ordered.flagRequestOut.notEmpty == 1);
    endinterface;
    interface flagDmaResponse = ordered.flagResponseIn;
    interface orderedCredit = ordered.creditOut;
    interface completion = ordered.completionOut;
    interface feedback = window.feedbackOut;
    interface ecn = parser.ecnOut;
    interface txFeedback = parser.feedbackOut;
    interface errors = toPipeOut(errorQ);
endmodule
endpackage
