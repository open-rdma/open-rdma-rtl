package RxRqBitmapManager;
import Vector::*;
import FIFOF::*;
import RegFile::*;
import BRAMCore::*;
import CommonTypes::*;
import TxTypes::*;
import RxTypes::*;
import RxRqTiming::*;

Integer rxRqInputQueueDepth = 4;
Integer rxRqIngressQueueDepth = 8;
Integer rxRqRouteQueueDepth = 32;
Integer rxRqLaneQueueDepth = 4;
Integer rxRqReleaseQueueDepth = 8;
Integer rxRqFeedbackQueueDepth = 32;
Integer rxRqErrorQueueDepth = 16;
Integer rxPendingMaxAge = valueOf(RxWindowSize) - 1;

typedef struct {
    TxPsn ackPsn;
    Bit#(RxWindowSize) receiveBitmap;
    Bit#(7) oooCount;
    Bool contextValid;
    TxPsn startPsn;
    TxPsn lastPsn;
    Bit#(64) remoteAddr;
    Bit#(32) rkey;
    TxLength messageBytes;
} RxRqState deriving(Bits, Eq, FShow);

typedef enum {
    RQ_IDLE, RQ_LOAD, RQ_CLASSIFY, RQ_COUNT, RQ_DIVIDE, RQ_INDEX,
    RQ_BELONGS, RQ_OFFSET, RQ_RANGES, RQ_RANGE_FINISH,
    RQ_PHYSICAL_START, RQ_PHYSICAL_FINISH, RQ_PHYSICAL_END,
    RQ_VALIDATE, RQ_COUNTS, RQ_NORMALIZE, RQ_PREPARE, RQ_COMMIT,
    RQ_SCAN_CHECK, RQ_SCAN_COMMIT
} RxRqPhase deriving(Bits, Eq, FShow);

typedef enum {
    RQ_ADMIT = 1, RQ_PENDING = 2, RQ_REPLACE = 4,
    RQ_DUPLICATE = 8, RQ_OUTSIDE = 16, RQ_FATAL = 32
} RxRqDisposition deriving(Bits, Eq, FShow);

// Commit guards test one registered bit rather than decoding a shared enum.
function Bool rxRqDispositionIs(RxRqDisposition actual, RxRqDisposition expected);
    return (pack(actual) & pack(expected)) != 0;
endfunction

// Radix-4 restoring division: compare precomputed multiples in parallel.
// Invariant on entry: remainder < divisor; two quotient bits are committed.
function Tuple2#(Bit#(26), Bit#(14)) rxRqDivideRadix4(
        Bit#(26) quotient, Bit#(14) remainder,
        Bit#(15) divisor, Bit#(15) twice, Bit#(15) thrice);
    Bit#(16) wideTrial = {remainder, quotient[25:24]};
    Bit#(15) trial = truncate(wideTrial);
    Bool ge1 = trial >= divisor;
    Bool ge2 = trial >= twice;
    Bool ge3 = trial >= thrice;
    Bit#(2) digit = ge3 ? 3 : ge2 ? 2 : ge1 ? 1 : 0;
    Bit#(15) subtractor = ge3 ? thrice : ge2 ? twice : ge1 ? divisor : 0;
    Bit#(14) nextRemainder = truncate(trial - subtractor);
    return tuple2({quotient[23:0], digit}, nextRemainder);
endfunction

typedef enum { RQ_SCAN_SKIP, RQ_SCAN_AGE, RQ_SCAN_REQUEUE, RQ_SCAN_TIMEOUT }
    RxRqScanDisposition deriving(Bits, Eq, FShow);

function RxFeedback rxFeedbackSnapshot(RxQpConfig cfg, RxRqState state,
        TxPsn triggerPsn, Bool nak);
    return RxFeedback{qpn:cfg.qpn,
        kind:nak ? RX_NACK : (state.receiveBitmap != 0 ? RX_SACK : RX_ACK),
        ackPsn:state.ackPsn, sackBase:state.ackPsn + 1,
        sackBitmap:zeroExtend(state.receiveBitmap), oooCount:state.oooCount,
        triggerPsn:triggerPsn};
endfunction

interface RxRqBitmapManagerIfc;
    method Action configure(RxQpIndex index, RxQpConfig cfg);
    method Action start;
    method RxReceiveProgress progress(RxQpIndex index);
    method RxGlobalSeq nextGlobalSeq;
    method Bool faulted;
    interface Vector#(RxLaneCount, PipeIn#(RxParsedPacket)) packets;
    interface Vector#(RxLaneCount, PipeOut#(RxAdmittedPacket)) admitted;
    interface Vector#(RxLaneCount, PipeOut#(RxBufferRelease)) releases;
    interface PipeOut#(RxFeedback) feedbackOut;
    interface PipeOut#(RxError) errorOut;
endinterface

// Every disposition write stores one enum constant; commit is unreachable before
// that write. Expose the one-hot invariant to BSC's scheduler (-check-assert).
(* mutually_exclusive = "commitAdmit, commitPending, commitReplace, commitDuplicate, commitOutside, commitFatal" *)
module mkRxRqBitmapManager(RxRqBitmapManagerIfc);
    Reg#(Bool) running <- mkReg(False);
    Reg#(Bool) failed <- mkReg(False);
    Vector#(RxQpCount, Reg#(RxQpConfig)) cfgs <- replicateM(mkReg(unpack(0)));
    Vector#(RxQpCount, Reg#(RxRqState)) states <- replicateM(mkReg(unpack(0)));
    Vector#(RxQpCount, Reg#(Bit#(RxWindowSize))) pendingValid <- replicateM(mkReg(0));
    BRAM_PORT#(RxPendingIndex, RxParsedPacket) pendingPackets <- mkBRAMCore1(64, False);
    RegFile#(RxPendingIndex, RxPendingAge) pendingAge <- mkRegFileFull;
    Vector#(RxLaneCount, FIFOF#(RxParsedPacket)) inputQ <- replicateM(mkSizedFIFOF(rxRqInputQueueDepth));
    FIFOF#(RxParsedPacket) ingressQ <- mkSizedFIFOF(rxRqIngressQueueDepth);
    FIFOF#(RxAdmittedPacket) admittedRouteQ <- mkSizedFIFOF(rxRqRouteQueueDepth);
    FIFOF#(RxBufferRelease) releaseRouteQ <- mkSizedFIFOF(rxRqRouteQueueDepth);
    Vector#(RxLaneCount, FIFOF#(RxAdmittedPacket)) admittedQ <- replicateM(mkSizedFIFOF(rxRqLaneQueueDepth));
    Vector#(RxLaneCount, FIFOF#(RxBufferRelease)) releaseQ <- replicateM(mkSizedFIFOF(rxRqReleaseQueueDepth));
    FIFOF#(RxFeedback) feedbackQ <- mkSizedFIFOF(rxRqFeedbackQueueDepth);
    FIFOF#(RxError) errorQ <- mkSizedFIFOF(rxRqErrorQueueDepth);
    Reg#(RxGlobalSeq) globalSeq <- mkReg(0);
    Reg#(RxLaneId) ingressCursor <- mkReg(0);
    Reg#(RxQpIndex) pendingScanQp <- mkReg(0);
    Reg#(RxWindowIndex) pendingScanIndex <- mkReg(0);
    Reg#(Bool) resolvePhase <- mkReg(False);
    Reg#(RxRqPhase) phase <- mkReg(RQ_IDLE);

    // 全局仅一项状态事务在途。扫描也占用这个槽，避免旧 QP snapshot 覆盖新状态。
    Reg#(RxParsedPacket) packetReg <- mkRegU;
    Reg#(RxParsedPacket) scanPacketReg <- mkRegU;
    Reg#(RxQpIndex) qpReg <- mkRegU;
    Reg#(Bool) uniqueQp <- mkRegU;
    Reg#(RxQpConfig) cfgReg <- mkRegU;
    Reg#(RxRqState) stateReg <- mkRegU;
    Reg#(TxPsn) nextPsnReg <- mkRegU;
    Reg#(Bit#(RxWindowSize)) pendingBitsReg <- mkRegU;
    Reg#(RxParsedPacket) existingPendingReg <- mkRegU;
    Reg#(RxWindowIndex) bitmapIndexReg <- mkRegU;
    Reg#(RxRqDisposition) disposition <- mkRegU;
    Reg#(RxErrorCode) fatalCode <- mkRegU;
    Reg#(Bool) establishingReg <- mkRegU;
    Reg#(TxPsn) contextStartReg <- mkRegU;
    Reg#(TxPsn) contextLastReg <- mkRegU;
    Reg#(Bit#(64)) contextAddrReg <- mkRegU;
    Reg#(Bit#(32)) contextRkeyReg <- mkRegU;
    Reg#(TxLength) contextBytesReg <- mkRegU;
    Reg#(TxPsn) countMinusOneReg <- mkRegU;
    Reg#(TxPsn) packetIndexReg <- mkRegU;
    Reg#(Bit#(26)) divQuotient <- mkRegU;
    Reg#(Bit#(14)) divRemainder <- mkRegU;
    Reg#(Bit#(15)) divDivisor <- mkRegU;
    Reg#(Bit#(15)) divTwice <- mkRegU;
    Reg#(Bit#(15)) divThrice <- mkRegU;
    Reg#(Bit#(5)) divStep <- mkRegU;
    Reg#(Bit#(38)) scaledMinus16Reg <- mkRegU;
    Reg#(Bit#(28)) twelveIndexReg <- mkRegU;
    Reg#(Bit#(38)) messageOffsetReg <- mkRegU;
    Reg#(Bit#(38)) remainingReg <- mkRegU;
    Reg#(Bit#(13)) packetLimitReg <- mkRegU;
    Reg#(Bit#(38)) expectedBytesReg <- mkRegU;
    Reg#(RxRqWideParts) regionParts <- mkRegU;
    Reg#(RxRqWideParts) messageParts <- mkRegU;
    Reg#(RxRqWideParts) mrOffsetParts <- mkRegU;
    Reg#(Bit#(65)) regionEndReg <- mkRegU;
    Reg#(Bit#(65)) messageEndReg <- mkRegU;
    Reg#(Bit#(65)) mrOffsetReg <- mkRegU;
    Reg#(RxRqWideParts) physicalStartParts <- mkRegU;
    Reg#(Bit#(66)) physicalStartReg <- mkRegU;
    Reg#(RxRqWideParts) physicalEndParts <- mkRegU;
    Reg#(RxRqWideParts) physicalParts <- mkRegU;
    Reg#(Bit#(66)) physicalEndReg <- mkRegU;
    Reg#(Bit#(66)) physicalReg <- mkRegU;
    Reg#(Bool) virtualAccessReg <- mkRegU;
    Reg#(Bool) segmentReg <- mkRegU;
    Reg#(Bit#(16)) mergedReg <- mkRegU;
    Reg#(Bit#(5)) runReg <- mkRegU;
    Reg#(Bit#(5)) populationReg <- mkRegU;
    Reg#(TxPsn) mergedAckReg <- mkRegU;
    Reg#(Bit#(16)) normalizedReg <- mkRegU;
    Reg#(Bit#(5)) normalizedCountReg <- mkRegU;
    Reg#(Bit#(33)) seqLowReg <- mkRegU;
    Reg#(RxGlobalSeq) nextSeqReg <- mkRegU;
    Reg#(RxRqState) preparedState <- mkRegU;
    Reg#(RxAdmittedPacket) preparedAdmitted <- mkRegU;
    Reg#(RxFeedback) preparedFeedback <- mkRegU;
    Reg#(RxPendingAge) scanAgeReg <- mkRegU;
    Reg#(Bool) scanValidReg <- mkRegU;
    Reg#(RxRqScanDisposition) scanDisposition <- mkRegU;

    Bool pendingExists = False;
    for (Integer i = 0; i < valueOf(RxQpCount); i = i + 1)
        pendingExists = pendingExists || pendingValid[i] != 0;

    function Action finishCandidate();
        action
            phase <= RQ_IDLE;
            resolvePhase <= pendingExists;
        endaction
    endfunction

    function Action finishScan();
        action
            pendingScanIndex <= pendingScanIndex + 1;
            if (pendingScanIndex == fromInteger(rxPendingMaxAge))
                pendingScanQp <= pendingScanQp + 1;
            resolvePhase <= False;
            phase <= RQ_IDLE;
        endaction
    endfunction

    function Bit#(RxLaneCount) ingressReadyMask();
        Bit#(RxLaneCount) ready = 0;
        for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
            ready[i] = pack(inputQ[i].notEmpty);
        return ready;
    endfunction
    let selectedIngressLane = rxPickReadyLane(ingressReadyMask(), ingressCursor);
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        // 活动事务期间不补满 ingress，始终保留其刚取出的槽供 pending requeue。
        rule mergeIngressLane(phase == RQ_IDLE && !resolvePhase && isValid(selectedIngressLane)
                && fromMaybe(0, selectedIngressLane) == fromInteger(i));
            ingressQ.enq(inputQ[i].first);
            inputQ[i].deq;
            ingressCursor <= fromInteger((i + 1) % valueOf(RxLaneCount));
        endrule
    end

    rule selectCandidate(running && !failed && !resolvePhase && phase == RQ_IDLE);
        let packet = ingressQ.first;
        ingressQ.deq;
        Bit#(3) matchCount = 0;
        RxQpIndex qp = 0;
        for (Integer i = 0; i < valueOf(RxQpCount); i = i + 1) begin
            if (cfgs[i].valid && cfgs[i].qpn == packet.qpn) begin
                matchCount = matchCount + 1;
                qp = fromInteger(i);
            end
        end
        packetReg <= packet;
        qpReg <= qp;
        uniqueQp <= matchCount == 1;
        phase <= RQ_LOAD;
    endrule

    rule loadCandidate(running && !failed && phase == RQ_LOAD);
        if (!uniqueQp) begin
            disposition <= RQ_FATAL;
            fatalCode <= RX_UNKNOWN_QP;
            phase <= RQ_COMMIT;
        end
        else begin
            let state = states[qpReg];
            cfgReg <= cfgs[qpReg];
            stateReg <= state;
            nextPsnReg <= state.ackPsn + 1;
            pendingBitsReg <= pendingValid[qpReg];
            pendingPackets.put(False, {qpReg, truncate(packetReg.psn)}, unpack(0));
            phase <= RQ_CLASSIFY;
        end
    endrule

    rule classifyCandidate(running && !failed && phase == RQ_CLASSIFY);
        // The load phase issued the single-port read one cycle earlier.
        existingPendingReg <= pendingPackets.read;
        let packet = packetReg;
        let state = stateReg;
        TxPsn offset = packet.psn - nextPsnReg;
        Bool inWindow = offset < fromInteger(valueOf(RxWindowSize));
        RxWindowIndex bitmapIndex = truncate(offset);
        RxWindowIndex ring = truncate(packet.psn);
        Bool duplicate = inWindow && state.receiveBitmap[bitmapIndex] == 1;
        Bool pendingDuplicate = inWindow && pendingBitsReg[ring] == 1;
        bitmapIndexReg <= bitmapIndex;
        // Scratch context is unused for discarded packets. Sampling it for all
        // classifications keeps the subtract/window checks off wide enables.
        Bool establishing = !state.contextValid && packet.first
            && packet.psn == nextPsnReg;
        establishingReg <= establishing;
        contextStartReg <= establishing ? packet.psn : state.startPsn;
        contextAddrReg <= establishing ? packet.remoteAddr : state.remoteAddr;
        contextRkeyReg <= establishing ? packet.rkey : state.rkey;
        contextBytesReg <= establishing ? packet.messageBytes : state.messageBytes;
        RxRqDisposition classified = RQ_ADMIT;
        if (pendingDuplicate && packet.first) begin
            classified = RQ_REPLACE;
            phase <= RQ_COMMIT;
        end
        else if (rxPsnBefore(packet.psn, nextPsnReg) || duplicate || pendingDuplicate) begin
            classified = RQ_DUPLICATE;
            phase <= RQ_COMMIT;
        end
        else if (!inWindow) begin
            classified = RQ_OUTSIDE;
            phase <= RQ_COMMIT;
        end
        else begin
            phase <= RQ_COUNT;
        end
        disposition <= classified;
    endrule

    rule prepareCount(running && !failed && phase == RQ_COUNT);
        let firstLimit = firstPayloadLimit(cfgReg.pmtu);
        let contLimit = contPayloadLimit(cfgReg.pmtu);
        if (!establishingReg) begin
            contextLastReg <= stateReg.lastPsn;
            phase <= RQ_INDEX;
        end
        else if (contextBytesReg == 0 || firstLimit == 0 || contLimit == 0) begin
            countMinusOneReg <= '1;
            phase <= RQ_INDEX;
        end
        else if (contextBytesReg <= zeroExtend(firstLimit)) begin
            countMinusOneReg <= 0;
            phase <= RQ_INDEX;
        end
        else begin
            // legacy 的 CONT-FIRST=16，因此 ceil 分子 len-FIRST+CONT-1 精确等于 len+15。
            divQuotient <= zeroExtend(contextBytesReg) + 26'd15;
            divRemainder <= 0;
            Bit#(15) divisor = zeroExtend(contLimit);
            divDivisor <= divisor;
            divTwice <= divisor << 1;
            divThrice <= (divisor << 1) + divisor;
            divStep <= 0;
            phase <= RQ_DIVIDE;
        end
    endrule

    // Thirteen cycles instead of26; denominator multiples were registered
    // in prepareCount, avoiding two serial compare/subtract steps per cycle.
    rule divideCount(running && !failed && phase == RQ_DIVIDE);
        match {.quotient, .remainder} = rxRqDivideRadix4(
            divQuotient, divRemainder, divDivisor, divTwice, divThrice);
        divRemainder <= remainder;
        divQuotient <= quotient;
        if (divStep == 12) begin
            // 最大合法消息只有 137519 包，continuation 商不会溢出 18 bit。
            countMinusOneReg <= zeroExtend(quotient[17:0]);
            phase <= RQ_INDEX;
        end
        else divStep <= divStep + 1;
    endrule

    rule contextIndex(running && !failed && phase == RQ_INDEX);
        if (establishingReg)
            contextLastReg <= contextStartReg + countMinusOneReg;
        packetIndexReg <= packetReg.psn - contextStartReg;
        phase <= RQ_BELONGS;
    endrule

    rule checkContext(running && !failed && phase == RQ_BELONGS);
        Bool belongs = (stateReg.contextValid || establishingReg)
            && packetIndexReg[23] == 0
            && rxPsnAtOrAfter(contextLastReg, packetReg.psn);
        if (!belongs) begin
            disposition <= RQ_PENDING;
            phase <= RQ_COMMIT;
        end
        else begin
            // FIRST+(i-1)*CONT = i*MTU-12*i-16，i=0 单独处理。
            scaledMinus16Reg <= rxRqScaledIndex(packetIndexReg, cfgReg.pmtu) - 16;
            Bit#(28) index = zeroExtend(packetIndexReg);
            twelveIndexReg <= (index << 3) + (index << 2);
            phase <= RQ_OFFSET;
        end
    endrule

    rule packetOffset(running && !failed && phase == RQ_OFFSET);
        messageOffsetReg <= packetIndexReg == 0 ? 0
            : scaledMinus16Reg - zeroExtend(twelveIndexReg);
        phase <= RQ_RANGES;
    endrule

    rule rangeParts(running && !failed && phase == RQ_RANGES);
        Bit#(38) bytes = zeroExtend(contextBytesReg);
        remainingReg <= messageOffsetReg < bytes ? bytes - messageOffsetReg : 0;
        packetLimitReg <= packetIndexReg == 0
            ? firstPayloadLimit(cfgReg.pmtu) : contPayloadLimit(cfgReg.pmtu);
        regionParts <= rxRqAddParts(zeroExtend(cfgReg.virtualBase), zeroExtend(cfgReg.regionBytes));
        messageParts <= rxRqAddParts(zeroExtend(contextAddrReg), zeroExtend(contextBytesReg));
        mrOffsetParts <= rxRqSubParts(zeroExtend(contextAddrReg), zeroExtend(cfgReg.virtualBase));
        phase <= RQ_RANGE_FINISH;
    endrule

    rule finishRanges(running && !failed && phase == RQ_RANGE_FINISH);
        regionEndReg <= truncate(rxRqFinishAdd(regionParts));
        messageEndReg <= truncate(rxRqFinishAdd(messageParts));
        mrOffsetReg <= truncate(rxRqFinishSub(mrOffsetParts));
        expectedBytesReg <= remainingReg < zeroExtend(packetLimitReg)
            ? remainingReg : zeroExtend(packetLimitReg);
        phase <= RQ_PHYSICAL_START;
    endrule

    rule physicalStart(running && !failed && phase == RQ_PHYSICAL_START);
        physicalStartParts <= rxRqAddParts(zeroExtend(cfgReg.physicalBase), zeroExtend(mrOffsetReg));
        Bool virtualRange = contextAddrReg >= cfgReg.virtualBase
            && messageEndReg <= regionEndReg && messageEndReg <= rxAddressLimit65();
        virtualAccessReg <= txPmtuBytes(cfgReg.pmtu) != 0 && cfgReg.remoteWrite
            && cfgReg.rkey == contextRkeyReg && contextBytesReg != 0 && virtualRange;
        Bool expectedLast = messageOffsetReg + expectedBytesReg == zeroExtend(contextBytesReg);
        segmentReg <= packetReg.first == (packetIndexReg == 0)
            && packetReg.last == expectedLast
            && (!packetReg.first || (packetReg.remoteAddr == contextAddrReg
                && packetReg.rkey == contextRkeyReg && packetReg.messageBytes == contextBytesReg))
            && expectedBytesReg != 0 && zeroExtend(packetReg.payloadBytes) == expectedBytesReg;
        phase <= RQ_PHYSICAL_FINISH;
    endrule

    rule finishPhysicalStart(running && !failed && phase == RQ_PHYSICAL_FINISH);
        let start = rxRqFinishAdd(physicalStartParts);
        physicalStartReg <= start;
        phase <= RQ_PHYSICAL_END;
    endrule

    rule physicalEnds(running && !failed && phase == RQ_PHYSICAL_END);
        physicalEndParts <= rxRqAddParts(physicalStartReg, zeroExtend(contextBytesReg));
        physicalParts <= rxRqAddParts(physicalStartReg, zeroExtend(messageOffsetReg));
        phase <= RQ_VALIDATE;
    endrule

    rule validateCandidate(running && !failed && phase == RQ_VALIDATE);
        let physicalEnd = rxRqFinishAdd(physicalEndParts);
        physicalReg <= rxRqFinishAdd(physicalParts);
        physicalEndReg <= physicalEnd;
        // 高字 finalize 与比较拆拍，避免 carry 继续进入 fault/commit 的全局 enable。
        phase <= RQ_COUNTS;
    endrule

    rule validateAndCount(running && !failed && phase == RQ_COUNTS);
        Bool access = virtualAccessReg && physicalEndReg <= rxAddressLimit66();
        if (!access || !segmentReg) begin
            disposition <= RQ_FATAL;
            fatalCode <= access ? RX_BAD_SEGMENT : RX_ACCESS_DENIED;
            phase <= RQ_COMMIT;
        end
        else begin
            Bit#(16) merged = stateReg.receiveBitmap | (16'b1 << bitmapIndexReg);
            mergedReg <= merged;
            runReg <= rxRqRunLength(merged);
            populationReg <= rxRqPopcount(merged);
            seqLowReg <= zeroExtend(globalSeq[31:0]) + 1;
            phase <= RQ_NORMALIZE;
        end
    endrule

    rule normalizeBitmap(running && !failed && phase == RQ_NORMALIZE);
        mergedAckReg <= stateReg.ackPsn + zeroExtend(runReg);
        normalizedReg <= mergedReg >> runReg;
        normalizedCountReg <= populationReg - runReg;
        Bit#(32) seqHigh = globalSeq[63:32] + zeroExtend(seqLowReg[32]);
        nextSeqReg <= {seqHigh, seqLowReg[31:0]};
        phase <= RQ_PREPARE;
    endrule

    rule prepareAdmit(running && !failed && phase == RQ_PREPARE);
        RxRqState nextState = stateReg;
        if (establishingReg) begin
            nextState.contextValid = True;
            nextState.startPsn = contextStartReg;
            nextState.lastPsn = contextLastReg;
            nextState.remoteAddr = contextAddrReg;
            nextState.rkey = contextRkeyReg;
            nextState.messageBytes = contextBytesReg;
        end
        nextState.ackPsn = mergedAckReg;
        nextState.receiveBitmap = normalizedReg;
        nextState.oooCount = zeroExtend(normalizedCountReg);
        Bool ackValid = mergedAckReg != stateReg.ackPsn;
        Bool complete = ackValid && rxPsnAtOrAfter(mergedAckReg, contextLastReg);
        if (complete) nextState.contextValid = False;
        preparedState <= nextState;
        preparedAdmitted <= RxAdmittedPacket {
            globalSeq:globalSeq, payloadTag:packetReg.payloadTag,
            lane:packetReg.lane, qp:qpReg, qpn:packetReg.qpn, psn:packetReg.psn,
            dmaAddr:truncate(physicalReg), payloadStart:packetReg.payloadStart,
            payloadBytes:packetReg.payloadBytes, messageBytes:contextBytesReg,
            first:packetReg.first, last:packetReg.last, ackValid:ackValid,
            ackPsnAfterMerge:mergedAckReg, messageComplete:complete,
            messageLastPsn:contextLastReg};
        preparedFeedback <= rxFeedbackSnapshot(cfgReg, nextState, packetReg.psn, False);
        disposition <= RQ_ADMIT;
        phase <= RQ_COMMIT;
    endrule

    // 每个分支只依赖它实际要写的队列；状态和所有相关输出在同一拍原子提交。
    rule commitAdmit(running && !failed && phase == RQ_COMMIT && rxRqDispositionIs(disposition, RQ_ADMIT));
        admittedRouteQ.enq(preparedAdmitted);
        feedbackQ.enq(preparedFeedback);
        states[qpReg] <= preparedState;
        globalSeq <= nextSeqReg;
        finishCandidate;
    endrule
    rule commitPending(running && !failed && phase == RQ_COMMIT && rxRqDispositionIs(disposition, RQ_PENDING));
        RxWindowIndex ring = truncate(packetReg.psn);
        pendingPackets.put(True, {qpReg, ring}, packetReg);
        pendingAge.upd({qpReg, ring}, 0);
        Bit#(RxWindowSize) bits = pendingBitsReg;
        bits[ring] = 1;
        pendingValid[qpReg] <= bits;
        finishCandidate;
    endrule
    rule commitReplace(running && !failed && phase == RQ_COMMIT && rxRqDispositionIs(disposition, RQ_REPLACE));
        RxWindowIndex ring = truncate(packetReg.psn);
        releaseRouteQ.enq(RxBufferRelease{tag:existingPendingReg.payloadTag});
        pendingPackets.put(True, {qpReg, ring}, packetReg);
        pendingAge.upd({qpReg, ring}, 0);
        finishCandidate;
    endrule
    rule commitDuplicate(running && !failed && phase == RQ_COMMIT && rxRqDispositionIs(disposition, RQ_DUPLICATE));
        releaseRouteQ.enq(RxBufferRelease{tag:packetReg.payloadTag});
        feedbackQ.enq(rxFeedbackSnapshot(cfgReg, stateReg, packetReg.psn, False));
        finishCandidate;
    endrule
    rule commitOutside(running && !failed && phase == RQ_COMMIT && rxRqDispositionIs(disposition, RQ_OUTSIDE));
        releaseRouteQ.enq(RxBufferRelease{tag:packetReg.payloadTag});
        feedbackQ.enq(rxFeedbackSnapshot(cfgReg, stateReg, packetReg.psn, True));
        errorQ.enq(RxError{qpn:packetReg.qpn, psn:packetReg.psn, code:RX_OUT_OF_WINDOW});
        finishCandidate;
    endrule
    rule commitFatal(running && !failed && phase == RQ_COMMIT && rxRqDispositionIs(disposition, RQ_FATAL));
        releaseRouteQ.enq(RxBufferRelease{tag:packetReg.payloadTag});
        errorQ.enq(RxError{qpn:packetReg.qpn, psn:packetReg.psn, code:fatalCode});
        failed <= True;
        finishCandidate;
    endrule

    // Synchronous packet read uses the existing SELECT -> CHECK boundary.
    rule selectPending(running && !failed && resolvePhase && phase == RQ_IDLE && pendingExists);
        pendingPackets.put(False, {pendingScanQp, pendingScanIndex}, unpack(0));
        scanAgeReg <= pendingAge.sub({pendingScanQp, pendingScanIndex});
        scanValidReg <= pendingValid[pendingScanQp][pendingScanIndex] == 1;
        stateReg <= states[pendingScanQp];
        cfgReg <= cfgs[pendingScanQp];
        phase <= RQ_SCAN_CHECK;
    endrule
    rule checkPending(running && !failed && phase == RQ_SCAN_CHECK);
        let scanPacket = pendingPackets.read;
        scanPacketReg <= scanPacket;
        TxPsn index = scanPacket.psn - stateReg.startPsn;
        Bool belongs = stateReg.contextValid && index[23] == 0
            && rxPsnAtOrAfter(stateReg.lastPsn, scanPacket.psn);
        Bool starts = !stateReg.contextValid && scanPacket.first
            && scanPacket.psn == stateReg.ackPsn + 1;
        if (!scanValidReg) scanDisposition <= RQ_SCAN_SKIP;
        else if (belongs || starts) scanDisposition <= RQ_SCAN_REQUEUE;
        else if (scanAgeReg == fromInteger(rxPendingMaxAge)) scanDisposition <= RQ_SCAN_TIMEOUT;
        else scanDisposition <= RQ_SCAN_AGE;
        phase <= RQ_SCAN_COMMIT;
    endrule
    rule requeuePending(running && !failed && phase == RQ_SCAN_COMMIT && scanDisposition == RQ_SCAN_REQUEUE);
        ingressQ.enq(scanPacketReg);
        Bit#(RxWindowSize) bits = pendingValid[pendingScanQp];
        bits[pendingScanIndex] = 0;
        pendingValid[pendingScanQp] <= bits;
        finishScan;
    endrule
    rule timeoutPending(running && !failed && phase == RQ_SCAN_COMMIT && scanDisposition == RQ_SCAN_TIMEOUT);
        releaseRouteQ.enq(RxBufferRelease{tag:scanPacketReg.payloadTag});
        feedbackQ.enq(rxFeedbackSnapshot(cfgReg, stateReg, scanPacketReg.psn, True));
        errorQ.enq(RxError{qpn:scanPacketReg.qpn, psn:scanPacketReg.psn, code:RX_PENDING_TIMEOUT});
        Bit#(RxWindowSize) bits = pendingValid[pendingScanQp];
        bits[pendingScanIndex] = 0;
        pendingValid[pendingScanQp] <= bits;
        finishScan;
    endrule
    rule agePending(running && !failed && phase == RQ_SCAN_COMMIT && scanDisposition == RQ_SCAN_AGE);
        pendingAge.upd({pendingScanQp, pendingScanIndex}, scanAgeReg + 1);
        finishScan;
    endrule
    rule skipPending(running && !failed && phase == RQ_SCAN_COMMIT && scanDisposition == RQ_SCAN_SKIP);
        finishScan;
    endrule
    rule advanceIdleToResolve(running && !failed && phase == RQ_IDLE && !resolvePhase
            && pendingExists && !ingressQ.notEmpty);
        resolvePhase <= True;
    endrule

    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        rule routeAdmitted(admittedRouteQ.first.lane == fromInteger(i));
            admittedQ[i].enq(admittedRouteQ.first);
            admittedRouteQ.deq;
        endrule
        rule routeRelease(releaseRouteQ.first.tag.lane == fromInteger(i));
            releaseQ[i].enq(releaseRouteQ.first);
            releaseRouteQ.deq;
        endrule
    end

    Vector#(RxLaneCount, PipeIn#(RxParsedPacket)) packetInputs;
    Vector#(RxLaneCount, PipeOut#(RxAdmittedPacket)) admittedOutputs;
    Vector#(RxLaneCount, PipeOut#(RxBufferRelease)) releaseOutputs;
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        packetInputs[i] = interface PipeIn;
            method Action enq(RxParsedPacket packet) if (running && !failed && inputQ[i].notFull);
                inputQ[i].enq(packet);
            endmethod
            method Bit#(1) notFull = pack(running && !failed && inputQ[i].notFull);
        endinterface;
        admittedOutputs[i] = toPipeOut(admittedQ[i]);
        releaseOutputs[i] = toPipeOut(releaseQ[i]);
    end
    method Action configure(RxQpIndex index, RxQpConfig cfg) if (!running);
        cfgs[index] <= cfg;
        RxRqState initialState = unpack(0);
        initialState.ackPsn = cfg.initialPsn - 1;
        states[index] <= initialState;
        pendingValid[index] <= 0;
    endmethod
    method Action start if (!running);
        running <= True;
    endmethod
    method RxReceiveProgress progress(RxQpIndex index);
        let state = states[index];
        return RxReceiveProgress{ackPsn:state.ackPsn,
            receiveBitmap:state.receiveBitmap, oooCount:state.oooCount};
    endmethod
    method RxGlobalSeq nextGlobalSeq = globalSeq;
    method Bool faulted = failed;
    interface packets = packetInputs;
    interface admitted = admittedOutputs;
    interface releases = releaseOutputs;
    interface feedbackOut = toPipeOut(feedbackQ);
    interface errorOut = toPipeOut(errorQ);
endmodule
endpackage
