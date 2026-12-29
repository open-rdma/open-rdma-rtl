package RxOrderedQueueManager;
import Vector::*;
import FIFOF::*;
import RWire::*;
import CommonTypes::*;
import TxTypes::*;
import RxTypes::*;

Integer rxOrderedQueueDepth = 4;
Integer rxOrderedRetireQueueDepth = 8;
Integer rxOrderedIngressQueueDepth = 8;
Integer rxOrderedResponseQueueDepth = 4;
Integer rxOrderedCreditQueueDepth = 8;
Integer rxOrderedCompletionQueueDepth = 8;
Integer rxOrderedErrorQueueDepth = 16;
Bit#(64) rxInitialOrderedGrantLimit = 64'd4;

typedef struct {
    RxOrderedSeq orderedSeq;
    TxQpn qpn;
    TxPsn barrierPsn;
    Bit#(64) barrierPosition;
    Bit#(64) dmaAddr;
    Bit#(32) value;
} RxOrderedEntry deriving(Bits, Eq, FShow);

// Address stages retain static configuration. Final admission owns one token;
// barrier state cannot change until it commits, while capacity is checked live.
typedef struct {
    RxOrderedFlagIngress flag;
    RxQpConfig cfg;
    RxQpIndex qp;
    Bool uniqueMatch;
} RxOrderedDecoded deriving(Bits, Eq, FShow);

typedef struct {
    RxOrderedDecoded decoded;
    Bit#(33) lowDifference;
} RxOrderedOffsetLow deriving(Bits, Eq, FShow);

typedef struct {
    RxOrderedFlagIngress flag;
    RxQpIndex qp;
    Bool allowed;
    Bit#(64) offset;
    Bit#(64) physicalBase;
    Bit#(64) regionBytes;
} RxOrderedOffset deriving(Bits, Eq, FShow);

typedef struct {
    RxOrderedOffset translated;
    Bit#(33) physicalLow;
    Bit#(33) endLow;
} RxOrderedAddressLow deriving(Bits, Eq, FShow);

typedef struct {
    RxOrderedFlagIngress flag;
    RxQpIndex qp;
    Bool allowed;
    Bit#(65) physical;
    Bit#(65) endOffset;
    Bit#(64) regionBytes;
} RxOrderedCheckedAddress deriving(Bits, Eq, FShow);

// Keep the range comparators out of the final admission/error arbitration.
typedef struct {
    RxOrderedFlagIngress flag;
    RxQpIndex qp;
    Bool allowed;
    Bit#(64) physical;
} RxOrderedAdmission deriving(Bits, Eq, FShow);

typedef enum { ORDER_ADMISSION_IDLE, ORDER_ADMISSION_SELECTED,
    ORDER_ADMISSION_POSITIONED, ORDER_ADMISSION_CHECKED }
    RxOrderedAdmissionPhase deriving(Bits, Eq, FShow);

// The sign of a modular 24-bit subtraction needs only the low-bit borrow.
// Compare three small slices in parallel instead of propagating a 24-bit carry.
function Bool rxOrderedPsnAtOrAfter(TxPsn watermark, TxPsn barrier);
    Bool borrowLow = watermark[7:0] < barrier[7:0];
    Bool borrowMid = watermark[15:8] < barrier[15:8]
        || (watermark[15:8] == barrier[15:8] && borrowLow);
    Bool borrow = watermark[22:16] < barrier[22:16]
        || (watermark[22:16] == barrier[22:16] && borrowMid);
    return (watermark[23] == barrier[23]) != borrow;
endfunction

// Resolve new barriers within the serial half-range around the watermark.
// Keeping the extended position prevents queued flags from becoming "future"
// again when DMA progress crosses the half-range or wraps the 24-bit PSN.
function Bit#(64) rxOrderedPsnPosition(Bit#(40) epoch, TxPsn watermark, TxPsn barrier);
    Bit#(40) resolved = epoch;
    if (rxOrderedPsnAtOrAfter(barrier, watermark)) begin
        if (barrier < watermark) resolved = epoch + 1;
    end
    else if (barrier > watermark) resolved = epoch - 1;
    return {resolved, barrier};
endfunction

// 分段 carry：不让 64-bit 递增串接在动态 QP mux 后面。
function Bit#(64) rxOrderedIncrement(Bit#(64) value);
    Bit#(16) a = value[15:0] + 1;
    Bit#(16) b = value[31:16] + zeroExtend(pack(value[15:0] == '1));
    Bit#(16) c = value[47:32] + zeroExtend(pack(value[31:0] == '1));
    Bit#(16) d = value[63:48] + zeroExtend(pack(value[47:0] == '1));
    return {d, c, b, a};
endfunction

function Bool rxOrderedAddressFits(RxOrderedCheckedAddress value);
    // 对 exclusive end 保留进位，禁止 64-bit 回绕伪装成合法地址。
    Bool regionFits = value.endOffset[64] == 0
        && (value.endOffset[63:32] < value.regionBytes[63:32]
            || (value.endOffset[63:32] == value.regionBytes[63:32]
                && value.endOffset[31:0] <= value.regionBytes[31:0]));
    Bool physicalFits = value.physical[64] == 0
        && (value.physical[63:32] != '1
            || value.physical[31:0] <= 32'hfffffffc);
    return value.allowed && regionFits && physicalFits;
endfunction

interface RxOrderedQueueManagerIfc;
    method Action configureEpoch(RxEpoch value);
    method Action configure(RxQpIndex index, RxQpConfig cfg);
    method Action start;
    method TxPsn dmaAckPsn(RxQpIndex index);
    method Bool faulted;
    interface PipeIn#(RxDmaRetire) retireIn;
    interface PipeIn#(RxOrderedFlagIngress) orderedFlagIn;
    interface PipeOut#(RxFlagDmaRequest) flagRequestOut;
    interface PipeIn#(RxFlagDmaResponse) flagResponseIn;
    interface PipeOut#(RxOrderedCredit) creditOut;
    interface PipeOut#(RxCompletion) completionOut;
    interface PipeOut#(RxError) errorOut;
endinterface

module mkRxOrderedQueueManager(RxOrderedQueueManagerIfc);
    Reg#(Bool) running <- mkReg(False);
    Reg#(Bool) failed <- mkReg(False);
    Reg#(Bool) epochConfigured <- mkReg(False);
    Reg#(RxEpoch) currentEpoch <- mkReg(0);
    // 只复位配置有效位，不把 reset 扇出到四份宽配置和未使用的 bank 数据。
    Vector#(RxQpCount, Reg#(Bool)) cfgConfigured <- replicateM(mkReg(False));
    Vector#(RxQpCount, Reg#(RxQpConfig)) cfgs <- replicateM(mkRegU);
    Vector#(RxQpCount, Reg#(TxPsn)) dmaAck <- replicateM(mkReg(0));
    Vector#(RxQpCount, Reg#(Bit#(40))) dmaAckEpoch <- replicateM(mkReg(1));
    Vector#(RxQpCount, Reg#(Bit#(64))) grantLimit <- replicateM(mkRegU);
    Vector#(RxQpCount, Reg#(Bool)) lastBarrierValid <- replicateM(mkReg(False));
    Vector#(RxQpCount, Reg#(Bit#(64))) lastBarrier <- replicateM(mkRegU);
    Vector#(RxQpCount, FIFOF#(RxOrderedEntry)) orderedQ <- replicateM(mkSizedFIFOF(rxOrderedQueueDepth));
    FIFOF#(RxDmaRetire) retireQ <- mkSizedFIFOF(rxOrderedRetireQueueDepth);
    FIFOF#(RxOrderedFlagIngress) ingressQ <- mkSizedFIFOF(rxOrderedIngressQueueDepth);
    FIFOF#(RxFlagDmaResponse) flagResponseQ <- mkSizedFIFOF(rxOrderedResponseQueueDepth);
    FIFOF#(RxOrderedCredit) creditQ <- mkSizedFIFOF(rxOrderedCreditQueueDepth);
    FIFOF#(RxCompletion) completionQ <- mkSizedFIFOF(rxOrderedCompletionQueueDepth);
    FIFOF#(RxError) errorQ <- mkSizedFIFOF(rxOrderedErrorQueueDepth);
    // Fail-stop permits only one error per reset. Capture it before the RAM mux.
    Reg#(RxError) pendingError <- mkRegU;
    Reg#(Bool) errorPending <- mkReg(False);
    function Action recordError(RxError value);
        action
            pendingError <= value;
            errorPending <= True;
        endaction
    endfunction
    // Must run after failed becomes True; otherwise the captured error is lost.
    rule publishError(errorPending);
        errorQ.enq(pendingError);
        errorPending <= False;
    endrule

    // 普通 FIFO 而非 bypass/pipeline FIFO：每级 ready 只依赖本级已寄存的占用。
    FIFOF#(RxOrderedDecoded) decodedQ <- mkSizedFIFOF(2);
    FIFOF#(RxOrderedOffsetLow) offsetLowQ <- mkSizedFIFOF(2);
    FIFOF#(RxOrderedOffset) offsetQ <- mkSizedFIFOF(2);
    FIFOF#(RxOrderedAddressLow) addressLowQ <- mkSizedFIFOF(2);
    FIFOF#(RxOrderedCheckedAddress) checkedQ <- mkSizedFIFOF(2);
    FIFOF#(RxOrderedAdmission) admissionQ <- mkSizedFIFOF(2);
    Reg#(RxOrderedAdmissionPhase) admissionPhase <- mkReg(ORDER_ADMISSION_IDLE);
    Reg#(RxOrderedAdmission) pendingAdmission <- mkRegU;
    Reg#(Bit#(64)) admissionBarrier <- mkRegU;
    Reg#(Bit#(40)) admissionEpoch <- mkRegU;
    Reg#(TxPsn) admissionDmaAck <- mkRegU;
    Reg#(Bit#(64)) admissionPosition <- mkRegU;
    Reg#(Bool) admissionBarrierValid <- mkRegU;
    Reg#(Bool) admissionOrdered <- mkRegU;

    Reg#(RxGlobalSeq) expectedRetire <- mkReg(0);
    Reg#(RxOrderedSeq) nextOrderedSeq <- mkReg(0);
    Reg#(RxQpIndex) selectionCursor <- mkReg(0);
    Reg#(Bool) selectedValid <- mkReg(False);
    Reg#(RxQpIndex) selectedQp <- mkRegU;
    Reg#(RxOrderedEntry) selectedEntry <- mkRegU;
    Reg#(Bit#(64)) selectedNextGrant <- mkRegU;
    Reg#(Bool) flagOutstanding <- mkReg(False);
    Reg#(RxOrderedSeq) expectedFlagResponse <- mkRegU;
    RWire#(Tuple2#(RxQpIndex, Bit#(64))) dequeueQp <- mkRWire;
    RWire#(RxDmaRetire) updateAck <- mkRWire;

    for (Integer i = 0; i < valueOf(RxQpCount); i = i + 1) begin
        rule dequeueAcceptedFlag(dequeueQp.wget matches tagged Valid {.qp, .grant}
                &&& qp == fromInteger(i));
            orderedQ[i].deq;
            grantLimit[i] <= grant;
        endrule
        rule updateDmaAck(updateAck.wget matches tagged Valid .retired
                &&& retired.qp == fromInteger(i));
            if (retired.ackPsnAfterMerge < dmaAck[i])
                dmaAckEpoch[i] <= dmaAckEpoch[i] + 1;
            dmaAck[i] <= retired.ackPsnAfterMerge;
        endrule
    end

    // 成功路径不写 failed/errorQ，避免持续 retire 饿死成功 flag response。
    rule retireWithoutCompletion(running && !failed && retireQ.first.success
            && retireQ.first.globalSeq == expectedRetire && !retireQ.first.messageComplete);
        let retired = retireQ.first;
        retireQ.deq;
        expectedRetire <= rxOrderedIncrement(expectedRetire);
        if (retired.ackValid) updateAck.wset(retired);
    endrule
    rule retireWithCompletion(running && !failed && retireQ.first.success
            && retireQ.first.globalSeq == expectedRetire && retireQ.first.messageComplete);
        let retired = retireQ.first;
        retireQ.deq;
        expectedRetire <= rxOrderedIncrement(expectedRetire);
        if (retired.ackValid) updateAck.wset(retired);
        // CQE 表示 payload DMA retire，不等待 ordered flag 的 DMA response。
        completionQ.enq(RxCompletion{qpn:retired.qpn, lastPsn:retired.messageLastPsn,
            bytes:retired.messageBytes, success:True});
    endrule
    rule rejectBadRetire(running && !failed && (!retireQ.first.success
            || retireQ.first.globalSeq != expectedRetire));
        let retired = retireQ.first;
        retireQ.deq;
        recordError(RxError{qpn:retired.qpn, psn:retired.psn, code:RX_ORDERED_BAD_RETIRE});
        failed <= True;
    endrule

    rule decodeFlag(running && !failed);
        let flag = ingressQ.first;
        Bit#(RxQpCount) mask = 0;
        Bit#(SizeOf#(RxQpConfig)) cfgBits = 0;
        RxQpIndex qp = 0;
        for (Integer i = 0; i < valueOf(RxQpCount); i = i + 1) begin
            Bool matchesQp = cfgConfigured[i] && cfgs[i].valid && cfgs[i].qpn == flag.qpn;
            mask[i] = pack(matchesQp);
            cfgBits = cfgBits | (matchesQp ? pack(cfgs[i]) : 0);
            qp = qp | (matchesQp ? fromInteger(i) : 0);
        end
        decodedQ.enq(RxOrderedDecoded{flag:flag, cfg:unpack(cfgBits), qp:qp,
            uniqueMatch:mask != 0 && (mask & (mask - 1)) == 0});
        ingressQ.deq;
    endrule

    rule subtractOffsetLow(running && !failed);
        let decoded = decodedQ.first;
        Bit#(33) low = zeroExtend(decoded.flag.flagAddr[31:0])
            - zeroExtend(decoded.cfg.virtualBase[31:0]);
        offsetLowQ.enq(RxOrderedOffsetLow{decoded:decoded, lowDifference:low});
        decodedQ.deq;
    endrule

    rule subtractOffsetHigh(running && !failed);
        let value = offsetLowQ.first;
        let decoded = value.decoded;
        Bit#(33) high = zeroExtend(decoded.flag.flagAddr[63:32])
            - zeroExtend(decoded.cfg.virtualBase[63:32]) - zeroExtend(value.lowDifference[32]);
        Bool allowed = decoded.uniqueMatch && decoded.cfg.remoteWrite
            && decoded.cfg.rkey == decoded.flag.rkey && decoded.flag.flagAddr[1:0] == 0
            && high[32] == 0;
        offsetQ.enq(RxOrderedOffset{flag:decoded.flag, qp:decoded.qp, allowed:allowed,
            offset:{high[31:0], value.lowDifference[31:0]},
            physicalBase:decoded.cfg.physicalBase, regionBytes:decoded.cfg.regionBytes});
        offsetLowQ.deq;
    endrule

    rule addAddressLow(running && !failed);
        let value = offsetQ.first;
        Bit#(33) physicalLow = zeroExtend(value.physicalBase[31:0])
            + zeroExtend(value.offset[31:0]);
        Bit#(33) endLow = zeroExtend(value.offset[31:0]) + 4;
        addressLowQ.enq(RxOrderedAddressLow{translated:value,
            physicalLow:physicalLow, endLow:endLow});
        offsetQ.deq;
    endrule

    rule addAddressHigh(running && !failed);
        let value = addressLowQ.first;
        let translated = value.translated;
        Bit#(33) physicalHigh = zeroExtend(translated.physicalBase[63:32])
            + zeroExtend(translated.offset[63:32]) + zeroExtend(value.physicalLow[32]);
        Bit#(33) endHigh = zeroExtend(translated.offset[63:32]) + zeroExtend(value.endLow[32]);
        checkedQ.enq(RxOrderedCheckedAddress{flag:translated.flag, qp:translated.qp,
            allowed:translated.allowed, physical:{physicalHigh, value.physicalLow[31:0]},
            endOffset:{endHigh, value.endLow[31:0]}, regionBytes:translated.regionBytes});
        addressLowQ.deq;
    endrule

    rule validateAddress(running && !failed);
        let value = checkedQ.first;
        admissionQ.enq(RxOrderedAdmission{flag:value.flag, qp:value.qp,
            allowed:rxOrderedAddressFits(value), physical:truncate(value.physical)});
        checkedQ.deq;
    endrule

    // Only this final transaction can update lastBarrier. A snapshot taken
    // after reserving the head remains valid until commit, including stalls.
    rule selectAdmission(running && !failed && admissionPhase == ORDER_ADMISSION_IDLE);
        let value = admissionQ.first;
        admissionQ.deq;
        pendingAdmission <= value;
        admissionBarrier <= lastBarrier[value.qp];
        admissionBarrierValid <= lastBarrierValid[value.qp];
        admissionEpoch <= dmaAckEpoch[value.qp];
        admissionDmaAck <= dmaAck[value.qp];
        admissionPhase <= ORDER_ADMISSION_SELECTED;
    endrule
    rule locateAdmissionBarrier(running && !failed
            && admissionPhase == ORDER_ADMISSION_SELECTED);
        admissionPosition <= rxOrderedPsnPosition(admissionEpoch,
            admissionDmaAck, pendingAdmission.flag.barrierPsn);
        admissionPhase <= ORDER_ADMISSION_POSITIONED;
    endrule
    rule compareAdmissionBarrier(running && !failed
            && admissionPhase == ORDER_ADMISSION_POSITIONED);
        TxPsn distance = pendingAdmission.flag.barrierPsn - admissionDmaAck;
        admissionOrdered <= distance != 24'h800000
            && (!admissionBarrierValid || admissionPosition >= admissionBarrier);
        admissionPhase <= ORDER_ADMISSION_CHECKED;
    endrule

    let checked = pendingAdmission;
    Bool addressFits = checked.allowed;
    rule rejectInvalidAddress(running && !failed
            && admissionPhase == ORDER_ADMISSION_CHECKED && !addressFits);
        admissionPhase <= ORDER_ADMISSION_IDLE;
        recordError(RxError{qpn:checked.flag.qpn, psn:checked.flag.barrierPsn,
            code:RX_ORDERED_BAD_FLAG});
        failed <= True;
    endrule

    for (Integer i = 0; i < valueOf(RxQpCount); i = i + 1) begin
        Bool ordered = admissionOrdered;
        rule rejectInvalidOrder(running && !failed && admissionPhase == ORDER_ADMISSION_CHECKED && addressFits
                && checked.qp == fromInteger(i) && !ordered);
            admissionPhase <= ORDER_ADMISSION_IDLE;
            recordError(RxError{qpn:checked.flag.qpn, psn:checked.flag.barrierPsn,
                code:RX_ORDERED_BAD_FLAG});
            failed <= True;
        endrule
        rule admitOrderedFlag(running && !failed && admissionPhase == ORDER_ADMISSION_CHECKED && addressFits
                && checked.qp == fromInteger(i) && ordered && orderedQ[i].notFull);
            admissionPhase <= ORDER_ADMISSION_IDLE;
            orderedQ[i].enq(RxOrderedEntry{orderedSeq:nextOrderedSeq,
                qpn:checked.flag.qpn, barrierPsn:checked.flag.barrierPsn,
                barrierPosition:admissionPosition,
                dmaAddr:truncate(checked.physical), value:checked.flag.value});
            lastBarrier[i] <= admissionPosition;
            lastBarrierValid[i] <= True;
            nextOrderedSeq <= rxOrderedIncrement(nextOrderedSeq);
        endrule
        rule rejectOrderedOverflow(running && !failed && admissionPhase == ORDER_ADMISSION_CHECKED && addressFits
                && checked.qp == fromInteger(i) && ordered && !orderedQ[i].notFull);
            admissionPhase <= ORDER_ADMISSION_IDLE;
            recordError(RxError{qpn:checked.flag.qpn, psn:checked.flag.barrierPsn,
                code:RX_ORDERED_QUEUE_FULL});
            failed <= True;
        endrule

        // 静态 bank 的计数器先加一再寄存；公开 deq 只使用寄存结果。
        rule selectEligibleFlag(running && !failed && !selectedValid
                && !flagOutstanding && selectionCursor == fromInteger(i)
                && orderedQ[i].notEmpty
                && {dmaAckEpoch[i], dmaAck[i]} >= orderedQ[i].first.barrierPosition);
            selectedEntry <= orderedQ[i].first;
            selectedQp <= fromInteger(i);
            selectedNextGrant <= rxOrderedIncrement(grantLimit[i]);
            selectedValid <= True;
            selectionCursor <= fromInteger((i + 1) % valueOf(RxQpCount));
        endrule
        rule skipEmptyQp(running && !failed && !selectedValid
                && !flagOutstanding && selectionCursor == fromInteger(i)
                && !orderedQ[i].notEmpty);
            selectionCursor <= fromInteger((i + 1) % valueOf(RxQpCount));
        endrule
        rule skipBlockedQp(running && !failed && !selectedValid
                && !flagOutstanding && selectionCursor == fromInteger(i)
                && orderedQ[i].notEmpty
                && {dmaAckEpoch[i], dmaAck[i]} < orderedQ[i].first.barrierPosition);
            selectionCursor <= fromInteger((i + 1) % valueOf(RxQpCount));
        endrule
    end

    rule consumeGoodFlagResponse(running && !failed && flagOutstanding
            && flagResponseQ.first.success && flagResponseQ.first.orderedSeq == expectedFlagResponse
            && flagResponseQ.first.epoch == currentEpoch);
        flagResponseQ.deq;
        flagOutstanding <= False;
    endrule
    rule rejectBadFlagResponse(running && !failed && flagOutstanding
            && (!flagResponseQ.first.success || flagResponseQ.first.orderedSeq != expectedFlagResponse
                || flagResponseQ.first.epoch != currentEpoch));
        let response = flagResponseQ.first;
        flagResponseQ.deq;
        recordError(RxError{qpn:selectedEntry.qpn, psn:selectedEntry.barrierPsn,
            code:response.success ? RX_FLAG_DMA_BAD_RESPONSE : RX_FLAG_DMA_FAILED});
        failed <= True;
    endrule
    rule rejectStaleFlagResponse(running && !failed && !flagOutstanding);
        flagResponseQ.deq;
        recordError(RxError{qpn:0, psn:0, code:RX_FLAG_DMA_BAD_RESPONSE});
        failed <= True;
    endrule

    method Action configureEpoch(RxEpoch value) if (!running);
        currentEpoch <= value;
        epochConfigured <= True;
    endmethod
    method Action configure(RxQpIndex index, RxQpConfig cfg) if (!running);
        cfgs[index] <= cfg;
        cfgConfigured[index] <= True;
        dmaAck[index] <= cfg.initialPsn - 1;
        dmaAckEpoch[index] <= 1;
        grantLimit[index] <= rxInitialOrderedGrantLimit;
        lastBarrierValid[index] <= False;
        lastBarrier[index] <= 0;
    endmethod
    method Action start if (!running && epochConfigured);
        running <= True;
    endmethod
    method TxPsn dmaAckPsn(RxQpIndex index) = dmaAck[index];
    method Bool faulted = failed;
    interface retireIn = interface PipeIn;
        method Action enq(RxDmaRetire value) if (running && !failed && retireQ.notFull);
            retireQ.enq(value);
        endmethod
        method Bit#(1) notFull = pack(running && !failed && retireQ.notFull);
    endinterface;
    interface orderedFlagIn = interface PipeIn;
        method Action enq(RxOrderedFlagIngress value) if (running && !failed && ingressQ.notFull);
            ingressQ.enq(value);
        endmethod
        method Bit#(1) notFull = pack(running && !failed && ingressQ.notFull);
    endinterface;
    interface flagRequestOut = interface PipeOut;
        method RxFlagDmaRequest first if (running && !failed && selectedValid && creditQ.notFull);
            return RxFlagDmaRequest{orderedSeq:selectedEntry.orderedSeq, epoch:currentEpoch,
                qpn:selectedEntry.qpn, barrierPsn:selectedEntry.barrierPsn,
                addr:selectedEntry.dmaAddr, value:selectedEntry.value};
        endmethod
        method Action deq if (running && !failed && selectedValid && creditQ.notFull);
            dequeueQp.wset(tuple2(selectedQp, selectedNextGrant));
            creditQ.enq(RxOrderedCredit{qpn:selectedEntry.qpn, orderedGrantLimit:selectedNextGrant});
            expectedFlagResponse <= selectedEntry.orderedSeq;
            flagOutstanding <= True;
            selectedValid <= False;
        endmethod
        method Bit#(1) notEmpty = pack(running && !failed && selectedValid && creditQ.notFull);
    endinterface;
    interface flagResponseIn = toPipeIn(flagResponseQ);
    interface creditOut = toPipeOut(creditQ);
    interface completionOut = toPipeOut(completionQ);
    interface errorOut = toPipeOut(errorQ);
endmodule
endpackage
