// MrcTxScheduler: M3 packet-level four-channel scheduler and encapsulator.

package MrcTxScheduler;

import Assert :: *;
import BRAMCore :: *;
import ConfigReg :: *;
import Connectable :: *;
import FIFOF :: *;
import MrcFifos :: *;
import SpecialFIFOs :: *;
import RWire :: *;
import Vector :: *;

import CommonTypes :: *;
import EvPathManager :: *;
import MrcHeaders :: *;
import MrcTxTypes :: *;
import TxTypes :: *;

// Payload data lives in a per-channel BRAM. Ready queues carry metadata only.
typedef struct {
    PacketDescriptor descriptor;
    MacIpConfig      portConfig;
    MrcResolvedPath  path;
    Bit#(1)          slot;
    Bit#(6)          beatCount;
} BufferedPacket deriving(Bits, Eq, FShow);

typedef struct {
    PacketDescriptor descriptor;
    MacIpConfig portConfig;
    MrcResolvedPath path;
    Bit#(2) channel;
    Bit#(1) slot;
    Bit#(4) sourceMask;
} AdmittedPacket deriving(Bits, Eq, FShow);

typedef struct {
    MacIpConfig portConfig;
    MrcResolvedPath path;
    Bit#(2) channel;
    Bit#(1) slot;
} AdmissionContext deriving(Bits, Eq, FShow);

// ---------------------------------------------------------------------------
// Per-channel encapsulator and 1024-to-256 gearbox
// ---------------------------------------------------------------------------

typedef enum { E_IDLE = 1, E_PREFETCH = 2, E_HEADER = 4, E_PAYLOAD = 8, E_TRAILER = 16 } EncoderState
    deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(6) address;
    Bit#(1024) data;
} PayloadWrite deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(512) window;
    Bit#(5) offset;
    Bit#(6) outputOffset;
    HeaderWord header;
    Bit#(6) payloadTake;
    Bit#(6) padTake;
    EthPacket word;
} FrameAssembly deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(256) payload;
    Bit#(6) outputOffset;
    HeaderWord header;
    Bit#(6) payloadTake;
    Bit#(6) padTake;
    EthPacket word;
} FramePlacement deriving(Bits, Eq, FShow);

interface ChannelEncapsulatorIfc;
    interface PipeIn#(BufferedPacket) packetIn;
    interface PipeOut#(EthPacket) frameOut;
    interface PipeOut#(TxEgressEvent) egressOut;
    method Action writePayload(
        Bit#(1) slot, Bit#(5) beatIndex, Bit#(1024) data);
    method Bit#(1) packetCompleted;
endinterface

module mkChannelEncapsulator#(Bit#(2) channel)(ChannelEncapsulatorIfc);
    // Port A stores ingress beats while port B independently serves this channel.
    BRAM_DUAL_PORT#(Bit#(6), Bit#(1024)) payloadMem <- mkBRAMCore2(64, False);
    FIFOF#(BufferedPacket) packetQ <- mkMrcFIFOF(2);
    FIFOF#(EthPacket) frameQ <- mkMrcFIFOF(2);
    FIFOF#(TxEgressEvent) egressQ <- mkMrcFIFOF(2);
    FIFOF#(PayloadWrite) payloadWrites <- mkMrcFIFOF(2);
    FIFOF#(FrameAssembly) assemblyQ <- mkMrcFIFOF(2);
    FIFOF#(FramePlacement) placementQ <- mkMrcFIFOF(2);
    Reg#(Bit#(6)) readAddress <- mkReg(0);
    Reg#(Bool) readRequested <- mkReg(False);
    Reg#(Bool) readReady <- mkReg(False);
    Reg#(Bit#(6)) readyReadAddress <- mkReg(0);
    Reg#(PayloadWrite) stagedWrite <- mkRegU;
    Reg#(Bool) writeValid <- mkReg(False);
    Wire#(Bool) writeCaptured <- mkDWire(False);

    Reg#(EncoderState) state <- mkReg(E_IDLE);
    Reg#(BufferedPacket) current <- mkRegU;
    Reg#(Vector#(4, HeaderWord)) headerWords <- mkRegU;
    Reg#(Bit#(3)) headerCount <- mkReg(0);
    Reg#(Bit#(3)) headerIndex <- mkReg(0);
    Reg#(Bool) headerIsLast <- mkReg(False);
    Reg#(Bool) eventPrepared <- mkReg(False);
    Reg#(Bit#(6)) lastHeaderBytes <- mkReg(0);
    Reg#(Bit#(2)) padRemaining <- mkReg(0);
    Reg#(Bit#(13)) payloadRemaining <- mkReg(0);
    Reg#(Bit#(1024)) currentBeat <- mkRegU;
    // capture 写 port 0、emit 读 port 1：emit 可以在同一拍看到新捕获的 beat，
    // 避免 BRAM 预取与帧发射之间的写后读气泡。emit 仅在需要跨 beat 时读取，
    // 此时 next beat 已在上一拍之前稳定，不会重复消费同一 beat。
    Array#(Reg#(Bit#(1024))) nextBeat <- mkCReg(2, 0);
    Reg#(Bit#(5)) currentBeatIndex <- mkReg(0);
    Reg#(Bit#(7)) intraBeatOffset <- mkReg(0);
    Array#(Reg#(Bool)) nextBeatValid <- mkCReg(2, False);
    Reg#(Bool) readPending <- mkReg(False);
    Wire#(Bool) completedPulse <- mkDWire(False);
    // Egress events are produced when an EOF word is handed to `frameQ` but
    // become visible only once that word has been dequeued, so the event means
    // "this frame left the buffer" rather than "this frame was assembled".
    //
    // The release is tracked as released-vs-taken rather than emitted-vs-taken:
    // a single emitted/taken pair would let the consumer dequeue the EOF word
    // before the scheduler picks the event up, cancel the credit, and strand
    // the event in `egressQ` forever. Both counters advance only on their own
    // side of the handshake, so `releasedEofs != eofsTaken` is exactly "a
    // released event is waiting".
    Reg#(Bit#(3)) releasedEofs <- mkReg(0);
    Reg#(Bit#(3)) eofsTaken <- mkReg(0);
    Bit#(1) egressReady = pack(releasedEofs != eofsTaken);

    Bit#(5) stateBits = pack(state);
    Bool idle = stateBits[0] == 1;
    Bool prefetch = stateBits[1] == 1;
    Bool headerPhase = stateBits[2] == 1;
    Bool payloadPhase = stateBits[3] == 1;
    Bool trailer = stateBits[4] == 1;

    rule capturePayloadWrite;
        stagedWrite <= payloadWrites.first;
        payloadWrites.deq;
        writeCaptured <= True;
    endrule
    rule trackPayloadWrite;
        writeValid <= writeCaptured;
    endrule
    // Header data is valid before the prefetched payload can be emitted. Its
    // registers update continuously, without a wide FSM-controlled enable.
    rule computeCurrentHeader;
        let header = computeTxHeader(current.descriptor, current.portConfig, current.path);
        headerWords <= header.words;
    endrule

    rule commitPayloadWrite (writeValid);
        payloadMem.a.put(True, stagedWrite.address, stagedWrite.data);
    endrule

    rule stagePayloadRead (readRequested);
        readyReadAddress <= readAddress;
        readReady <= True;
        readRequested <= False;
    endrule
    rule issuePayloadRead (readReady);
        payloadMem.b.put(False, readyReadAddress, 0);
        readReady <= False;
        readPending <= True;
    endrule

    rule extractPayload;
        let item = assemblyQ.first;
        assemblyQ.deq;
        Bit#(9) shift = zeroExtend(item.offset) << 3;
        placementQ.enq(FramePlacement {
            payload: truncate(item.window >> shift),
            outputOffset: item.outputOffset,
            header: item.header,
            payloadTake: item.payloadTake,
            padTake: item.padTake,
            word: item.word
        });
    endrule

    rule placePayload;
        let item = placementQ.first;
        placementQ.deq;
        let word = item.word;
        Bit#(9) shift = zeroExtend(item.outputOffset) << 3;
        word.data = item.header.data | (item.payload << shift);
        word.be = item.header.be |
            (byteMask32(item.payloadTake) << item.outputOffset) |
            (byteMask32(item.padTake) << (item.outputOffset + item.payloadTake));
        frameQ.enq(word);
    endrule

    rule loadPacket (idle && packetQ.notEmpty);
        let packet = packetQ.first;
        let header = computeTxHeader(
            packet.descriptor, packet.portConfig, packet.path);
        Bool isMrc = packet.descriptor.wireProfile ==
            WIRE_MRC_IPV4_ECMP_NO_ICRC;
        dynamicAssert(header.lastWordBytes == 6 || header.lastWordBytes == 10 ||
                header.lastWordBytes == 22, "M3 unsupported header tail layout");
        dynamicAssert(packet.descriptor.payloadLength != 0,
            "M3 zero-payload packets are not implemented");
        dynamicAssert(packet.beatCount != 0,
            "M3 buffered packet has no payload beats");
        dynamicAssert(!isMrc || packet.descriptor.mrcMsnValid == 1,
            "M3 MRC packet has no valid MSN");
        dynamicAssert(!isMrc ||
                packet.descriptor.opcode == OP_MRC_WRITE_FIRST ||
                packet.descriptor.opcode == OP_MRC_WRITE_MIDDLE ||
                packet.descriptor.opcode == OP_MRC_WRITE_LAST ||
                packet.descriptor.opcode == OP_MRC_WRITE_ONLY,
            "M3 unsupported MRC data opcode");
        packetQ.deq;
        current <= packet;
        eventPrepared <= False;
        headerCount <= header.count;
        headerIndex <= 0;
        headerIsLast <= header.count == 1;
        lastHeaderBytes <= header.lastWordBytes;
        padRemaining <= header.padBytes;
        payloadRemaining <= packet.descriptor.payloadLength;
        currentBeatIndex <= 0;
        intraBeatOffset <= 0;
        nextBeatValid[1] <= False;
        readAddress <= { packet.slot, 5'd0 };
        readRequested <= True;
        state <= E_PREFETCH;
    endrule

    rule prepareEgress (!idle && !eventPrepared);
        egressQ.enq(TxEgressEvent {
            requestId: current.descriptor.requestId,
            qpn: current.descriptor.qpn,
            psn: current.descriptor.psn,
            packetIndex: current.descriptor.packetIndex,
            channel: channel,
            trafficClass: current.descriptor.trafficClass,
            evValid: pack(current.descriptor.wireProfile ==
                WIRE_MRC_IPV4_ECMP_NO_ICRC),
            profileId: current.path.profileId,
            evIndex: current.path.entryIndex,
            evGeneration: current.path.generation,
            entropy: current.path.entropy
        });
        eventPrepared <= True;
    endrule

    rule captureFirstBeat (prefetch && readPending);
        currentBeat <= payloadMem.b.read;
        readPending <= False;
        state <= E_HEADER;
    endrule

    rule requestNextBeat (!idle && !prefetch &&
                          !trailer && payloadRemaining != 0 &&
                          !readPending && !readRequested && !readReady && !nextBeatValid[1] &&
                          zeroExtend(currentBeatIndex) + 1 < current.beatCount);
        Bit#(5) requestedIndex = currentBeatIndex + 1;
        readAddress <= { current.slot, requestedIndex };
        readRequested <= True;
    endrule

    rule captureNextBeat (!idle && !prefetch &&
                          !trailer && readPending);
        nextBeat[0] <= payloadMem.b.read;
        nextBeatValid[0] <= True;
        readPending <= False;
    endrule

    Bool lastHeader = headerPhase && headerIsLast;
    Bit#(6) payloadSlots = lastHeader ? 6'd32 - lastHeaderBytes :
        payloadPhase ? 6'd32 : 0;
    Bit#(6) maximumPayloadTake = payloadSlots;
    Bit#(6) payloadTake = payloadRemaining < zeroExtend(maximumPayloadTake)
        ? truncate(payloadRemaining) : maximumPayloadTake;
    Bit#(8) offsetAfterTake = zeroExtend(intraBeatOffset) +
        zeroExtend(payloadTake);
    Bool payloadEnd = payloadRemaining != 0 &&
        payloadRemaining <= zeroExtend(payloadSlots);
    // Only the final header word leaves room for payload behind the header
    // bytes; earlier header words shift the payload window entirely out.
    Bit#(6) outputOffset = headerPhase
        ? (lastHeader ? lastHeaderBytes : 6'd32) : 0;
    Bit#(6) availableForPad = 6'd32 - outputOffset - payloadTake;
    Bit#(6) maximumPadTake = (payloadEnd || trailer)
        ? availableForPad : 0;
    Bit#(6) extendedPadRemaining = zeroExtend(padRemaining);
    Bit#(6) padTake = extendedPadRemaining < maximumPadTake
        ? extendedPadRemaining : maximumPadTake;
    Bool frameEnd = (payloadEnd || trailer) &&
        extendedPadRemaining <= availableForPad;
    Bit#(8) beatSpace = 8'd128 - zeroExtend(intraBeatOffset);
    Bool needsNextBeat = payloadRemaining > zeroExtend(beatSpace) &&
        zeroExtend(payloadSlots) >= beatSpace;

    rule emitFrameWord (!idle && !prefetch && eventPrepared &&
                        assemblyQ.notFull && (!needsNextBeat || nextBeatValid[1]));
        HeaderWord header = headerPhase
            ? headerWords[headerIndex] : unpack(0);
        Bit#(256) nextLane = nextBeatValid[1] ? nextBeat[1][255:0] : 0;
        Bit#(512) laneWindow = case (intraBeatOffset[6:5])
            2'd0: currentBeat[511:0];
            2'd1: currentBeat[767:256];
            2'd2: currentBeat[1023:512];
            default: { nextLane, currentBeat[1023:768] };
        endcase;
        Bool frameStart = headerPhase && headerIndex == 0;
        let descriptor = current.descriptor;

        assemblyQ.enq(FrameAssembly {
            window: laneWindow,
            offset: intraBeatOffset[4:0],
            outputOffset: outputOffset,
            header: header,
            payloadTake: payloadTake,
            padTake: padTake,
            word: EthPacket {
            data: 0,
            be: 0,
            sof: pack(frameStart),
            eof: pack(frameEnd),
            requestId: descriptor.requestId,
            qpn: descriptor.qpn,
            destQpn: descriptor.destQpn,
            psn: descriptor.psn,
            isFirst: descriptor.isFirst,
            isLast: descriptor.isLast,
            trafficClass: descriptor.trafficClass
        }});

        if (frameEnd) begin

            // Release the payload slot only when the pipelined frame leaves.
            nextBeatValid[1] <= False;
            padRemaining <= 0;
            state <= E_IDLE;
        end else begin
            if (payloadTake != 0) begin
                Bit#(13) afterHeader = case (lastHeaderBytes)
                    6: payloadRemaining - 13'd26;
                    10: payloadRemaining - 13'd22;
                    default: payloadRemaining - 13'd10;
                endcase;
                Bit#(13) afterPayload = payloadRemaining - 13'd32;
                payloadRemaining <= payloadEnd ? 0 :
                    (headerPhase ? afterHeader : afterPayload);
                if (offsetAfterTake >= 8'd128) begin
                    currentBeat <= nextBeat[1];
                    currentBeatIndex <= currentBeatIndex + 1;
                    intraBeatOffset <= truncate(offsetAfterTake - 8'd128);
                    nextBeatValid[1] <= False;
                end else begin
                    intraBeatOffset <= truncate(offsetAfterTake);
                end
            end
            if (padTake != 0)
                padRemaining <= truncate(extendedPadRemaining - padTake);

            if (headerPhase) begin
                if (lastHeader) begin
                    if (payloadEnd)
                        state <= E_TRAILER;
                    else
                        state <= E_PAYLOAD;
                end else begin
                    headerIndex <= headerIndex + 1;
                    headerIsLast <= headerIndex + 2 == headerCount;
                end
            end else if (payloadPhase && payloadEnd) begin
                state <= E_TRAILER;
            end
        end
    endrule

    interface packetIn = toPipeIn(packetQ);
    interface PipeOut frameOut;
        method EthPacket first if (frameQ.notEmpty);
            return frameQ.first;
        endmethod
        method Action deq if (frameQ.notEmpty);
            let word = frameQ.first;
            frameQ.deq;
            if (word.eof == 1) begin
                releasedEofs <= releasedEofs + 1;
                completedPulse <= True;
            end
        endmethod
        method Bit#(1) notEmpty = pack(frameQ.notEmpty);
    endinterface
    interface PipeOut egressOut;
        method TxEgressEvent first if (egressQ.notEmpty);
            return egressQ.first;
        endmethod
        method Action deq if (egressQ.notEmpty && egressReady == 1);
            egressQ.deq;
            eofsTaken <= eofsTaken + 1;
        endmethod
        method Bit#(1) notEmpty =
            pack(egressQ.notEmpty && egressReady == 1);
    endinterface
    method Action writePayload(
        Bit#(1) slot, Bit#(5) beatIndex, Bit#(1024) data);
        payloadWrites.enq(PayloadWrite {
            address: { slot, beatIndex }, data: data
        });
    endmethod
    method Bit#(1) packetCompleted = pack(completedPulse);
endmodule


// ---------------------------------------------------------------------------
// Four-channel scheduler
// ---------------------------------------------------------------------------

function Bit#(2) chooseChannel(Bit#(2) start, Bit#(4) eligible);
    Bit#(2) selected = 0;
    case (start)
        2'd0: selected = eligible[0] == 1 ? 0 :
                         eligible[1] == 1 ? 1 :
                         eligible[2] == 1 ? 2 : 3;
        2'd1: selected = eligible[1] == 1 ? 1 :
                         eligible[2] == 1 ? 2 :
                         eligible[3] == 1 ? 3 : 0;
        2'd2: selected = eligible[2] == 1 ? 2 :
                         eligible[3] == 1 ? 3 :
                         eligible[0] == 1 ? 0 : 1;
        default: selected = eligible[3] == 1 ? 3 :
                            eligible[0] == 1 ? 0 :
                            eligible[1] == 1 ? 1 : 2;
    endcase
    return selected;
endfunction

function Bool packetDescriptorIsWellFormed(PacketDescriptor descriptor);
    Bool firstMatches = descriptor.isFirst == pack(descriptor.packetIndex == 0);
    Bool lastMatches = descriptor.packetCount != 0 &&
        descriptor.packetIndex < descriptor.packetCount &&
        descriptor.isLast == pack(
            descriptor.packetIndex + 1 == descriptor.packetCount);
    Bool opcodeMatches = isSupportedWireProfile(descriptor.wireProfile) &&
        descriptor.opcode == packetOpcodeForProfile(
            descriptor.wireProfile, descriptor.isFirst, descriptor.isLast);
    Bit#(13) payloadLimit = packetPayloadLimitForProfile(
        descriptor.wireProfile, descriptor.pmtu, descriptor.isFirst);
    Bool payloadMatches = descriptor.payloadLength != 0 &&
        descriptor.payloadLength <= payloadLimit &&
        (descriptor.isLast == 1 || descriptor.payloadLength == payloadLimit);
    Bit#(26) payloadEnd = zeroExtend(descriptor.messageOffset) +
        zeroExtend(descriptor.payloadLength);
    Bool messageRangeMatches = descriptor.messageLength != 0 &&
        payloadEnd <= zeroExtend(descriptor.messageLength) &&
        descriptor.isFirst == pack(descriptor.messageOffset == 0);
    return descriptor.pmtu <= 4 && firstMatches && lastMatches &&
        opcodeMatches && payloadMatches && messageRangeMatches;
endfunction

interface FourChannelTxSchedulerIfc;
    interface PipeIn#(PacketDescriptor) firstDescriptorIn;
    interface PipeIn#(PacketPayloadBeat) firstPayloadIn;
    interface PipeIn#(PacketDescriptor) retryDescriptorIn;
    interface PipeIn#(PacketPayloadBeat) retryPayloadIn;
    interface PipeIn#(PacketDescriptor) orderedDescriptorIn;
    interface PipeIn#(PacketPayloadBeat) orderedPayloadIn;
    interface PipeIn#(PacketDescriptor) controlDescriptorIn;
    interface PipeIn#(PacketPayloadBeat) controlPayloadIn;

    interface PipeOut#(EthPacket) channel0Out;
    interface PipeOut#(EthPacket) channel1Out;
    interface PipeOut#(EthPacket) channel2Out;
    interface PipeOut#(EthPacket) channel3Out;
    interface PipeOut#(TxCommit) txCommitOut;
    interface PipeOut#(TxEgressEvent) txEgressOut;
    interface PipeIn#(MrcSourceProfileConfig) sourceRouteConfigIn;
    interface PipeIn#(MrcEvEntryConfig) evEntryConfigIn;
    interface PipeIn#(MrcPathTableEntry) pathTableConfigIn;
    interface PipeIn#(MrcEvPolicyConfig) evPolicyConfigIn;
    interface PipeIn#(MrcPortStatusUpdate) portStatusIn;
    interface PipeIn#(MrcPathFeedback) pathFeedbackIn;
    interface PipeOut#(MrcProbeRequest) probeOut;
    interface PipeOut#(MrcNoPathEvent) noPathOut;
    interface ServerP#(MrcTxCfgReq, CfgResp) configServer;
endinterface

module mkFourChannelTxScheduler(FourChannelTxSchedulerIfc);
    FIFOF#(PacketDescriptor) firstDescQ <- mkMrcFIFOF(2);
    FIFOF#(PacketPayloadBeat) firstPayloadQ <- mkSizedBypassFIFOF(2);
    FIFOF#(PacketDescriptor) retryDescQ <- mkMrcFIFOF(2);
    FIFOF#(PacketPayloadBeat) retryPayloadQ <- mkSizedBypassFIFOF(2);
    FIFOF#(PacketDescriptor) orderedDescQ <- mkMrcFIFOF(2);
    FIFOF#(PacketPayloadBeat) orderedPayloadQ <- mkSizedBypassFIFOF(2);
    FIFOF#(PacketDescriptor) controlDescQ <- mkMrcFIFOF(2);
    FIFOF#(PacketPayloadBeat) controlPayloadQ <- mkSizedBypassFIFOF(2);

    FIFOF#(PacketPayloadBeat) selectedPayloadQ <- mkSizedBypassFIFOF(8);
    FIFOF#(TxCommit) commitQ <- mkMrcFIFOF(8);
    FIFOF#(TxEgressEvent) egressQ <- mkMrcFIFOF(8);
    FIFOF#(MrcNoPathEvent) noPathQ <- mkMrcFIFOF(4);
    FIFOF#(MrcTxCfgReq) configReqQ <- mkMrcFIFOF(2);
    FIFOF#(CfgResp) configRespQ <- mkMrcFIFOF(2);

    ChannelEncapsulatorIfc encoder0 <- mkChannelEncapsulator(2'd0);
    ChannelEncapsulatorIfc encoder1 <- mkChannelEncapsulator(2'd1);
    ChannelEncapsulatorIfc encoder2 <- mkChannelEncapsulator(2'd2);
    ChannelEncapsulatorIfc encoder3 <- mkChannelEncapsulator(2'd3);
    Vector#(4, ChannelEncapsulatorIfc) encoders = newVector;
    encoders[0] = encoder0;
    encoders[1] = encoder1;
    encoders[2] = encoder2;
    encoders[3] = encoder3;
    EvPathManagerIfc pathManager <- mkEvPathManager;

    Reg#(MacIpConfig) portConfig <- mkReg(unpack(0));
    Reg#(Bit#(4)) channelEnable <- mkReg(4'hF);
    Reg#(MrcSourceProfileConfig) sourceRoute <- mkReg(MrcSourceProfileConfig {
        mrcMask: 0,
        firstProfileId: 0,
        retryProfileId: 0,
        orderedProfileId: 0,
        controlProfileId: 0
    });
    FIFOF#(MrcSourceProfileConfig) sourceRouteConfigQ <- mkMrcFIFOF(2);
    Reg#(Bit#(4)) noPathReportedMask <- mkReg(0);

    TxEvProfileId firstRouteProfile = sourceRoute.firstProfileId;
    TxEvProfileId retryRouteProfile = sourceRoute.retryProfileId;
    TxEvProfileId orderedRouteProfile = sourceRoute.orderedProfileId;
    TxEvProfileId controlRouteProfile = sourceRoute.controlProfileId;

    rule applySourceRoute (sourceRouteConfigQ.notEmpty);
        sourceRoute <= sourceRouteConfigQ.first;
        noPathReportedMask <= 0;
        sourceRouteConfigQ.deq;
    endrule
    Reg#(Bit#(4)) maxHighBurst <- mkReg(4'd4);
    Reg#(Bit#(4)) highBurst <- mkReg(0);
    Reg#(Bit#(2)) roundRobin <- mkReg(0);
    Reg#(Bit#(2)) egressRoundRobin <- mkReg(0);
    Reg#(Bit#(1)) accepted0 <- mkReg(0);
    Reg#(Bit#(1)) accepted1 <- mkReg(0);
    Reg#(Bit#(1)) accepted2 <- mkReg(0);
    Reg#(Bit#(1)) accepted3 <- mkReg(0);





    Vector#(4, Reg#(Bit#(2))) availableSlots <- replicateM(mkConfigReg(2'b11));
    Vector#(4, PulseWire) slotReserved <- replicateM(mkPulseWire);
    Vector#(4, PulseWire) slotReleased <- replicateM(mkPulseWire);
    // Unary credits avoid accepted-minus-completed arithmetic in arbitration.
    // Simultaneous reservation/release leaves the number of free slots intact.
    for (Integer channelIndex = 0; channelIndex < 4; channelIndex = channelIndex + 1) begin
        rule updateSlotCredits;
            if (slotReserved[channelIndex] && !slotReleased[channelIndex])
                availableSlots[channelIndex] <= availableSlots[channelIndex] >> 1;
            else if (slotReleased[channelIndex] && !slotReserved[channelIndex])
                availableSlots[channelIndex] <= (availableSlots[channelIndex] << 1) | 2'b01;
        endrule
    end

    FIFOF#(Bit#(4)) admissionQ <- mkMrcFIFOF(2);
    Vector#(4, Reg#(AdmissionContext)) admissionContext <- replicateM(mkRegU);
    Vector#(4, Reg#(Bool)) sourceReserved <- replicateM(mkReg(False));
    Reg#(Bool) active <- mkReg(False);
    Reg#(Bit#(2)) activeChannel <- mkReg(0);
    Reg#(MrcResolvedPath) activePath <- mkRegU;
    Reg#(Bit#(1)) activeSlot <- mkReg(0);
    Reg#(PacketDescriptor) ingressDescriptor <- mkRegU;
    Reg#(MacIpConfig) ingressConfig <- mkRegU;
    Reg#(Bit#(5)) ingressBeatIndex <- mkReg(0);
    Reg#(Bit#(13)) ingressBytes <- mkReg(0);
    Reg#(Bit#(4)) payloadSourceMask <- mkReg(0);

    rule applyConfig (configReqQ.notEmpty && configRespQ.notFull);
        let request = configReqQ.first;
        configReqQ.deq;
        portConfig <= request.cfg;
        channelEnable <= request.channelEnable;
        pathManager.setAdminPortMask(request.channelEnable);
        maxHighBurst <= request.maxHighBurst;
        configRespQ.enq(CfgResp { success: 1 });
    endrule

    Bit#(4) freeMask = {
        availableSlots[3][0], availableSlots[2][0],
        availableSlots[1][0], availableSlots[0][0]
    };
    Bit#(4) eligibleMask = channelEnable & freeMask;
    Reg#(Bit#(2)) legacyChannelQ <- mkConfigReg(0);
    Reg#(Bit#(2)) legacyRoundRobinQ <- mkConfigReg(0);
    Reg#(Bit#(4)) legacyEnableQ <- mkConfigReg(0);
    Reg#(Bool) legacyValidQ <- mkConfigReg(False);
    // Cut the credit -> priority encoder -> reservation feedback loop. A
    // sampled choice is usable only with its original cursor/config and a
    // currently available slot; stale credit can never overbook a channel.
    rule sampleLegacyChannel;
        legacyChannelQ <= chooseChannel(roundRobin, eligibleMask);
        legacyRoundRobinQ <= roundRobin;
        legacyEnableQ <= channelEnable;
        legacyValidQ <= eligibleMask != 0;
    endrule
    Bit#(2) selectedLegacyChannel = legacyChannelQ;
    Bool haveLegacyChannel = legacyValidQ && legacyRoundRobinQ == roundRobin &&
        legacyEnableQ == channelEnable && eligibleMask[selectedLegacyChannel] == 1;

    // Route selection uses one stable contract per traffic source. Reading a
    // descriptor FIFO's `first` method inside these cross-source guards makes
    // BSC collapse the start rules' CAN_FIRE terms; each start rule therefore
    // cross-checks the descriptor against this contract before admission.
    Bool firstIsMrc = sourceRoute.mrcMask[0] == 1;
    Bool retryIsMrc = sourceRoute.mrcMask[1] == 1;
    Bool orderedIsMrc = sourceRoute.mrcMask[2] == 1;
    Bool controlIsMrc = sourceRoute.mrcMask[3] == 1;

    Bool routeUpdatePending = sourceRouteConfigQ.notEmpty;
    Bool pathUpdatePending = pathManager.updatePending == 1 || routeUpdatePending;
    Reg#(MrcPathResolution) firstResolutionQ <- mkConfigReg(unpack(0));
    Reg#(MrcPathResolution) retryResolutionQ <- mkConfigReg(unpack(0));
    Reg#(MrcPathResolution) orderedResolutionQ <- mkConfigReg(unpack(0));
    Reg#(MrcPathResolution) controlResolutionQ <- mkConfigReg(unpack(0));
    Reg#(MrcSourceProfileConfig) resolutionRoute <- mkConfigReg(unpack(0));
    Reg#(Bit#(4)) resolutionAllowed <- mkConfigReg(0);
    Reg#(Bool) resolutionValid <- mkConfigReg(False);

    // Break path selection from packet admission. Route/table/port changes
    // invalidate the stage; credit is rechecked only for the selected channel.
    rule samplePathResolutions;
        firstResolutionQ <= pathManager.resolve(
            firstRouteProfile, eligibleMask, channelEnable);
        retryResolutionQ <= pathManager.resolve(
            retryRouteProfile, eligibleMask, channelEnable);
        orderedResolutionQ <= pathManager.resolve(
            orderedRouteProfile, eligibleMask, channelEnable);
        controlResolutionQ <= pathManager.resolve(
            controlRouteProfile, eligibleMask, channelEnable);
        resolutionRoute <= sourceRoute;
        resolutionAllowed <= channelEnable;
        resolutionValid <= !pathUpdatePending;
    endrule
    Bool resolutionCurrent = resolutionValid && resolutionRoute == sourceRoute &&
        resolutionAllowed == channelEnable;
    MrcPathResolution firstResolution = firstResolutionQ;
    MrcPathResolution retryResolution = retryResolutionQ;
    MrcPathResolution orderedResolution = orderedResolutionQ;
    MrcPathResolution controlResolution = controlResolutionQ;
    Maybe#(MrcResolvedPath) firstPath = firstResolution.selected;
    Maybe#(MrcResolvedPath) retryPath = retryResolution.selected;
    Maybe#(MrcResolvedPath) orderedPath = orderedResolution.selected;
    Maybe#(MrcResolvedPath) controlPath = controlResolution.selected;

    // Include the registered selection stage's validity in MRC admission.
    Bool pathSelectionPending = pathUpdatePending || !resolutionCurrent;

    Bool firstRouteReadyNow = !routeUpdatePending &&
        ((!firstIsMrc && haveLegacyChannel) ||
         (firstIsMrc && !pathSelectionPending && isValid(firstPath) &&
          freeMask[fromMaybe(unpack(0), firstPath).channel] == 1));
    Bool firstReadyNow = firstRouteReadyNow && firstDescQ.notEmpty && firstPayloadQ.notEmpty;
    Bool retryRouteReadyNow = !routeUpdatePending &&
        ((!retryIsMrc && haveLegacyChannel) ||
         (retryIsMrc && !pathSelectionPending && isValid(retryPath) &&
          freeMask[fromMaybe(unpack(0), retryPath).channel] == 1));
    Bool retryReadyNow = retryRouteReadyNow && retryDescQ.notEmpty && retryPayloadQ.notEmpty;
    Bool orderedRouteReadyNow = !routeUpdatePending &&
        ((!orderedIsMrc && haveLegacyChannel) ||
         (orderedIsMrc && !pathSelectionPending && isValid(orderedPath) &&
          freeMask[fromMaybe(unpack(0), orderedPath).channel] == 1));
    Bool orderedReadyNow = orderedRouteReadyNow && orderedDescQ.notEmpty && orderedPayloadQ.notEmpty;
    Bool controlRouteReadyNow = !routeUpdatePending &&
        ((!controlIsMrc && haveLegacyChannel) ||
         (controlIsMrc && !pathSelectionPending && isValid(controlPath) &&
          freeMask[fromMaybe(unpack(0), controlPath).channel] == 1));
    Bool controlReadyNow = controlRouteReadyNow && controlDescQ.notEmpty && controlPayloadQ.notEmpty;
    Reg#(Bit#(4)) admissionReadyQ <- mkConfigReg(0);
    // Cross-source priority uses sampled route qualification, not live credits.
    // Queue presence and source reservations stay live to avoid arrival bubbles.
    // The winner rechecks live route/credit readiness before reserving a slot.
    rule sampleAdmissionReadiness;
        admissionReadyQ <= { pack(controlRouteReadyNow), pack(orderedRouteReadyNow),
                             pack(retryRouteReadyNow), pack(firstRouteReadyNow) };
    endrule
    Bool firstReady = admissionReadyQ[0] == 1 && !sourceReserved[0] &&
        firstDescQ.notEmpty && firstPayloadQ.notEmpty;
    Bool retryReady = admissionReadyQ[1] == 1 && !sourceReserved[1] &&
        retryDescQ.notEmpty && retryPayloadQ.notEmpty;
    Bool orderedReady = admissionReadyQ[2] == 1 && !sourceReserved[2] &&
        orderedDescQ.notEmpty && orderedPayloadQ.notEmpty;
    Bool controlReady = admissionReadyQ[3] == 1 && !sourceReserved[3] &&
        controlDescQ.notEmpty && controlPayloadQ.notEmpty;
    Bool forceFirst = firstReady &&
        highBurst >= maxHighBurst;
    Bool noSourceReady = !controlReady && !orderedReady &&
        !retryReady && !firstReady;
    Bool controlNoPath = !sourceReserved[3] && controlDescQ.notEmpty &&
        controlPayloadQ.notEmpty &&
        controlIsMrc && !pathSelectionPending && controlResolution.usable == 0;
    Bool orderedNoPath = !sourceReserved[2] && orderedDescQ.notEmpty &&
        orderedPayloadQ.notEmpty &&
        orderedIsMrc && !pathSelectionPending && orderedResolution.usable == 0;
    Bool retryNoPath = !sourceReserved[1] && retryDescQ.notEmpty &&
        retryPayloadQ.notEmpty &&
        retryIsMrc && !pathSelectionPending && retryResolution.usable == 0;
    Bool firstNoPath = !sourceReserved[0] && firstDescQ.notEmpty &&
        firstPayloadQ.notEmpty &&
        firstIsMrc && !pathSelectionPending && firstResolution.usable == 0;
    Bool controlNeedsNoPath = controlNoPath && noPathReportedMask[3] == 0;
    Bool orderedNeedsNoPath = orderedNoPath && noPathReportedMask[2] == 0;
    Bool retryNeedsNoPath = retryNoPath && noPathReportedMask[1] == 0;
    Bool firstNeedsNoPath = firstNoPath && noPathReportedMask[0] == 0;

    rule reportControlNoPath (!active && noSourceReady &&
                             controlNeedsNoPath && noPathQ.notFull);
        noPathQ.enq(MrcNoPathEvent {
            trafficClass: TRAFFIC_CONTROL,
            profileId: controlRouteProfile
        });
        noPathReportedMask <= noPathReportedMask | 4'b1000;
    endrule

    rule reportOrderedNoPath (!active && noSourceReady &&
                             !controlNeedsNoPath && orderedNeedsNoPath &&
                             noPathQ.notFull);
        noPathQ.enq(MrcNoPathEvent {
            trafficClass: TRAFFIC_ORDERED,
            profileId: orderedRouteProfile
        });
        noPathReportedMask <= noPathReportedMask | 4'b0100;
    endrule

    rule reportRetryNoPath (!active && noSourceReady &&
                           !controlNeedsNoPath && !orderedNeedsNoPath &&
                           retryNeedsNoPath && noPathQ.notFull);
        noPathQ.enq(MrcNoPathEvent {
            trafficClass: TRAFFIC_RETRY,
            profileId: retryRouteProfile
        });
        noPathReportedMask <= noPathReportedMask | 4'b0010;
    endrule

    rule reportFirstNoPath (!active && noSourceReady &&
                           !controlNeedsNoPath && !orderedNeedsNoPath &&
                           !retryNeedsNoPath && firstNeedsNoPath &&
                           noPathQ.notFull);
        noPathQ.enq(MrcNoPathEvent {
            trafficClass: TRAFFIC_FIRST,
            profileId: firstRouteProfile
        });
        noPathReportedMask <= noPathReportedMask | 4'b0001;
    endrule

    rule startControl (admissionQ.notFull && controlReady && controlReadyNow && !forceFirst);
        let descriptor = controlDescQ.first;
        MrcResolvedPath path = fromMaybe(unpack(0), controlPath);
        Bit#(2) selectedChannel = controlIsMrc
            ? path.channel : selectedLegacyChannel;
        Bit#(1) selectedSlot = selectedChannel == 0 ? accepted0[0] :
            selectedChannel == 1 ? accepted1[0] :
            selectedChannel == 2 ? accepted2[0] : accepted3[0];
        dynamicAssert(descriptor.trafficClass == TRAFFIC_CONTROL,
            "M3 control input has the wrong traffic class");
        dynamicAssert(packetDescriptorIsWellFormed(descriptor),
            "M3 control descriptor is malformed");
        dynamicAssert(pack(descriptor.wireProfile == WIRE_MRC_IPV4_ECMP_NO_ICRC)
                == pack(controlIsMrc),
            "M3 control wire profile disagrees with its source route config");
        dynamicAssert(!controlIsMrc ||
                descriptor.evProfileId == controlRouteProfile,
            "M3 control EV profile disagrees with its source route config");
        if (controlIsMrc)
            pathManager.commitSelection(path);
        admissionQ.enq(4'd8);
        admissionContext[3] <= AdmissionContext {
            portConfig: portConfig, path: path,
            channel: selectedChannel, slot: selectedSlot
        };
        sourceReserved[3] <= True;
        case (selectedChannel)
            0: begin accepted0 <= accepted0 + 1; slotReserved[0].send; end
            1: begin accepted1 <= accepted1 + 1; slotReserved[1].send; end
            2: begin accepted2 <= accepted2 + 1; slotReserved[2].send; end
            default: begin accepted3 <= accepted3 + 1; slotReserved[3].send; end
        endcase
        roundRobin <= selectedChannel + 1;
        noPathReportedMask <= noPathReportedMask & 4'b0111;
        highBurst <= highBurst == '1 ? highBurst : highBurst + 1;
    endrule

    rule startOrdered (admissionQ.notFull && !controlReady && orderedReady && orderedReadyNow && !forceFirst);
        let descriptor = orderedDescQ.first;
        MrcResolvedPath path = fromMaybe(unpack(0), orderedPath);
        Bit#(2) selectedChannel = orderedIsMrc
            ? path.channel : selectedLegacyChannel;
        Bit#(1) selectedSlot = selectedChannel == 0 ? accepted0[0] :
            selectedChannel == 1 ? accepted1[0] :
            selectedChannel == 2 ? accepted2[0] : accepted3[0];
        dynamicAssert(descriptor.trafficClass == TRAFFIC_ORDERED,
            "M3 ordered input has the wrong traffic class");
        dynamicAssert(packetDescriptorIsWellFormed(descriptor),
            "M3 ordered descriptor is malformed");
        dynamicAssert(pack(descriptor.wireProfile == WIRE_MRC_IPV4_ECMP_NO_ICRC)
                == pack(orderedIsMrc),
            "M3 ordered wire profile disagrees with its source route config");
        dynamicAssert(!orderedIsMrc ||
                descriptor.evProfileId == orderedRouteProfile,
            "M3 ordered EV profile disagrees with its source route config");
        if (orderedIsMrc)
            pathManager.commitSelection(path);
        admissionQ.enq(4'd4);
        admissionContext[2] <= AdmissionContext {
            portConfig: portConfig, path: path,
            channel: selectedChannel, slot: selectedSlot
        };
        sourceReserved[2] <= True;
        case (selectedChannel)
            0: begin accepted0 <= accepted0 + 1; slotReserved[0].send; end
            1: begin accepted1 <= accepted1 + 1; slotReserved[1].send; end
            2: begin accepted2 <= accepted2 + 1; slotReserved[2].send; end
            default: begin accepted3 <= accepted3 + 1; slotReserved[3].send; end
        endcase
        roundRobin <= selectedChannel + 1;
        noPathReportedMask <= noPathReportedMask & 4'b1011;
        highBurst <= highBurst == '1 ? highBurst : highBurst + 1;
    endrule

    rule startRetry (admissionQ.notFull && !controlReady && !orderedReady &&
                     retryReady && retryReadyNow && !forceFirst);
        let descriptor = retryDescQ.first;
        MrcResolvedPath path = fromMaybe(unpack(0), retryPath);
        Bit#(2) selectedChannel = retryIsMrc
            ? path.channel : selectedLegacyChannel;
        Bit#(1) selectedSlot = selectedChannel == 0 ? accepted0[0] :
            selectedChannel == 1 ? accepted1[0] :
            selectedChannel == 2 ? accepted2[0] : accepted3[0];
        dynamicAssert(descriptor.trafficClass == TRAFFIC_RETRY,
            "M3 retry input has the wrong traffic class");
        dynamicAssert(packetDescriptorIsWellFormed(descriptor),
            "M3 retry descriptor is malformed");
        dynamicAssert(pack(descriptor.wireProfile == WIRE_MRC_IPV4_ECMP_NO_ICRC)
                == pack(retryIsMrc),
            "M3 retry wire profile disagrees with its source route config");
        dynamicAssert(!retryIsMrc ||
                descriptor.evProfileId == retryRouteProfile,
            "M3 retry EV profile disagrees with its source route config");
        if (retryIsMrc)
            pathManager.commitSelection(path);
        admissionQ.enq(4'd2);
        admissionContext[1] <= AdmissionContext {
            portConfig: portConfig, path: path,
            channel: selectedChannel, slot: selectedSlot
        };
        sourceReserved[1] <= True;
        case (selectedChannel)
            0: begin accepted0 <= accepted0 + 1; slotReserved[0].send; end
            1: begin accepted1 <= accepted1 + 1; slotReserved[1].send; end
            2: begin accepted2 <= accepted2 + 1; slotReserved[2].send; end
            default: begin accepted3 <= accepted3 + 1; slotReserved[3].send; end
        endcase
        roundRobin <= selectedChannel + 1;
        noPathReportedMask <= noPathReportedMask & 4'b1101;
        highBurst <= highBurst == '1 ? highBurst : highBurst + 1;
    endrule

    rule startFirst (admissionQ.notFull && firstReady && firstReadyNow &&
                     (forceFirst ||
                      (!controlReady && !orderedReady && !retryReady)));
        let descriptor = firstDescQ.first;
        MrcResolvedPath path = fromMaybe(unpack(0), firstPath);
        Bit#(2) selectedChannel = firstIsMrc
            ? path.channel : selectedLegacyChannel;
        Bit#(1) selectedSlot = selectedChannel == 0 ? accepted0[0] :
            selectedChannel == 1 ? accepted1[0] :
            selectedChannel == 2 ? accepted2[0] : accepted3[0];
        dynamicAssert(descriptor.trafficClass == TRAFFIC_FIRST,
            "M3 first input has the wrong traffic class");
        dynamicAssert(packetDescriptorIsWellFormed(descriptor),
            "M3 first descriptor is malformed");
        dynamicAssert(pack(descriptor.wireProfile == WIRE_MRC_IPV4_ECMP_NO_ICRC)
                == pack(firstIsMrc),
            "M3 first wire profile disagrees with its source route config");
        dynamicAssert(!firstIsMrc ||
                descriptor.evProfileId == firstRouteProfile,
            "M3 first EV profile disagrees with its source route config");
        if (firstIsMrc)
            pathManager.commitSelection(path);
        admissionQ.enq(4'd1);
        admissionContext[0] <= AdmissionContext {
            portConfig: portConfig, path: path,
            channel: selectedChannel, slot: selectedSlot
        };
        sourceReserved[0] <= True;
        case (selectedChannel)
            0: begin accepted0 <= accepted0 + 1; slotReserved[0].send; end
            1: begin accepted1 <= accepted1 + 1; slotReserved[1].send; end
            2: begin accepted2 <= accepted2 + 1; slotReserved[2].send; end
            default: begin accepted3 <= accepted3 + 1; slotReserved[3].send; end
        endcase
        roundRobin <= selectedChannel + 1;
        noPathReportedMask <= noPathReportedMask & 4'b1110;
        highBurst <= 0;
    endrule

    // Metadata capture depends only on the registered admission ticket, not
    // payload/commit FIFO readiness. The ticket remains stable until activation.
    rule captureFirstContext (!active && sourceReserved[0] &&
                              admissionQ.notEmpty && admissionQ.first == 4'd1);
        let saved = admissionContext[0];
        ingressDescriptor <= firstDescQ.first;
        ingressConfig <= saved.portConfig;
        activePath <= saved.path;
        activeChannel <= saved.channel;
        activeSlot <= saved.slot;
    endrule

    rule captureRetryContext (!active && sourceReserved[1] &&
                              admissionQ.notEmpty && admissionQ.first == 4'd2);
        let saved = admissionContext[1];
        ingressDescriptor <= retryDescQ.first;
        ingressConfig <= saved.portConfig;
        activePath <= saved.path;
        activeChannel <= saved.channel;
        activeSlot <= saved.slot;
    endrule

    rule captureOrderedContext (!active && sourceReserved[2] &&
                              admissionQ.notEmpty && admissionQ.first == 4'd4);
        let saved = admissionContext[2];
        ingressDescriptor <= orderedDescQ.first;
        ingressConfig <= saved.portConfig;
        activePath <= saved.path;
        activeChannel <= saved.channel;
        activeSlot <= saved.slot;
    endrule

    rule captureControlContext (!active && sourceReserved[3] &&
                              admissionQ.notEmpty && admissionQ.first == 4'd8);
        let saved = admissionContext[3];
        ingressDescriptor <= controlDescQ.first;
        ingressConfig <= saved.portConfig;
        activePath <= saved.path;
        activeChannel <= saved.channel;
        activeSlot <= saved.slot;
    endrule

    function Action beginPayload(Integer channelIndex, AdmittedPacket packet, PacketPayloadBeat beat);
        action
            let descriptor = packet.descriptor;
            dynamicAssert(beat.sop == 1 && beat.requestId == descriptor.requestId &&
                beat.psn == descriptor.psn, "M3 admission SOP identity mismatch");
            dynamicAssert(beat.eop == pack(descriptor.payloadLength <= 128),
                "M3 admission EOP disagrees with packet length");
            dynamicAssert(beat.keep == (beat.eop == 1
                    ? byteMask128(truncate(descriptor.payloadLength)) : '1),
                "M3 admission SOP keep mismatch");
            BufferedPacket buffered = BufferedPacket {
                descriptor: descriptor, portConfig: packet.portConfig,
                path: packet.path, slot: packet.slot, beatCount: 1
            };
            encoders[channelIndex].writePayload(packet.slot, 0, beat.data);
            if (beat.eop == 1) encoders[channelIndex].packetIn.enq(buffered);
            if (beat.eop == 1) begin
                commitQ.enq(TxCommit {
                    requestId: descriptor.requestId, qpn: descriptor.qpn,
                    psn: descriptor.psn, packetIndex: descriptor.packetIndex,
                    channel: packet.channel, trafficClass: descriptor.trafficClass
                });
                active <= False;
                payloadSourceMask <= 0;
            end else begin
                active <= True;
                payloadSourceMask <= packet.sourceMask;
            end
            ingressBeatIndex <= 1;
            ingressBytes <= 128;
        endaction
    endfunction

    for (Integer channelIndex = 0; channelIndex < 4; channelIndex = channelIndex + 1) begin
        // Explicit reservations let BSC prove admission and activation are exclusive.
        rule activateFirst (!active && sourceReserved[0] &&
                            admissionQ.notEmpty && admissionQ.first == 4'd1 &&
                            admissionContext[0].channel == fromInteger(channelIndex));
            let saved = admissionContext[0];
            let descriptor = firstDescQ.first;
            let beat = firstPayloadQ.first;
            beginPayload(channelIndex, AdmittedPacket {
                descriptor: descriptor, portConfig: saved.portConfig, path: saved.path,
                channel: saved.channel, slot: saved.slot, sourceMask: 4'd1
            }, beat);
            admissionQ.deq;
            firstDescQ.deq;
            firstPayloadQ.deq;
            if (beat.eop == 1) sourceReserved[0] <= False;
        endrule

        rule activateRetry (!active && sourceReserved[1] &&
                            admissionQ.notEmpty && admissionQ.first == 4'd2 &&
                            admissionContext[1].channel == fromInteger(channelIndex));
            let saved = admissionContext[1];
            let descriptor = retryDescQ.first;
            let beat = retryPayloadQ.first;
            beginPayload(channelIndex, AdmittedPacket {
                descriptor: descriptor, portConfig: saved.portConfig, path: saved.path,
                channel: saved.channel, slot: saved.slot, sourceMask: 4'd2
            }, beat);
            admissionQ.deq;
            retryDescQ.deq;
            retryPayloadQ.deq;
            if (beat.eop == 1) sourceReserved[1] <= False;
        endrule

        rule activateOrdered (!active && sourceReserved[2] &&
                            admissionQ.notEmpty && admissionQ.first == 4'd4 &&
                            admissionContext[2].channel == fromInteger(channelIndex));
            let saved = admissionContext[2];
            let descriptor = orderedDescQ.first;
            let beat = orderedPayloadQ.first;
            beginPayload(channelIndex, AdmittedPacket {
                descriptor: descriptor, portConfig: saved.portConfig, path: saved.path,
                channel: saved.channel, slot: saved.slot, sourceMask: 4'd4
            }, beat);
            admissionQ.deq;
            orderedDescQ.deq;
            orderedPayloadQ.deq;
            if (beat.eop == 1) sourceReserved[2] <= False;
        endrule

        rule activateControl (!active && sourceReserved[3] &&
                            admissionQ.notEmpty && admissionQ.first == 4'd8 &&
                            admissionContext[3].channel == fromInteger(channelIndex));
            let saved = admissionContext[3];
            let descriptor = controlDescQ.first;
            let beat = controlPayloadQ.first;
            beginPayload(channelIndex, AdmittedPacket {
                descriptor: descriptor, portConfig: saved.portConfig, path: saved.path,
                channel: saved.channel, slot: saved.slot, sourceMask: 4'd8
            }, beat);
            admissionQ.deq;
            controlDescQ.deq;
            controlPayloadQ.deq;
            if (beat.eop == 1) sourceReserved[3] <= False;
        endrule
    end

    rule selectFirstPayload (active && sourceReserved[0] && payloadSourceMask == 4'd1 &&
                            firstPayloadQ.notEmpty && selectedPayloadQ.notFull);
        let beat = firstPayloadQ.first;
        selectedPayloadQ.enq(beat);
        firstPayloadQ.deq;
        if (beat.eop == 1) begin
            payloadSourceMask <= 0;
            sourceReserved[0] <= False;
        end
    endrule

    rule selectRetryPayload (active && sourceReserved[1] && payloadSourceMask == 4'd2 &&
                            retryPayloadQ.notEmpty && selectedPayloadQ.notFull);
        let beat = retryPayloadQ.first;
        selectedPayloadQ.enq(beat);
        retryPayloadQ.deq;
        if (beat.eop == 1) begin
            payloadSourceMask <= 0;
            sourceReserved[1] <= False;
        end
    endrule

    rule selectOrderedPayload (active && sourceReserved[2] && payloadSourceMask == 4'd4 &&
                            orderedPayloadQ.notEmpty && selectedPayloadQ.notFull);
        let beat = orderedPayloadQ.first;
        selectedPayloadQ.enq(beat);
        orderedPayloadQ.deq;
        if (beat.eop == 1) begin
            payloadSourceMask <= 0;
            sourceReserved[2] <= False;
        end
    endrule

    rule selectControlPayload (active && sourceReserved[3] && payloadSourceMask == 4'd8 &&
                            controlPayloadQ.notEmpty && selectedPayloadQ.notFull);
        let beat = controlPayloadQ.first;
        selectedPayloadQ.enq(beat);
        controlPayloadQ.deq;
        if (beat.eop == 1) begin
            payloadSourceMask <= 0;
            sourceReserved[3] <= False;
        end
    endrule

    // Static channel selection keeps unrelated FIFO guards out of the writer.
    for (Integer channelIndex = 0; channelIndex < 4; channelIndex = channelIndex + 1) begin
        rule storePayload (active && activeChannel == fromInteger(channelIndex) && selectedPayloadQ.notEmpty &&
                           selectedPayloadQ.first.eop == 0);
            let beat = selectedPayloadQ.first;
            selectedPayloadQ.deq;
            dynamicAssert(beat.requestId == ingressDescriptor.requestId &&
                    beat.psn == ingressDescriptor.psn,
                "M3 descriptor/payload identity mismatch");
            dynamicAssert(beat.sop == pack(ingressBeatIndex == 0),
                "M3 malformed packet SOP");
            dynamicAssert(beat.keep == '1,
                "M3 non-EOP payload beat must be full width");
            dynamicAssert(ingressBeatIndex != 31,
                "M3 packet exceeds 32 payload beats");
            encoders[channelIndex].writePayload(activeSlot, ingressBeatIndex, beat.data);
            ingressBeatIndex <= ingressBeatIndex + 1;
            ingressBytes <= ingressBytes + 13'd128;
        endrule

        rule finishPayload (active && activeChannel == fromInteger(channelIndex) && selectedPayloadQ.notEmpty &&
                            selectedPayloadQ.first.eop == 1 &&
                            encoders[channelIndex].packetIn.notFull == 1 && commitQ.notFull);
            let beat = selectedPayloadQ.first;
            selectedPayloadQ.deq;
            Bit#(13) finalBytesWide = ingressDescriptor.payloadLength - ingressBytes;
            Bit#(8) finalBytes = truncate(finalBytesWide);
            dynamicAssert(ingressBytes < ingressDescriptor.payloadLength &&
                    finalBytesWide <= 13'd128,
                "M3 EOP payload length is outside one beat");
            dynamicAssert(beat.requestId == ingressDescriptor.requestId &&
                    beat.psn == ingressDescriptor.psn,
                "M3 descriptor/payload identity mismatch");
            dynamicAssert(beat.sop == pack(ingressBeatIndex == 0),
                "M3 malformed packet SOP");
            dynamicAssert(beat.keep == byteMask128(finalBytes),
                "M3 EOP keep does not match remaining payload bytes");
            dynamicAssert(ingressBytes + zeroExtend(finalBytes) ==
                    zeroExtend(ingressDescriptor.payloadLength),
                "M3 packet payload length mismatch");

            BufferedPacket packet = BufferedPacket {
                descriptor: ingressDescriptor,
                portConfig: ingressConfig,
                path: activePath,
                slot: activeSlot,
                beatCount: zeroExtend(ingressBeatIndex) + 1
            };
            encoders[channelIndex].writePayload(activeSlot, ingressBeatIndex, beat.data);
            encoders[channelIndex].packetIn.enq(packet);
            commitQ.enq(TxCommit {
                requestId: ingressDescriptor.requestId,
                qpn: ingressDescriptor.qpn,
                psn: ingressDescriptor.psn,
                packetIndex: ingressDescriptor.packetIndex,
                channel: activeChannel,
                trafficClass: ingressDescriptor.trafficClass
            });
            active <= False;
        endrule
    end

    rule releaseChannel0 (encoder0.packetCompleted == 1);
        slotReleased[0].send;
    endrule

    rule releaseChannel1 (encoder1.packetCompleted == 1);
        slotReleased[1].send;
    endrule

    rule releaseChannel2 (encoder2.packetCompleted == 1);
        slotReleased[2].send;
    endrule

    rule releaseChannel3 (encoder3.packetCompleted == 1);
        slotReleased[3].send;
    endrule

    Bit#(4) egressMask = {
        encoder3.egressOut.notEmpty,
        encoder2.egressOut.notEmpty,
        encoder1.egressOut.notEmpty,
        encoder0.egressOut.notEmpty
    };
    Bit#(2) selectedEgressChannel = chooseChannel(
        egressRoundRobin, egressMask);

    rule mergeEgress0 (egressMask != 0 && selectedEgressChannel == 0 &&
                       egressQ.notFull);
        egressQ.enq(encoder0.egressOut.first);
        encoder0.egressOut.deq;
        egressRoundRobin <= 1;
    endrule

    rule mergeEgress1 (egressMask != 0 && selectedEgressChannel == 1 &&
                       egressQ.notFull);
        egressQ.enq(encoder1.egressOut.first);
        encoder1.egressOut.deq;
        egressRoundRobin <= 2;
    endrule

    rule mergeEgress2 (egressMask != 0 && selectedEgressChannel == 2 &&
                       egressQ.notFull);
        egressQ.enq(encoder2.egressOut.first);
        encoder2.egressOut.deq;
        egressRoundRobin <= 3;
    endrule

    rule mergeEgress3 (egressMask != 0 && selectedEgressChannel == 3 &&
                       egressQ.notFull);
        egressQ.enq(encoder3.egressOut.first);
        encoder3.egressOut.deq;
        egressRoundRobin <= 0;
    endrule

    interface firstDescriptorIn = toPipeIn(firstDescQ);
    interface firstPayloadIn = toPipeIn(firstPayloadQ);
    interface retryDescriptorIn = toPipeIn(retryDescQ);
    interface retryPayloadIn = toPipeIn(retryPayloadQ);
    interface orderedDescriptorIn = toPipeIn(orderedDescQ);
    interface orderedPayloadIn = toPipeIn(orderedPayloadQ);
    interface controlDescriptorIn = toPipeIn(controlDescQ);
    interface controlPayloadIn = toPipeIn(controlPayloadQ);

    interface channel0Out = encoder0.frameOut;
    interface channel1Out = encoder1.frameOut;
    interface channel2Out = encoder2.frameOut;
    interface channel3Out = encoder3.frameOut;
    interface txCommitOut = toPipeOut(commitQ);
    interface txEgressOut = toPipeOut(egressQ);
    interface sourceRouteConfigIn = toPipeIn(sourceRouteConfigQ);
    interface evEntryConfigIn = pathManager.entryConfigIn;
    interface pathTableConfigIn = pathManager.pathConfigIn;
    interface evPolicyConfigIn = pathManager.policyConfigIn;
    interface portStatusIn = pathManager.portStatusIn;
    interface pathFeedbackIn = pathManager.feedbackIn;
    interface probeOut = pathManager.probeOut;
    interface noPathOut = toPipeOut(noPathQ);
    interface ServerP configServer;
        interface request = toPipeIn(configReqQ);
        interface response = toPipeOut(configRespQ);
    endinterface
endmodule

endpackage
