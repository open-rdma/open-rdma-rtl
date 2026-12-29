// 这个包 RxDmaPlacement 是接收路径中的DMA 放置模块。它位于 RxRqBitmapManager 之后，负责把已经允许的包（RxAdmittedPacket）转换成 DMA 写请求和负载 beat，从 RxPacketBuffer 读取 payload，等待 DMA 完成，然后产生退休信号 RxDmaRetire，并释放缓冲区。顶层支持 4 条 lane 并行处理，但退休按 globalSeq 全局有序。
package RxDmaPlacement;
import Vector::*;
import FIFOF::*;
import BRAMFIFO::*;
import RWire::*;
import CommonTypes::*;
import TxTypes::*;
import RxTypes::*;

Integer rxDmaLaneQueueDepth = 4;
Integer rxDmaErrorQueueDepth = 8;
Integer rxDmaRetireQueueDepth = 8;
Integer rxDmaWordBytes = 32;
Integer rxDmaWordShift = 5;
// 独立比较生成前缀 mask，避免动态移位后再减一的串接。
function Bit#(32) rxDmaByteMask(Bit#(6) bytes);
    Bit#(32) mask = 0;
    for (Integer i = 0; i < 32; i = i + 1)
        mask[i] = pack(bytes > fromInteger(i));
    return mask;
endfunction

typedef struct {
    Bit#(8) wordIndex;
    Bit#(5) alignment;
    Bit#(32) mask;
    Bit#(1) sop;
    Bit#(1) eop;
} RxDmaReadToken deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(312) window;
    Bit#(3) alignment;
    Bit#(32) mask;
    Bit#(1) sop;
    Bit#(1) eop;
    Bool valid;
} RxDmaAlignedToken deriving(Bits, Eq, FShow);

typedef struct {
    RxDmaCompletion value;
    Bool readyValid;
} RxDmaCompletionEvent deriving(Bits, Eq, FShow);

// The enqueue stage registers readiness independently of consumer arbitration.
// Exact owner membership is still checked separately after dequeue.
function Bool rxDmaCompletionWasReady(RxDmaCompletionEvent arrival);
    return arrival.readyValid;
endfunction

// Full identity comparison shared by the queued completion and owner paths.
function Bool rxDmaCompletionMatches(RxAdmittedPacket packet, RxDmaCompletion completion,
        RxLaneId lane, RxEpoch epoch);
    Vector#(4, Bit#(16)) received = unpack(completion.globalSeq);
    Vector#(4, Bit#(16)) expected = unpack(packet.globalSeq);
    Bool sequenceMatches = True;
    for (Integer i = 0; i < 4; i = i + 1)
        sequenceMatches = sequenceMatches && received[i] == expected[i];
    return sequenceMatches && completion.epoch == epoch && completion.lane == lane;
endfunction

// Completion identities are checked against the bounded per-lane owner table.
// The sequential lookup below keeps this rare out-of-order path off the
// payload/admission timing path; numerical ranges cannot prove lane ownership
// because globalSeq is consecutive across all lanes.

// 定义一条 lane 的 DMA 放置模块对外接口
interface RxDmaLaneIfc;
    method Action configureEpoch(RxEpoch value);
    interface PipeIn#(RxAdmittedPacket) admittedIn;
    interface PipeOut#(RxDmaWriteRequest) requestOut;
    interface PipeOut#(RxDmaPayloadBeat) payloadOut;
    interface PipeIn#(RxDmaCompletion) completionIn;
    interface PipeOut#(RxPayloadReadRequest) readRequestOut;
    interface PipeIn#(RxPayloadReadResponse) readResponseIn;
    interface PipeOut#(RxBufferRelease) releaseOut;
    interface PipeOut#(RxDmaRetire) completedOut;
    interface PipeOut#(RxError) errorOut;
    method Bool faulted;
endinterface

// Separate lane scheduling domains keep broadcast configuration readiness
// from becoming a cross-lane combinational control network.
(* synthesize *)
module mkRxDmaLane#(RxLaneId lane)(RxDmaLaneIfc);
    // Four aggregate admission slots, with a register boundary separating
    // global admission gating from the lane-local head/identity checks.
    FIFOF#(RxAdmittedPacket) admittedArrivalQ <- mkFIFOF;
    FIFOF#(RxAdmittedPacket) admittedQ <- mkFIFOF;
    FIFOF#(RxDmaWriteRequest) requestQ <- mkFIFOF;
    FIFOF#(RxDmaPayloadBeat) payloadQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    FIFOF#(RxDmaCompletionEvent) completionQ <- mkFIFOF1;
    FIFOF#(RxPayloadReadRequest) readRequestQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    // Isolate the upstream buffer handshake from unexpected-read arbitration.
    // Both stages are bounded and can forward one response each cycle.
    FIFOF#(RxPayloadReadResponse) readArrivalQ <- mkFIFOF;
    // Two native two-slot stages preserve four response slots without a
    // consumer-dequeue path through a wide RAM FIFO write-enable cone.
    FIFOF#(RxPayloadReadResponse) readResponseStageQ <- mkFIFOF;
    FIFOF#(RxPayloadReadResponse) readResponseQ <- mkFIFOF;
    FIFOF#(RxBufferRelease) releaseQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    // Four aggregate completion slots, with registered heads for the global
    // ordered-retire consumer rather than a wide RAM dequeue feedback cone.
    FIFOF#(RxDmaRetire) completedArrivalQ <- mkFIFOF;
    FIFOF#(RxDmaRetire) completedQ <- mkFIFOF;
    FIFOF#(RxError) errorQ <- mkSizedFIFOF(rxDmaErrorQueueDepth);
    // One record suffices: every producer commits fail-stop on the same edge,
    // so no second producer can overwrite it before reset. Output capacity must
    // not feed back into detection; release capacity retains its original guard.
    Reg#(RxError) errorRecord <- mkRegU;
    Reg#(Bool) errorPending <- mkReg(False);

    // At most sixteen packets own this lane: beginPacket reserves an empty
    // completion slot, and the sole streaming owner hands it off after its
    // final payload is queued. Completion readiness still requires the EOP
    // output handshake captured by drainedSeq. No read/alignment token crosses owners.
    // A separate native register cache isolates the BRAM read port from
    // identity/error arbitration. Count covers both the cache and BRAM FIFO,
    // so prefetching never increases the sixteen-owner admission limit.
    FIFOF#(RxAdmittedPacket) waitingMemory <- mkSizedBRAMFIFOF(16);
    FIFOF#(RxAdmittedPacket) waitingHeads <- mkFIFOF;
    Reg#(Bit#(5)) waitingCount <- mkReg(0);
    // Exact summaries are committed with the count, never sampled a cycle late.
    Reg#(Bool) waitingHasOwners <- mkReg(False);
    Reg#(Bool) waitingHasSpace <- mkReg(True);

    // Every fault producer already sets laneFault on its commit edge. Using
    // that same registered state internally removes an equivalent wide OR.
    Reg#(Bool) laneFault <- mkReg(False);
    Bool failed = laneFault;
    Reg#(Bool) epochConfigured <- mkReg(False);
    Reg#(RxEpoch) currentEpoch <- mkReg(0);
    Reg#(Bool) active <- mkReg(False);
    Reg#(Bool) descriptorAccepted <- mkReg(False);
    Reg#(Bool) payloadDone <- mkReg(False);
    Reg#(Bool) completionPending <- mkReg(False);
    Reg#(Bit#(4)) completionSeqMatches <- mkRegU;
    Reg#(Bool) completionMetaMatches <- mkRegU;
    Reg#(Bool) completionSuccess <- mkRegU;
    // Each owner has one completion bit; arbitrary younger-first arrivals
    // cannot occupy the sole input slot while waiting for the oldest owner.
    Reg#(Vector#(16, Bool)) ownerCompleted <- mkReg(replicate(False));
    Reg#(Vector#(16, Bool)) ownerSuccess <- mkReg(replicate(False));
    Reg#(Bool) activeCompleted <- mkReg(False);
    Reg#(Bool) activeSuccess <- mkReg(False);
    Reg#(RxGlobalSeq) drainedSeq <- mkReg(0);
    Reg#(RxEpoch) drainedEpoch <- mkReg(0);
    Reg#(Bool) drainedValid <- mkReg(False);
    // Same-edge EOP acceptance is legal; earlier queued completions cannot
    // acquire readiness later. This bypass does not change input ready.
    RWire#(Tuple2#(RxGlobalSeq, RxEpoch)) drainedThisCycle <- mkRWire;
    Reg#(Vector#(16, RxGlobalSeq)) waitingSeqs <- mkReg(replicate(0));
    Reg#(Vector#(16, Bool)) waitingSeqValids <- mkReg(replicate(False));
    Reg#(Bit#(4)) waitingSeqHead <- mkReg(0);
    Reg#(Bit#(4)) waitingSeqTail <- mkReg(0);
    Bool waitingNotEmpty = waitingHasOwners;
    RxAdmittedPacket waitingPacket = waitingHeads.first;
    // A younger completion is scanned one owner per cycle. Handoff/admission
    // pauses during the scan so the active owner and table cannot be reused.
    Reg#(Bool) ownerScanValid <- mkReg(False);
    Reg#(RxDmaCompletion) ownerScanCompletion <- mkRegU;
    Reg#(Bit#(5)) ownerScanIndex <- mkReg(0);
    Reg#(Bool) ownerScanFound <- mkReg(False);
    Reg#(Bool) ownerScanAvailable <- mkReg(False);
    Reg#(Bool) ownerScanActiveMatch <- mkReg(False);
    Reg#(Bit#(4)) ownerScanMatch <- mkReg(0);
    Reg#(RxAdmittedPacket) current <- mkReg(unpack(0));
    Reg#(Bit#(13)) payloadOffset <- mkReg(0);
    Reg#(Bool) readsIssued <- mkReg(False);
    // Sixteen metadata credits bound outstanding memory requests. Ordinary
    // FIFOs isolate ready paths; every pipeline token stalls atomically.
    FIFOF#(RxDmaReadToken) readTokens <- mkSizedFIFOF(16);
    FIFOF#(RxDmaAlignedToken) checkedReads <- mkFIFOF;
    // Register the final byte alignment before the payload RAM/FIFO write.
    FIFOF#(RxDmaPayloadBeat) alignedPayloadQ <- mkFIFOF;
    Bool scanWaitingReady = ownerScanFound && ownerScanAvailable;
    Bool scanActiveReady = !ownerScanFound && active && !activeCompleted
        && ownerScanActiveMatch;


    rule stageAdmitted(!failed && epochConfigured);
        admittedQ.enq(admittedArrivalQ.first);
        admittedArrivalQ.deq;
    endrule

    rule stageCompleted(!failed);
        completedQ.enq(completedArrivalQ.first);
        completedArrivalQ.deq;
    endrule

    rule drainFaultNotification(failed && errorPending);
        errorQ.enq(errorRecord);
        errorPending <= False;
    endrule

    rule prefetchWaitingOwner(!failed);
        waitingHeads.enq(waitingMemory.first);
        waitingMemory.deq;
    endrule

    // Keep the good-packet path independent of error/release FIFO readiness.
    // A conditional enq inside this rule would add its implicit guard even
    // for valid packets, preventing overlap while releaseOut is backpressured.
    rule beginPacket(!failed && epochConfigured && !active && !ownerScanValid && waitingHasSpace
            && admittedQ.first.lane == lane);
        let packet = admittedQ.first;
        current <= packet;
        requestQ.enq(RxDmaWriteRequest{globalSeq:packet.globalSeq,
            epoch:currentEpoch, lane:lane, qpn:packet.qpn, psn:packet.psn,
            addr:packet.dmaAddr, bytes:packet.payloadBytes});
        admittedQ.deq;
        payloadOffset <= 0;
        descriptorAccepted <= False;
        readsIssued <= False;
        payloadDone <= False;
        active <= True;
        activeCompleted <= False;
    endrule

    rule rejectBadLane(!failed && !ownerScanValid && epochConfigured && !active && waitingHasSpace
            && admittedQ.first.lane != lane);
        let packet = admittedQ.first;
        admittedQ.deq;
        errorRecord <= RxError{qpn:packet.qpn, psn:packet.psn, code:RX_DMA_BAD_PAYLOAD};
        errorPending <= True;
        releaseQ.enq(RxBufferRelease{tag:packet.payloadTag});
        laneFault <= True;
    endrule

    // With one free owner credit after handoff, launch the following
    // descriptor at the same boundary rather than inserting an idle cycle.
    rule handoffAndBegin(!failed && active && !ownerScanValid && payloadDone
            && !waitingNotEmpty && admittedQ.first.lane == lane);
        let packet = admittedQ.first;
        waitingMemory.enq(current);
        waitingCount <= waitingCount + 1;
        waitingHasOwners <= True;
        waitingHasSpace <= waitingCount < 15;
        waitingSeqs[waitingSeqTail] <= current.globalSeq;
        waitingSeqValids[waitingSeqTail] <= True;
        ownerCompleted[waitingSeqTail] <= activeCompleted;
        ownerSuccess[waitingSeqTail] <= activeSuccess;
        activeCompleted <= False;
        waitingSeqTail <= waitingSeqTail + 1;
        current <= packet;
        admittedQ.deq;
        requestQ.enq(RxDmaWriteRequest{globalSeq:packet.globalSeq,
            epoch:currentEpoch, lane:lane, qpn:packet.qpn, psn:packet.psn,
            addr:packet.dmaAddr, bytes:packet.payloadBytes});
        payloadOffset <= 0;
        descriptorAccepted <= False;
        readsIssued <= False;
        payloadDone <= False;
    endrule

    rule handoffPacket(!failed && active && !ownerScanValid && payloadDone);
        waitingMemory.enq(current);
        waitingCount <= waitingCount + 1;
        waitingHasOwners <= True;
        waitingHasSpace <= waitingCount < 15;
        waitingSeqs[waitingSeqTail] <= current.globalSeq;
        waitingSeqValids[waitingSeqTail] <= True;
        ownerCompleted[waitingSeqTail] <= activeCompleted;
        ownerSuccess[waitingSeqTail] <= activeSuccess;
        activeCompleted <= False;
        waitingSeqTail <= waitingSeqTail + 1;
        active <= False;
        payloadDone <= False;
    endrule

    // Issue independently of prior responses. Metadata queue space supplies
    // request credits and prevents unbounded read-ahead under output stalls.
    rule requestPayload(!failed && active && descriptorAccepted && !readsIssued);
        Bit#(13) bytePosition = zeroExtend(current.payloadStart) + payloadOffset;
        Bit#(8) word = truncate(bytePosition >> rxDmaWordShift);
        Bit#(13) remaining = current.payloadBytes - payloadOffset;
        Bool lastBeat = remaining <= fromInteger(rxDmaWordBytes);
        Bit#(6) take = lastBeat ? truncate(remaining) : fromInteger(rxDmaWordBytes);
        readRequestQ.enq(RxPayloadReadRequest{tag:current.payloadTag, wordIndex:word});
        readTokens.enq(RxDmaReadToken{wordIndex:word, alignment:truncate(bytePosition),
            mask:rxDmaByteMask(take), sop:pack(payloadOffset == 0), eop:pack(lastBeat)});
        payloadOffset <= lastBeat ? current.payloadBytes : payloadOffset + fromInteger(rxDmaWordBytes);
        if (lastBeat) readsIssued <= True;
    endrule

    rule stagePayloadRead(!failed);
        readResponseStageQ.enq(readArrivalQ.first);
        readArrivalQ.deq;
    endrule

    rule stagePayloadReadHead(!failed);
        readResponseQ.enq(readResponseStageQ.first);
        readResponseStageQ.deq;
    endrule

    rule capturePayloadRead(!failed && active);
        let response = readResponseQ.first;
        let token = readTokens.first;
        Bit#(512) window = {response.high, response.low};
        Bit#(8) shift = {token.alignment[4:3], 6'b0};
        checkedReads.enq(RxDmaAlignedToken{window:truncate(window >> shift),
            alignment:token.alignment[2:0], mask:token.mask, sop:token.sop, eop:token.eop,
            valid:response.valid && response.tag == current.payloadTag
                && response.wordIndex == token.wordIndex});
        readResponseQ.deq;
        readTokens.deq;
    endrule

    rule rejectBadPayloadRead(!failed && active && !checkedReads.first.valid);
        checkedReads.deq;
        errorRecord <= RxError{qpn:current.qpn, psn:current.psn, code:RX_DMA_BAD_PAYLOAD};
        errorPending <= True;
        releaseQ.enq(RxBufferRelease{tag:current.payloadTag});
        active <= False;
        laneFault <= True;
    endrule

    (* descending_urgency = "rejectUnexpectedCompletion, rejectUnexpectedRead, rejectUnexpectedWaitingRead, rejectUnexpectedIdleRead, rejectBadPayloadRead, rejectBadCompletion, handoffAndBegin, handoffPacket, finishPacket, captureQueuedCompletion, captureRecordedCompletion, rejectBadQueuedCompletion, startOwnerScan, scanOwner, finishOwnerScan, rejectOwnerScan, beginPacket, alignPayload, emitAlignedPayload" *)
    // Once EOP is queued, only handoff may update payloadDone. Making the
    // phases disjoint keeps handoff/error arbitration off the payload dequeue.
    rule alignPayload(!failed && active && !payloadDone && checkedReads.first.valid);
        let token = checkedReads.first;
        Bit#(6) shift = {token.alignment, 3'b0};
        alignedPayloadQ.enq(RxDmaPayloadBeat{globalSeq:current.globalSeq, epoch:currentEpoch,
            data:truncate(token.window >> shift), be:token.mask, sop:token.sop, eop:token.eop});
        checkedReads.deq;
    endrule

    rule emitAlignedPayload(!failed && active && !payloadDone);
        let beat = alignedPayloadQ.first;
        payloadQ.enq(beat);
        alignedPayloadQ.deq;
        if (beat.eop == 1) payloadDone <= True;
    endrule

    // Completed owners retire in order. Input events take priority so that a
    // duplicate queued at the head-transition boundary cannot escape detection.
    rule captureRecordedCompletion(!failed && !completionPending && !ownerScanValid
            && waitingNotEmpty && ownerCompleted[waitingSeqHead] && !completionQ.notEmpty);
        completionSeqMatches <= '1;
        completionMetaMatches <= True;
        completionSuccess <= ownerSuccess[waitingSeqHead];
        completionPending <= True;
    endrule

    rule captureQueuedCompletion(!failed && !completionPending && !ownerScanValid
            && completionQ.notEmpty && waitingNotEmpty && !ownerCompleted[waitingSeqHead]
            && rxDmaCompletionWasReady(completionQ.first)
            && rxDmaCompletionMatches(waitingPacket, completionQ.first.value, lane, currentEpoch));
        let completion = completionQ.first.value;
        completionQ.deq;
        ownerCompleted[waitingSeqHead] <= True;
        ownerSuccess[waitingSeqHead] <= completion.success;
        completionSeqMatches <= '1;
        completionMetaMatches <= True;
        completionSuccess <= completion.success;
        completionPending <= True;
    endrule

    rule rejectBadQueuedCompletion(!failed && !completionPending && !ownerScanValid
            && completionQ.notEmpty && waitingNotEmpty
            && (!rxDmaCompletionWasReady(completionQ.first)
                || completionQ.first.value.epoch != currentEpoch
                || completionQ.first.value.lane != lane
                || (ownerCompleted[waitingSeqHead]
                    && rxDmaCompletionMatches(waitingPacket, completionQ.first.value, lane, currentEpoch))));
        let packet = waitingPacket;
        completionQ.deq;
        errorRecord <= RxError{qpn:packet.qpn, psn:packet.psn, code:RX_DMA_BAD_COMPLETION};
        errorPending <= True;
        releaseQ.enq(RxBufferRelease{tag:packet.payloadTag});
        waitingHeads.deq;
        waitingCount <= waitingCount - 1;
        waitingHasOwners <= waitingCount > 1;
        waitingHasSpace <= True;
        waitingSeqValids[waitingSeqHead] <= False;
        waitingSeqHead <= waitingSeqHead + 1;
        laneFault <= True;
    endrule

    // Only non-oldest identities need the sequential exact owner lookup.
    rule startOwnerScan(!failed && !completionPending && !ownerScanValid
            && completionQ.notEmpty && waitingNotEmpty
            && rxDmaCompletionWasReady(completionQ.first)
            && completionQ.first.value.epoch == currentEpoch
            && completionQ.first.value.lane == lane
            && !rxDmaCompletionMatches(waitingPacket, completionQ.first.value, lane, currentEpoch));
        ownerScanCompletion <= completionQ.first.value;
        ownerScanIndex <= 0;
        ownerScanFound <= False;
        ownerScanAvailable <= False;
        // Current/table ownership is frozen for this scan. Capture this wide
        // comparison before the final verdict/fault-arbitration stage.
        ownerScanActiveMatch <= active && current.globalSeq == completionQ.first.value.globalSeq;
        ownerScanValid <= True;
        completionQ.deq;
    endrule

    rule scanOwner(!failed && ownerScanValid && ownerScanIndex < 16);
        if (waitingSeqValids[ownerScanIndex[3:0]]
                && waitingSeqs[ownerScanIndex[3:0]] == ownerScanCompletion.globalSeq) begin
            ownerScanFound <= True;
            ownerScanAvailable <= !ownerCompleted[ownerScanIndex[3:0]];
            ownerScanMatch <= ownerScanIndex[3:0];
        end
        ownerScanIndex <= ownerScanIndex + 1;
    endrule

    // Successful validation never depends on fault/release output capacity.
    rule finishOwnerScan(!failed && ownerScanValid && ownerScanIndex == 16
            && (scanWaitingReady || scanActiveReady));
        ownerScanValid <= False;
        if (ownerScanFound) begin
            ownerCompleted[ownerScanMatch] <= True;
            ownerSuccess[ownerScanMatch] <= ownerScanCompletion.success;
        end
        else begin
            activeCompleted <= True;
            activeSuccess <= ownerScanCompletion.success;
        end
    endrule

    rule rejectOwnerScan(!failed && ownerScanValid && ownerScanIndex == 16
            && !(scanWaitingReady || scanActiveReady));
        ownerScanValid <= False;
        let packet = waitingPacket;
        errorRecord <= RxError{qpn:packet.qpn, psn:packet.psn, code:RX_DMA_BAD_COMPLETION};
        errorPending <= True;
        releaseQ.enq(RxBufferRelease{tag:packet.payloadTag});
        waitingHeads.deq;
        waitingCount <= waitingCount - 1;
        waitingHasOwners <= waitingCount > 1;
        waitingHasSpace <= True;
        waitingSeqValids[waitingSeqHead] <= False;
        waitingSeqHead <= waitingSeqHead + 1;
        laneFault <= True;
    endrule

    rule finishPacket(!failed && completionPending
            && completionSeqMatches == '1 && completionMetaMatches && completionSuccess);
        let packet = waitingPacket;
        completedArrivalQ.enq(RxDmaRetire{globalSeq:packet.globalSeq,
            qp:packet.qp, qpn:packet.qpn, psn:packet.psn, success:True,
            ackValid:packet.ackValid,
            ackPsnAfterMerge:packet.ackPsnAfterMerge,
            messageComplete:packet.messageComplete,
            messageLastPsn:packet.messageLastPsn,
            messageBytes:packet.messageBytes});
        releaseQ.enq(RxBufferRelease{tag:packet.payloadTag});
        waitingHeads.deq;
        waitingCount <= waitingCount - 1;
        waitingHasOwners <= waitingCount > 1;
        waitingHasSpace <= True;
        waitingSeqValids[waitingSeqHead] <= False;
        ownerCompleted[waitingSeqHead] <= False;
        waitingSeqHead <= waitingSeqHead + 1;
        completionPending <= False;
    endrule

    // The fault path must not inherit completedQ.notFull: a global sequence
    // gap can keep that FIFO full indefinitely, including on identity faults.
    rule rejectBadCompletion(!failed && completionPending
            && !(completionSeqMatches == '1 && completionMetaMatches && completionSuccess));
        let packet = waitingPacket;
        Bool identityOk = completionSeqMatches == '1 && completionMetaMatches;
        errorRecord <= RxError{qpn:packet.qpn, psn:packet.psn,
            code:identityOk ? RX_DMA_FAILED : RX_DMA_BAD_COMPLETION};
        errorPending <= True;
        // Only the drained completion owner is released. A younger streaming
        // owner stays pinned until reset; its RAM requests must never observe
        // a recycled slot. Queued admitted/completed owners are also frozen.
        releaseQ.enq(RxBufferRelease{tag:packet.payloadTag});
        waitingHeads.deq;
        waitingCount <= waitingCount - 1;
        waitingHasOwners <= waitingCount > 1;
        waitingHasSpace <= True;
        waitingSeqValids[waitingSeqHead] <= False;
        waitingSeqHead <= waitingSeqHead + 1;
        completionPending <= False;
        laneFault <= True;
    endrule

    // 处理意外的完成消息，即在没有活动包或负载未完成时收到的完成消息。
    rule rejectUnexpectedCompletion(!failed && completionQ.notEmpty
            && !waitingNotEmpty && (!active || !payloadDone));
        let completion = completionQ.first;
        completionQ.deq;
        errorRecord <= RxError{qpn:active ? current.qpn : 0,
            psn:active ? current.psn : 0, code:RX_DMA_BAD_COMPLETION};
        errorPending <= True;
        if (active)
            releaseQ.enq(RxBufferRelease{tag:current.payloadTag});
        active <= False;
        laneFault <= True;
    endrule

    // 处理意外的读响应，即在没有活动包或不在等待读响应时收到的读响应。
    rule rejectUnexpectedRead(!failed && active && readResponseQ.notEmpty
            && !readTokens.notEmpty);
        readResponseQ.deq;
        errorRecord <= RxError{qpn:current.qpn, psn:current.psn, code:RX_DMA_BAD_PAYLOAD};
        errorPending <= True;
        releaseQ.enq(RxBufferRelease{tag:current.payloadTag});
        active <= False;
        laneFault <= True;
    endrule

    // Separate rules avoid an empty completion FIFO implicitly disabling the
    // streaming/idle fault paths through its guarded first/deq methods.
    rule rejectUnexpectedWaitingRead(!failed && !active && readResponseQ.notEmpty
            && !readTokens.notEmpty && waitingNotEmpty);
        let packet = waitingPacket;
        readResponseQ.deq;
        waitingHeads.deq;
        waitingCount <= waitingCount - 1;
        waitingHasOwners <= waitingCount > 1;
        waitingHasSpace <= True;
        errorRecord <= RxError{qpn:packet.qpn, psn:packet.psn, code:RX_DMA_BAD_PAYLOAD};
        errorPending <= True;
        releaseQ.enq(RxBufferRelease{tag:packet.payloadTag});
        laneFault <= True;
    endrule

    rule rejectUnexpectedIdleRead(!failed && !active && readResponseQ.notEmpty
            && !readTokens.notEmpty && !waitingNotEmpty);
        readResponseQ.deq;
        errorRecord <= RxError{qpn:0, psn:0, code:RX_DMA_BAD_PAYLOAD};
        errorPending <= True;
        active <= False;
        laneFault <= True;
    endrule

    // 配置 epoch，仅在非活跃时允许。
    method Action configureEpoch(RxEpoch value) if (!active && !waitingNotEmpty);
        currentEpoch <= value;
        if (!epochConfigured)
            epochConfigured <= True;
    endmethod
    // 自定义 admittedIn，只有不失败、epoch 已配置、队列不满时才允许入队。
    interface admittedIn = interface PipeIn;
        method Action enq(RxAdmittedPacket packet)
                if (!failed && epochConfigured && admittedArrivalQ.notFull);
            admittedArrivalQ.enq(packet);
        endmethod
        method Bit#(1) notFull = pack(!failed && epochConfigured
            && admittedArrivalQ.notFull);
    endinterface;
    // 自定义 requestOut，出队时置 descriptorAccepted。
    interface requestOut = interface PipeOut;
        method RxDmaWriteRequest first if (requestQ.notEmpty);
            return requestQ.first;
        endmethod
        method Action deq if (requestQ.notEmpty);
            requestQ.deq;
            descriptorAccepted <= True;
        endmethod
        method Bit#(1) notEmpty = pack(requestQ.notEmpty);
    endinterface;
    // EOP dequeue records the completion-ready frontier independently of handoff.
    interface payloadOut = interface PipeOut;
        method RxDmaPayloadBeat first if (payloadQ.notEmpty);
            return payloadQ.first;
        endmethod
        method Action deq if (payloadQ.notEmpty);
            if (payloadQ.first.eop == 1) begin
                drainedSeq <= payloadQ.first.globalSeq;
                drainedEpoch <= payloadQ.first.epoch;
                drainedValid <= True;
                drainedThisCycle.wset(tuple2(payloadQ.first.globalSeq, payloadQ.first.epoch));
            end
            payloadQ.deq;
        endmethod
        method Bit#(1) notEmpty = pack(payloadQ.notEmpty);
    endinterface;
    // Snapshot the drained frontier at acceptance: a result arriving before
    // its EOP handshake must not become legal merely by waiting in this queue.
    // Input ready remains independent of the owner scan and retirement state.
    interface completionIn = interface PipeIn;
        method Action enq(RxDmaCompletion completion)
                if (!completionQ.notEmpty);
            // Live owners span less than half the sequence space. Modular
            // age preserves readiness ordering across a 64-bit sequence wrap.
            RxGlobalSeq age = drainedSeq - completion.globalSeq;
            Bool sameEdgeReady = False;
            if (drainedThisCycle.wget matches tagged Valid .frontier)
                sameEdgeReady = tpl_1(frontier) == completion.globalSeq
                    && tpl_2(frontier) == currentEpoch;
            completionQ.enq(RxDmaCompletionEvent{value:completion,
                readyValid:sameEdgeReady || (drainedValid
                    && drainedEpoch == currentEpoch && age[63] == 0)});
        endmethod
        method Bit#(1) notFull = pack(!completionQ.notEmpty);
    endinterface;
    interface readRequestOut = interface PipeOut;
        method RxPayloadReadRequest first if (!failed && readRequestQ.notEmpty);
            return readRequestQ.first;
        endmethod
        method Action deq if (!failed && readRequestQ.notEmpty);
            readRequestQ.deq;
        endmethod
        method Bit#(1) notEmpty = pack(!failed && readRequestQ.notEmpty);
    endinterface;
    interface readResponseIn = toPipeIn(readArrivalQ);
    interface releaseOut = toPipeOut(releaseQ);
    interface completedOut = toPipeOut(completedQ);
    interface errorOut = toPipeOut(errorQ);
    method Bool faulted = laneFault;
endmodule

// 4 通道顶层接口
interface RxDmaPlacementIfc;
    method Action configureEpoch(RxEpoch value);
    method RxGlobalSeq retireHead;
    method Bool faulted;
    interface Vector#(RxLaneCount, PipeIn#(RxAdmittedPacket)) admitted;
    interface Vector#(RxLaneCount, PipeOut#(RxDmaWriteRequest)) requests;
    interface Vector#(RxLaneCount, PipeOut#(RxDmaPayloadBeat)) payloads;
    interface Vector#(RxLaneCount, PipeIn#(RxDmaCompletion)) completions;
    interface Vector#(RxLaneCount, PipeOut#(RxPayloadReadRequest)) readRequests;
    interface Vector#(RxLaneCount, PipeIn#(RxPayloadReadResponse)) readResponses;
    interface Vector#(RxLaneCount, PipeOut#(RxBufferRelease)) releases;
    interface Vector#(RxLaneCount, PipeOut#(RxError)) errors;
    interface PipeOut#(RxDmaRetire) retireOut;
endinterface

// 顶层模块
module mkRxDmaPlacement(RxDmaPlacementIfc);
    // 为 4 条 lane 各实例化一个 DMA 放置模块；建立退休队列和头指针。
    Vector#(RxLaneCount, RxDmaLaneIfc) lanes;
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
        lanes[i] <- mkRxDmaLane(fromInteger(i));
    FIFOF#(RxDmaRetire) retireQ <- mkSizedFIFOF(rxDmaRetireQueueDepth);
    Reg#(RxGlobalSeq) head <- mkReg(0);
    Reg#(Bool) retireSelected <- mkReg(False);
    Reg#(RxLaneId) retireLane <- mkRegU;
    FIFOF#(RxDmaRetire) retireCaptureQ <- mkFIFOF;
    Reg#(RxGlobalSeq) selectHead <- mkReg(0);

    // 故障聚合：任意 lane 故障则 anyFault 为真。
    Bool anyFault = False;
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
        anyFault = anyFault || lanes[i].faulted;

    // Compare/select, capture/dequeue and FIFO commit are separate stages.
    // The lane FIFO head cannot change between selection and capture: these
    // rules are its only consumer. Faults freeze either in-flight stage.
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        rule selectCompletedLane(!anyFault && !retireSelected
                && lanes[i].completedOut.notEmpty == 1
                && lanes[i].completedOut.first.globalSeq == selectHead);
            retireLane <= fromInteger(i);
            retireSelected <= True;
        endrule
        rule captureCompletedLane(!anyFault && retireSelected
                && retireLane == fromInteger(i));
            retireCaptureQ.enq(lanes[i].completedOut.first);
            selectHead <= selectHead + 1;
            lanes[i].completedOut.deq;
            retireSelected <= False;
        endrule
    end
    rule commitRetire(!anyFault);
        retireQ.enq(retireCaptureQ.first);
        retireCaptureQ.deq;
        head <= head + 1;
    endrule

    // 把顶层 4 路接口连接到各 lane，并为 admitted 添加 anyFault 条件。
    Vector#(RxLaneCount, PipeIn#(RxAdmittedPacket)) admittedInputs;
    Vector#(RxLaneCount, PipeOut#(RxDmaWriteRequest)) requestOutputs;
    Vector#(RxLaneCount, PipeOut#(RxDmaPayloadBeat)) payloadOutputs;
    Vector#(RxLaneCount, PipeIn#(RxDmaCompletion)) completionInputs;
    Vector#(RxLaneCount, PipeOut#(RxPayloadReadRequest)) readRequestOutputs;
    Vector#(RxLaneCount, PipeIn#(RxPayloadReadResponse)) readResponseInputs;
    Vector#(RxLaneCount, PipeOut#(RxBufferRelease)) releaseOutputs;
    Vector#(RxLaneCount, PipeOut#(RxError)) errorOutputs;
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        admittedInputs[i] = interface PipeIn;
            method Action enq(RxAdmittedPacket packet)
                    if (!anyFault && lanes[i].admittedIn.notFull == 1);
                lanes[i].admittedIn.enq(packet);
            endmethod
            method Bit#(1) notFull = pack(!anyFault
                && lanes[i].admittedIn.notFull == 1);
        endinterface;
        requestOutputs[i] = lanes[i].requestOut;
        payloadOutputs[i] = lanes[i].payloadOut;
        completionInputs[i] = lanes[i].completionIn;
        readRequestOutputs[i] = lanes[i].readRequestOut;
        readResponseInputs[i] = lanes[i].readResponseIn;
        releaseOutputs[i] = lanes[i].releaseOut;
        errorOutputs[i] = lanes[i].errorOut;
    end

    // 广播 epoch 配置，暴露头指针和故障标志，绑定各接口。
    method Action configureEpoch(RxEpoch value);
        for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
            lanes[i].configureEpoch(value);
    endmethod
    method RxGlobalSeq retireHead = head;
    method Bool faulted = anyFault;
    interface admitted = admittedInputs;
    interface requests = requestOutputs;
    interface payloads = payloadOutputs;
    interface completions = completionInputs;
    interface readRequests = readRequestOutputs;
    interface readResponses = readResponseInputs;
    interface releases = releaseOutputs;
    interface errors = errorOutputs;
    interface retireOut = toPipeOut(retireQ);
endmodule
endpackage
