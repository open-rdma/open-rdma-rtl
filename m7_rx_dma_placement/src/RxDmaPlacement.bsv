// 这个包 RxDmaPlacement 是接收路径中的DMA 放置模块。它位于 RxRqBitmapManager 之后，负责把已经允许的包（RxAdmittedPacket）转换成 DMA 写请求和负载 beat，从 RxPacketBuffer 读取 payload，等待 DMA 完成，然后产生退休信号 RxDmaRetire，并释放缓冲区。顶层支持 4 条 lane 并行处理，但退休按 globalSeq 全局有序。
package RxDmaPlacement;
import Vector::*;
import FIFOF::*;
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
    FIFOF#(RxAdmittedPacket) admittedQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    FIFOF#(RxDmaWriteRequest) requestQ <- mkFIFOF;
    FIFOF#(RxDmaPayloadBeat) payloadQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    FIFOF#(RxDmaCompletion) completionQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    FIFOF#(RxPayloadReadRequest) readRequestQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    FIFOF#(RxPayloadReadResponse) readResponseQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    FIFOF#(RxBufferRelease) releaseQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    FIFOF#(RxDmaRetire) completedQ <- mkSizedFIFOF(rxDmaLaneQueueDepth);
    FIFOF#(RxError) errorQ <- mkSizedFIFOF(rxDmaErrorQueueDepth);

    Reg#(Bool) failed <- mkReg(False);
    Reg#(Bool) epochConfigured <- mkReg(False);
    Reg#(RxEpoch) currentEpoch <- mkReg(0);
    Reg#(Bool) active <- mkReg(False);
    Reg#(Bool) descriptorSent <- mkReg(False);
    Reg#(Bool) descriptorAccepted <- mkReg(False);
    Reg#(Bool) payloadAccepted <- mkReg(False);
    Reg#(Bool) payloadDone <- mkReg(False);
    Reg#(Bool) completionPending <- mkReg(False);
    Reg#(Bit#(4)) completionSeqMatches <- mkRegU;
    Reg#(Bool) completionMetaMatches <- mkRegU;
    Reg#(Bool) completionSuccess <- mkRegU;
    Reg#(RxAdmittedPacket) current <- mkReg(unpack(0));
    Reg#(Bit#(13)) payloadOffset <- mkReg(0);
    Reg#(Bool) readsIssued <- mkReg(False);
    // Eight metadata credits bound outstanding memory requests. Ordinary
    // FIFOs isolate ready paths; every pipeline token stalls atomically.
    FIFOF#(RxDmaReadToken) readTokens <- mkSizedFIFOF(8);
    FIFOF#(RxDmaAlignedToken) checkedReads <- mkFIFOF;
    FIFOF#(RxDmaAlignedToken) alignedReads <- mkFIFOF;

    // 开始处理新包：当空闲且 epoch 已配置时，从 admittedQ 取出一个包开始处理。
    rule beginPacket(!failed && epochConfigured && !active);
        let packet = admittedQ.first;
        admittedQ.deq;
        if (packet.lane != lane) begin
            errorQ.enq(RxError{qpn:packet.qpn, psn:packet.psn,
                code:RX_DMA_BAD_PAYLOAD});
            releaseQ.enq(RxBufferRelease{tag:packet.payloadTag});
            failed <= True;
        end
        else begin
            current <= packet;
            payloadOffset <= 0;
            descriptorSent <= False;
            descriptorAccepted <= False;
            payloadAccepted <= False;
            readsIssued <= False;
            payloadDone <= False;
            active <= True;
        end
    endrule

    // 向 DMA 发送写请求描述符。
    rule sendDescriptor(!failed && active && !descriptorSent);
        requestQ.enq(RxDmaWriteRequest{globalSeq:current.globalSeq,
            epoch:currentEpoch, lane:lane, qpn:current.qpn, psn:current.psn,
            addr:current.dmaAddr, bytes:current.payloadBytes});
        descriptorSent <= True;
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

    rule consumePayloadRead(!failed && active && checkedReads.first.valid);
        alignedReads.enq(checkedReads.first);
        checkedReads.deq;
    endrule
    rule rejectBadPayloadRead(!failed && active && !checkedReads.first.valid);
        checkedReads.deq;
        errorQ.enq(RxError{qpn:current.qpn, psn:current.psn, code:RX_DMA_BAD_PAYLOAD});
        releaseQ.enq(RxBufferRelease{tag:current.payloadTag});
        active <= False;
        failed <= True;
    endrule

    (* descending_urgency = "rejectUnexpectedCompletion, rejectUnexpectedRead, rejectBadPayloadRead, captureCompletion, beginPacket, emitAlignedPayload" *)
    rule emitAlignedPayload(!failed && active);
        let token = alignedReads.first;
        Bit#(6) shift = {token.alignment, 3'b0};
        payloadQ.enq(RxDmaPayloadBeat{globalSeq:current.globalSeq, epoch:currentEpoch,
            data:truncate(token.window >> shift), be:token.mask, sop:token.sop, eop:token.eop});
        alignedReads.deq;
        if (token.eop == 1) payloadDone <= True;
    endrule

    // Preserve the complete identity check, but register its small parallel
    // comparisons before retire/error arbitration. Current/epoch stay stable
    // while this transaction is active, including output backpressure.
    rule captureCompletion(!failed && active && payloadDone && payloadAccepted
            && !completionPending);
        let completion = completionQ.first;
        completionQ.deq;
        Vector#(4, Bit#(16)) received = unpack(completion.globalSeq);
        Vector#(4, Bit#(16)) expected = unpack(current.globalSeq);
        Bit#(4) sequenceMatches = 0;
        for (Integer i = 0; i < 4; i = i + 1)
            sequenceMatches[i] = pack(received[i] == expected[i]);
        completionSeqMatches <= sequenceMatches;
        completionMetaMatches <= completion.epoch == currentEpoch && completion.lane == lane;
        completionSuccess <= completion.success;
        completionPending <= True;
    endrule

    rule finishPacket(!failed && active && payloadDone && payloadAccepted && completionPending);
        Bool identityOk = completionSeqMatches == '1 && completionMetaMatches;
        if (!identityOk || !completionSuccess) begin
            errorQ.enq(RxError{qpn:current.qpn, psn:current.psn,
                code:identityOk ? RX_DMA_FAILED : RX_DMA_BAD_COMPLETION});
            failed <= True;
        end
        else begin
            completedQ.enq(RxDmaRetire{globalSeq:current.globalSeq,
                qp:current.qp, qpn:current.qpn, psn:current.psn, success:True,
                ackValid:current.ackValid,
                ackPsnAfterMerge:current.ackPsnAfterMerge,
                messageComplete:current.messageComplete,
                messageLastPsn:current.messageLastPsn,
                messageBytes:current.messageBytes});
        end
        releaseQ.enq(RxBufferRelease{tag:current.payloadTag});
        completionPending <= False;
        active <= False;
        payloadDone <= False;
    endrule

    // 处理意外的完成消息，即在没有活动包或负载未完成时收到的完成消息。
    rule rejectUnexpectedCompletion(!failed && completionQ.notEmpty
            && (!active || !payloadDone));
        let completion = completionQ.first;
        completionQ.deq;
        errorQ.enq(RxError{qpn:active ? current.qpn : 0,
            psn:active ? current.psn : 0, code:RX_DMA_BAD_COMPLETION});
        if (active)
            releaseQ.enq(RxBufferRelease{tag:current.payloadTag});
        active <= False;
        failed <= True;
    endrule

    // 处理意外的读响应，即在没有活动包或不在等待读响应时收到的读响应。
    rule rejectUnexpectedRead(!failed && readResponseQ.notEmpty && !readTokens.notEmpty);
        readResponseQ.deq;
        errorQ.enq(RxError{qpn:active ? current.qpn : 0,
            psn:active ? current.psn : 0, code:RX_DMA_BAD_PAYLOAD});
        if (active)
            releaseQ.enq(RxBufferRelease{tag:current.payloadTag});
        active <= False;
        failed <= True;
    endrule

    // 配置 epoch，仅在非活跃时允许。
    method Action configureEpoch(RxEpoch value) if (!active);
        currentEpoch <= value;
        if (!epochConfigured)
            epochConfigured <= True;
    endmethod
    // 自定义 admittedIn，只有不失败、epoch 已配置、队列不满时才允许入队。
    interface admittedIn = interface PipeIn;
        method Action enq(RxAdmittedPacket packet)
                if (!failed && epochConfigured && admittedQ.notFull);
            admittedQ.enq(packet);
        endmethod
        method Bit#(1) notFull = pack(!failed && epochConfigured
            && admittedQ.notFull);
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
    // 自定义 payloadOut，出队时若 eop=1 则置 payloadAccepted。
    interface payloadOut = interface PipeOut;
        method RxDmaPayloadBeat first if (payloadQ.notEmpty);
            return payloadQ.first;
        endmethod
        method Action deq if (payloadQ.notEmpty);
            if (payloadQ.first.eop == 1)
                payloadAccepted <= True;
            payloadQ.deq;
        endmethod
        method Bit#(1) notEmpty = pack(payloadQ.notEmpty);
    endinterface;
    interface completionIn = toPipeIn(completionQ);
    interface readRequestOut = interface PipeOut;
        method RxPayloadReadRequest first if (!failed && readRequestQ.notEmpty);
            return readRequestQ.first;
        endmethod
        method Action deq if (!failed && readRequestQ.notEmpty);
            readRequestQ.deq;
        endmethod
        method Bit#(1) notEmpty = pack(!failed && readRequestQ.notEmpty);
    endinterface;
    interface readResponseIn = toPipeIn(readResponseQ);
    interface releaseOut = toPipeOut(releaseQ);
    interface completedOut = toPipeOut(completedQ);
    interface errorOut = toPipeOut(errorQ);
    method Bool faulted = failed;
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
    Reg#(Bool) retirePending <- mkReg(False);
    Reg#(RxDmaRetire) retireValue <- mkRegU;

    // 故障聚合：任意 lane 故障则 anyFault 为真。
    Bool anyFault = False;
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
        anyFault = anyFault || lanes[i].faulted;

    // Compare/select, capture/dequeue and FIFO commit are separate stages.
    // The lane FIFO head cannot change between selection and capture: these
    // rules are its only consumer. Faults freeze either in-flight stage.
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        rule selectCompletedLane(!anyFault && !retireSelected && !retirePending
                && lanes[i].completedOut.notEmpty == 1
                && lanes[i].completedOut.first.globalSeq == head);
            retireLane <= fromInteger(i);
            retireSelected <= True;
        endrule
        rule captureCompletedLane(!anyFault && retireSelected && !retirePending
                && retireLane == fromInteger(i));
            retireValue <= lanes[i].completedOut.first;
            lanes[i].completedOut.deq;
            retireSelected <= False;
            retirePending <= True;
        endrule
    end
    rule commitRetire(!anyFault && retirePending);
        retireQ.enq(retireValue);
        head <= head + 1;
        retirePending <= False;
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
