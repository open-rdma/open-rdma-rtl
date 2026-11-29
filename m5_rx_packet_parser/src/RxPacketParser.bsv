//这个包 RxPacketParser 是接收路径中的帧解析模块。它从 RxPacketBuffer 拿到已经组装好的完整帧，对帧头做协议解析和合法性校验，识别出数据包、ACK、ECN 事件或错误，然后把结果分发到不同的输出通道。顶层支持 4 条 lane，并把各 lane 的反馈、ECN、错误轮询合并输出。
package RxPacketParser;
import Vector::*;
import FIFOF::*;
import CommonTypes::*;
import TxTypes::*;
import RxTypes::*;

Integer rxParserQueueDepth = 4;
Integer rxParserTopQueueDepth = 8;
Integer rxEthernetHeaderBytes = 14;
Integer rxIpv4HeaderBytes = 20;
Integer rxUdpHeaderBytes = 8;
Integer rxRoceBaseOffset = rxEthernetHeaderBytes + rxIpv4HeaderBytes
    + rxUdpHeaderBytes;
Integer rxQpnWithinBthOffset = 4;
Integer rxPsnWithinBthOffset = 8;
Integer rxDestinationMacOffset = 0;
Integer rxSourceMacOffset = 6;
Integer rxEtherTypeOffset = 12;
Integer rxIpv4VersionOffset = 14;
Integer rxOpOffset = rxRoceBaseOffset;
Integer rxQpnOffset = rxRoceBaseOffset + rxQpnWithinBthOffset;
Integer rxPsnOffset = rxRoceBaseOffset + rxPsnWithinBthOffset;
Integer rxIpEcnOffset = 15;
Integer rxIpTotalLengthOffset = 16;
Integer rxIpFlagsOffset = 20;
Integer rxIpProtocolOffset = 23;
Integer rxIpSourceOffset = 26;
Integer rxIpDestinationOffset = 30;
Integer rxUdpSourcePortOffset = 34;
Integer rxUdpDestinationPortOffset = 36;
Integer rxUdpLengthOffset = 38;
Integer rxUdpChecksumOffset = 40;
Integer rxBthReservedByteOffset = 43;
Integer rxRkeyOffset = 54;
Integer rxAethOffset = 54;
Integer rxRethReservedWordOffset = 44;
Integer rxRethReservedByteOffset = 49;
Integer rxRethReservedTailOffset = 53;
Integer rxRemoteAddressOffset = 58;
Integer rxMessageBytesOffset = 66;
Integer rxFirstHeaderBytes = 70;
Integer rxContinuationHeaderBytes = 54;
Integer rxAckLogicalBytes = 58;
Integer rxMinimumIpv4PacketBytes = 40;
Integer rxMinimumEthernetFrameBytes = 60;
Integer rxMaxLogicalFrameBytes = 4138;
Integer rxMaxWritePayloadBytes = 4084;
Integer rxBitsPerByte = 8;

Bit#(8) rxAckOpcode = 8'h11;
Bit#(8) rxUdpProtocol = 8'd17;
Bit#(8) rxIpv4VersionIhl = 8'h45;
Bit#(16) rxIpv4EtherType = 16'h0800;
Bit#(16) rxIpv4FlagsMask = 16'hbfff;
Bit#(16) rxUdpSourcePort = 16'hc1e8;
Bit#(16) rxUdpDestinationPort = 16'd4791;
Bit#(16) rxUdpZeroChecksum = 0;
Bit#(16) rxRethReservedWord = 16'hffff;
Bit#(32) rxMaxMessageBytes = 32'h01000000;
Bit#(7) rxFirstHeaderLength = fromInteger(rxFirstHeaderBytes);
Bit#(7) rxContinuationHeaderLength = fromInteger(rxContinuationHeaderBytes);
Bit#(17) rxMaxLogicalFrameLength = fromInteger(rxMaxLogicalFrameBytes);
Bit#(17) rxAckLogicalLength = fromInteger(rxAckLogicalBytes);
Bit#(16) rxMinimumIpv4PacketLength = fromInteger(rxMinimumIpv4PacketBytes);
Bit#(13) rxMaxPayloadLength = fromInteger(rxMaxWritePayloadBytes);

// 定义解码结果的种类
typedef enum {
    RX_DECODE_DATA,
    RX_DECODE_DATA_ECN,
    RX_DECODE_ACK,
    RX_DECODE_ACK_ECN,
    RX_DECODE_ERROR
} RxDecodeKind deriving(Bits, Eq, FShow);
// 把一次解码产生的所有可能结果打包在一起。
typedef struct {
    RxDecodeKind kind;
    RxParsedPacket packet;
    RxTxFeedback feedback;
    RxEcnEvent ecn;
    RxBufferRelease releaseEvent;
    RxError error;
} RxDecodeResult deriving(Bits, Eq, FShow);
// 每级仅保存后续需要的候选字段；不反复搬运完整 header 或五类输出。
typedef struct {
    RxParsedPacket packet;
    Bit#(32) aeth;
    Bool envelope;
    Bool validWrite;
    Bool validAck;
} RxDecodeCandidate deriving(Bits, Eq, FShow);

typedef struct {
    RxParsedPacket packet;
    Bit#(32) aeth;
    Bool baseOk;
    Bool messageOk;
    Bool writeOp;
    Bool ackOp;
    Bool paddingZero;
    Bit#(16) ipBytes;
    Bit#(16) udpBytes;
    Bit#(13) frameBytes;
    Bit#(17) logicalBytes;
    Vector#(5, Bit#(17)) pairs;
} RxHeaderStage deriving(Bits, Eq, FShow);

typedef struct {
    RxDecodeCandidate candidate;
    Bit#(18) quad03;
    Bit#(18) quad47;
    Bit#(17) pair89;
} RxGroupStage deriving(Bits, Eq, FShow);

typedef struct {
    RxDecodeCandidate candidate;
    Bit#(20) total;
} RxTotalStage deriving(Bits, Eq, FShow);

typedef struct {
    RxDecodeCandidate candidate;
    Bit#(17) folded;
} RxFoldStage deriving(Bits, Eq, FShow);

// 一个 lane 的帧解码器对外接口
interface RxFrameDecoderIfc;
    method Action configure(RxNetworkConfig cfg);
    interface PipeIn#(RxBufferedFrame) frameIn;
    interface PipeOut#(RxParsedPacket) packetOut;
    interface PipeOut#(RxTxFeedback) feedbackOut;
    interface PipeOut#(RxEcnEvent) ecnOut;
    interface PipeOut#(RxBufferRelease) releaseOut;
    interface PipeOut#(RxError) errorOut;
endinterface

// 浅队列使用有独立握手边界的两项寄存器 FIFO，避免推断小 RAM 的长控制路径。
module mkRxParserQueue#(Integer depth)(FIFOF#(t)) provisos(Bits#(t, width));
    if (depth == 2) begin
        let queue <- mkFIFOF;
        return queue;
    end
    else begin
        FIFOF#(t) front <- mkFIFOF;
        FIFOF#(t) back <- mkRxParserQueue(depth - 2);
        rule advance;
            back.enq(front.first);
            front.deq;
        endrule
        method notFull = front.notFull;
        method notEmpty = back.notEmpty;
        method first = back.first;
        method enq = front.enq;
        method deq = back.deq;
        method Action clear;
            front.clear;
            back.clear;
        endmethod
    end
endmodule

// 单通道解码器模块：保存配置，建立输入帧队列、中间结果队列和各输出队列
module mkRxFrameDecoder(RxFrameDecoderIfc);
    Reg#(RxNetworkConfig) cfg <- mkReg(unpack(0));
    FIFOF#(RxBufferedFrame) inQ <- mkFIFOF;
    FIFOF#(RxHeaderStage) headerQ <- mkFIFOF;
    FIFOF#(RxGroupStage) groupQ <- mkFIFOF;
    FIFOF#(RxTotalStage) totalQ <- mkFIFOF;
    FIFOF#(RxFoldStage) foldQ <- mkFIFOF;
    FIFOF#(RxDecodeResult) resultQ <- mkRxParserQueue(rxParserQueueDepth);
    FIFOF#(RxParsedPacket) packetQ <- mkFIFOF;
    FIFOF#(RxTxFeedback) feedbackQ <- mkRxParserQueue(rxParserQueueDepth);
    FIFOF#(RxEcnEvent) ecnQ <- mkRxParserQueue(rxParserQueueDepth);
    FIFOF#(RxBufferRelease) releaseQ <- mkRxParserQueue(rxParserQueueDepth);
    FIFOF#(RxError) errorQ <- mkRxParserQueue(rxParserQueueDepth);

    // S1：固定切片、网络配置校验和五个独立 17-bit pair sum。
    // 配置只在此处采样，后续流水级不再读取 cfg。
    rule extractHeader;
        let frame = inQ.first;
        let op = rxHeaderByte(frame, rxOpOffset);
        let qpn = rxHeaderBE24(frame, rxQpnOffset);
        let psn = rxHeaderBE24(frame, rxPsnOffset);
        let ecn = rxHeaderByte(frame, rxIpEcnOffset)[1:0];
        Bool first = op == zeroExtend(pack(OP_WRITE_FIRST))
            || op == zeroExtend(pack(OP_WRITE_ONLY));
        Bool last = op == zeroExtend(pack(OP_WRITE_LAST))
            || op == zeroExtend(pack(OP_WRITE_ONLY));
        Bit#(7) headerBytes = first ? rxFirstHeaderLength : rxContinuationHeaderLength;
        Bit#(16) ipBytes = rxHeaderBE16(frame, rxIpTotalLengthOffset);
        Bit#(17) logicalWide = zeroExtend(ipBytes)
            + fromInteger(rxEthernetHeaderBytes);
        Bool paddingZero = True;
        for (Integer i = rxContinuationHeaderBytes;
                i < rxMinimumEthernetFrameBytes; i = i + 1) begin
            Bit#(17) byteOffset = fromInteger(i);
            if (byteOffset >= logicalWide && byteOffset < zeroExtend(frame.bytes)
                    && rxHeaderByte(frame, i) != 0)
                paddingZero = False;
        end
        Bool baseOk = frame.bytes >= fromInteger(rxContinuationHeaderBytes)
            && rxHeaderBE48(frame, rxDestinationMacOffset) == cfg.localMac
            && rxHeaderBE48(frame, rxSourceMacOffset) == cfg.peerMac
            && rxHeaderBE16(frame, rxEtherTypeOffset) == rxIpv4EtherType
            && rxHeaderByte(frame, rxIpv4VersionOffset) == rxIpv4VersionIhl
            && (rxHeaderBE16(frame, rxIpFlagsOffset) & rxIpv4FlagsMask) == 0
            && rxHeaderByte(frame, rxIpProtocolOffset) == rxUdpProtocol
            && rxHeaderBE32(frame, rxIpSourceOffset) == cfg.peerIp
            && rxHeaderBE32(frame, rxIpDestinationOffset) == cfg.localIp
            && rxHeaderBE16(frame, rxUdpSourcePortOffset) == rxUdpSourcePort
            && rxHeaderBE16(frame, rxUdpDestinationPortOffset) == rxUdpDestinationPort
            && rxHeaderBE16(frame, rxUdpChecksumOffset) == rxUdpZeroChecksum
            && rxHeaderByte(frame, rxBthReservedByteOffset) == 0
            && rxHeaderBE16(frame, rxRethReservedWordOffset) == rxRethReservedWord
            && rxHeaderByte(frame, rxRethReservedByteOffset) == 0
            && rxHeaderByte(frame, rxRethReservedTailOffset) == 0;
        Bit#(32) messageBytes = rxHeaderBE32(frame, rxMessageBytesOffset);
        Vector#(5, Bit#(17)) pairs = newVector;
        for (Integer i = 0; i < 5; i = i + 1) begin
            Bit#(16) left = rxHeaderBE16(frame, rxEthernetHeaderBytes + 4 * i);
            Bit#(16) right = rxHeaderBE16(frame, rxEthernetHeaderBytes + 4 * i + 2);
            pairs[i] = zeroExtend(left) + zeroExtend(right);
        end
        let packet = RxParsedPacket{payloadTag:frame.tag,
            lane:frame.tag.lane, qpn:qpn, psn:psn, opcode:op, ecn:ecn,
            payloadStart:headerBytes, payloadBytes:0,
            remoteAddr:first ? rxHeaderBE64(frame, rxRemoteAddressOffset) : 0,
            rkey:first ? rxHeaderBE32(frame, rxRkeyOffset) : 0,
            messageBytes:first ? truncate(messageBytes) : 0,
            first:first, last:last};
        headerQ.enq(RxHeaderStage{packet:packet,
            aeth:rxHeaderBE32(frame, rxAethOffset), baseOk:baseOk,
            messageOk:!first || (messageBytes != 0 && messageBytes <= rxMaxMessageBytes),
            writeOp:first || last || op == zeroExtend(pack(OP_WRITE_MIDDLE)),
            ackOp:op == rxAckOpcode, paddingZero:paddingZero,
            ipBytes:ipBytes, udpBytes:rxHeaderBE16(frame, rxUdpLengthOffset),
            frameBytes:frame.bytes, logicalBytes:logicalWide, pairs:pairs});
        inQ.deq;
    endrule

    // S2：长度算术与分组求和；与最终 checksum fold/classification 隔离。
    rule checkLengths;
        let stage = headerQ.first;
        let packet = stage.packet;
        Bit#(13) logicalBytes = truncate(stage.logicalBytes);
        Bool headerFits = stage.logicalBytes >= zeroExtend(packet.payloadStart);
        Bit#(13) payloadBytes = headerFits
            ? logicalBytes - zeroExtend(packet.payloadStart) : 0;
        packet.payloadBytes = payloadBytes;
        Bool physicalOk = stage.logicalBytes == zeroExtend(stage.frameBytes)
            || (stage.logicalBytes < fromInteger(rxMinimumEthernetFrameBytes)
                && stage.frameBytes == fromInteger(rxMinimumEthernetFrameBytes)
                && stage.paddingZero);
        let candidate = RxDecodeCandidate{packet:packet, aeth:stage.aeth,
            envelope:stage.baseOk && physicalOk
                && stage.ipBytes >= rxMinimumIpv4PacketLength
                && stage.logicalBytes <= rxMaxLogicalFrameLength
                && stage.udpBytes == stage.ipBytes - fromInteger(rxIpv4HeaderBytes),
            validWrite:stage.writeOp && headerFits && payloadBytes != 0
                && payloadBytes <= rxMaxPayloadLength && stage.messageOk,
            validAck:stage.ackOp && stage.logicalBytes == rxAckLogicalLength};
        groupQ.enq(RxGroupStage{candidate:candidate,
            quad03:zeroExtend(stage.pairs[0]) + zeroExtend(stage.pairs[1]),
            quad47:zeroExtend(stage.pairs[2]) + zeroExtend(stage.pairs[3]),
            pair89:stage.pairs[4]});
        headerQ.deq;
    endrule

    rule sumChecksum;
        let stage = groupQ.first;
        totalQ.enq(RxTotalStage{candidate:stage.candidate,
            total:zeroExtend(stage.quad03) + zeroExtend(stage.quad47)
                + zeroExtend(stage.pair89)});
        groupQ.deq;
    endrule

    rule foldChecksum;
        let stage = totalQ.first;
        Bit#(17) folded = zeroExtend(stage.total[15:0])
            + zeroExtend(stage.total[19:16]);
        foldQ.enq(RxFoldStage{candidate:stage.candidate, folded:folded});
        totalQ.deq;
    endrule

    rule classify;
        let stage = foldQ.first;
        let candidate = stage.candidate;
        let packet = candidate.packet;
        Bit#(17) folded = zeroExtend(stage.folded[15:0])
            + zeroExtend(stage.folded[16]);
        Bool envelope = candidate.envelope && folded[15:0] == 16'hffff;
        RxDecodeKind kind = RX_DECODE_ERROR;
        if (envelope && candidate.validAck)
            kind = packet.ecn == 3 ? RX_DECODE_ACK_ECN : RX_DECODE_ACK;
        else if (envelope && candidate.validWrite)
            kind = packet.ecn == 3 ? RX_DECODE_DATA_ECN : RX_DECODE_DATA;
        resultQ.enq(RxDecodeResult{kind:kind, packet:packet,
            feedback:RxTxFeedback{qpn:packet.qpn, psn:packet.psn, aeth:candidate.aeth},
            ecn:RxEcnEvent{lane:packet.lane, qpn:packet.qpn, psn:packet.psn, ecn:packet.ecn},
            releaseEvent:RxBufferRelease{tag:packet.payloadTag},
            error:RxError{qpn:packet.qpn, psn:packet.psn, code:RX_BAD_HEADER}});
        foldQ.deq;
    endrule

    // 根据 resultQ.first.kind 把解码结果分发到不同输出队列
    rule routeData(resultQ.first.kind == RX_DECODE_DATA);
        packetQ.enq(resultQ.first.packet);
        resultQ.deq;
    endrule
    rule routeDataEcn(resultQ.first.kind == RX_DECODE_DATA_ECN);
        packetQ.enq(resultQ.first.packet);
        ecnQ.enq(resultQ.first.ecn);
        resultQ.deq;
    endrule
    rule routeAck(resultQ.first.kind == RX_DECODE_ACK);
        feedbackQ.enq(resultQ.first.feedback);
        releaseQ.enq(resultQ.first.releaseEvent);
        resultQ.deq;
    endrule
    rule routeAckEcn(resultQ.first.kind == RX_DECODE_ACK_ECN);
        feedbackQ.enq(resultQ.first.feedback);
        ecnQ.enq(resultQ.first.ecn);
        releaseQ.enq(resultQ.first.releaseEvent);
        resultQ.deq;
    endrule
    rule routeError(resultQ.first.kind == RX_DECODE_ERROR);
        errorQ.enq(resultQ.first.error);
        releaseQ.enq(resultQ.first.releaseEvent);
        resultQ.deq;
    endrule
    
    // 提供配置方法，并把内部队列包装成接口
    method Action configure(RxNetworkConfig value);
        cfg <= value;
    endmethod
    interface frameIn = toPipeIn(inQ);
    interface packetOut = toPipeOut(packetQ);
    interface feedbackOut = toPipeOut(feedbackQ);
    interface ecnOut = toPipeOut(ecnQ);
    interface releaseOut = toPipeOut(releaseQ);
    interface errorOut = toPipeOut(errorQ);
endmodule

// 四通道解析器封装
interface RxPacketParserIfc;
    method Action configure(RxNetworkConfig cfg);
    interface Vector#(RxLaneCount, PipeIn#(RxBufferedFrame)) frames;
    interface Vector#(RxLaneCount, PipeOut#(RxParsedPacket)) packets;
    interface PipeOut#(RxTxFeedback) feedbackOut;
    interface PipeOut#(RxEcnEvent) ecnOut;
    interface Vector#(RxLaneCount, PipeOut#(RxBufferRelease)) releases;
    interface PipeOut#(RxError) errorOut;
endinterface

// 顶层封装
module mkRxPacketParser(RxPacketParserIfc);
    Vector#(RxLaneCount, RxFrameDecoderIfc) decoders <- replicateM(mkRxFrameDecoder); // 实例化四个解码器
    // 建立顶层反馈、ECN、错误队列，以及轮询游标
    FIFOF#(RxTxFeedback) feedbackQ <- mkRxParserQueue(rxParserTopQueueDepth);
    FIFOF#(RxEcnEvent) ecnQ <- mkRxParserQueue(rxParserTopQueueDepth);
    FIFOF#(RxError) errorQ <- mkRxParserQueue(rxParserTopQueueDepth);
    Reg#(RxLaneId) feedbackCursor <- mkReg(0);
    Reg#(RxLaneId) ecnCursor <- mkReg(0);
    Reg#(RxLaneId) errorCursor <- mkReg(0);

    // 检查各 lane 对应输出队列是否非空，返回 4 位掩码
    function Bit#(RxLaneCount) feedbackReadyMask();
        Bit#(RxLaneCount) ready = 0;
        for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
            ready[i] = decoders[i].feedbackOut.notEmpty;
        return ready;
    endfunction
    function Bit#(RxLaneCount) ecnReadyMask();
        Bit#(RxLaneCount) ready = 0;
        for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
            ready[i] = decoders[i].ecnOut.notEmpty;
        return ready;
    endfunction
    function Bit#(RxLaneCount) errorReadyMask();
        Bit#(RxLaneCount) ready = 0;
        for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
            ready[i] = decoders[i].errorOut.notEmpty;
        return ready;
    endfunction

    // 根据就绪掩码和当前游标，选择一个要服务的 lane
    let selectedFeedback = rxPickReadyLane(feedbackReadyMask(), feedbackCursor);
    let selectedEcn = rxPickReadyLane(ecnReadyMask(), ecnCursor);
    let selectedError = rxPickReadyLane(errorReadyMask(), errorCursor);
    // 当某个 lane 被选中时，把它的反馈、ECN 或错误搬到顶层队列，并更新游标
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        rule mergeFeedbackLane(isValid(selectedFeedback)
                && fromMaybe(0, selectedFeedback) == fromInteger(i));
            feedbackQ.enq(decoders[i].feedbackOut.first);
            decoders[i].feedbackOut.deq;
            feedbackCursor <= fromInteger((i + 1) % valueOf(RxLaneCount));
        endrule
        rule mergeEcnLane(isValid(selectedEcn)
                && fromMaybe(0, selectedEcn) == fromInteger(i));
            ecnQ.enq(decoders[i].ecnOut.first);
            decoders[i].ecnOut.deq;
            ecnCursor <= fromInteger((i + 1) % valueOf(RxLaneCount));
        endrule
        rule mergeErrorLane(isValid(selectedError)
                && fromMaybe(0, selectedError) == fromInteger(i));
            errorQ.enq(decoders[i].errorOut.first);
            decoders[i].errorOut.deq;
            errorCursor <= fromInteger((i + 1) % valueOf(RxLaneCount));
        endrule
    end

    // 把各 lane 的输入帧、输出数据包、释放请求直接透传到顶层向量接口
    Vector#(RxLaneCount, PipeIn#(RxBufferedFrame)) frameInputs;
    Vector#(RxLaneCount, PipeOut#(RxParsedPacket)) packetOutputs;
    Vector#(RxLaneCount, PipeOut#(RxBufferRelease)) releaseOutputs;
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        frameInputs[i] = decoders[i].frameIn;
        packetOutputs[i] = decoders[i].packetOut;
        releaseOutputs[i] = decoders[i].releaseOut;
    end

    // 把配置广播给 4 个解码器，并绑定顶层接口
    method Action configure(RxNetworkConfig value);
        for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1)
            decoders[i].configure(value);
    endmethod
    interface frames = frameInputs;
    interface packets = packetOutputs;
    interface feedbackOut = toPipeOut(feedbackQ);
    interface ecnOut = toPipeOut(ecnQ);
    interface releases = releaseOutputs;
    interface errorOut = toPipeOut(errorQ);
endmodule
endpackage
