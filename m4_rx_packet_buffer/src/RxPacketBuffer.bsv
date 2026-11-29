package RxPacketBuffer;
import Vector::*;
import FIFOF::*;
import BRAM::*;
import GetPut::*;
import CommonTypes::*;
import RxTypes::*;

Integer rxBufferQueueDepth = 4;
Integer rxBufferReleaseQueueDepth = 8;
Integer rxBufferMaxFrameBytes = 4138;
Integer rxBufferBankWords = (valueOf(RxFrameBeats) + 1) / 2;

typedef struct {
    RxWireBeat beat;
    Bit#(6) validBytes;
    Bool validEncoding;
} RxCheckedBeat deriving(Bits, Eq, FShow);

typedef struct {
    RxPayloadReadRequest request;
    Bit#(11) evenAddress;
    Bit#(11) oddAddress;
    Bool valid;
    Bool hasHigh;
    Bool odd;
} RxBufferReadPlan deriving(Bits, Eq, FShow);

// 每 bank 每槽 65 word，避免把每槽补齐到 128 word 而浪费 RAM。
function Bit#(11) rxBufferBankAddress(RxPayloadSlot slot, Bit#(8) index);
    Bit#(11) base = (zeroExtend(slot) << 6) + zeroExtend(slot);
    return base + zeroExtend(index >> 1);
endfunction

function Bit#(2) rxFirstFree4(Bit#(4) freeBits);
    Bit#(2) index = 0;
    index[1] = pack(freeBits[1:0] == 0);
    index[0] = pack((freeBits[1:0] != 0 && freeBits[0] == 0)
        || (freeBits[1:0] == 0 && freeBits[2] == 0));
    return index;
endfunction

function Tuple2#(Bool, RxPayloadSlot) rxFindFreeSlot(Bit#(RxPayloadSlots) occupied);
    Bit#(16) freeBits = ~occupied;
    Vector#(4, Bit#(4)) groups = unpack(freeBits);
    Bit#(4) available = 0;
    for (Integer i = 0; i < 4; i = i + 1)
        available[i] = pack(groups[i] != 0);
    Bit#(2) groupIndex = rxFirstFree4(available);
    return tuple2(available != 0, {groupIndex, rxFirstFree4(groups[groupIndex])});
endfunction

interface RxPortBufferIfc;
    interface PipeIn#(RxWireBeat) wireIn;
    interface PipeOut#(RxBufferedFrame) frameOut;
    interface PipeIn#(RxPayloadReadRequest) readRequest;
    interface PipeOut#(RxPayloadReadResponse) readResponse;
    interface PipeIn#(RxBufferRelease) releaseIn;
    interface PipeOut#(RxError) errorOut;
endinterface

// payload 由下游显式 release；读响应允许变延迟，不允许在反压时丢失。
module mkRxPortBuffer#(RxLaneId lane)(RxPortBufferIfc);
    FIFOF#(RxWireBeat) wireQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxCheckedBeat) inQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxBufferedFrame) frameQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxPayloadReadRequest) readQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxPayloadReadResponse) readResponseQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxBufferRelease) releaseQ <- mkSizedFIFOF(rxBufferReleaseQueueDepth);
    FIFOF#(RxError) errorQ <- mkSizedFIFOF(rxBufferReleaseQueueDepth);
    FIFOF#(RxError) readErrorQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxBufferReadPlan) readPlanQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxBufferReadPlan) readPendingQ <- mkSizedFIFOF(rxBufferQueueDepth);

    BRAM_Configure ramConfig = defaultValue;
    ramConfig.memorySize = valueOf(RxPayloadSlots) * rxBufferBankWords;
    ramConfig.latency = 2;
    ramConfig.outFIFODepth = 4;
    BRAM2Port#(Bit#(11), Bit#(256)) evenPayload <- mkBRAM2Server(ramConfig);
    BRAM2Port#(Bit#(11), Bit#(256)) oddPayload <- mkBRAM2Server(ramConfig);

    Reg#(Bit#(RxPayloadSlots)) occupied <- mkReg(0);
    Vector#(RxPayloadSlots, Reg#(RxPayloadGeneration)) generations <- replicateM(mkReg(0));
    Vector#(RxPayloadSlots, Reg#(Bit#(8))) slotBeats <- replicateM(mkReg(0));
    Reg#(Bool) active <- mkReg(False);
    Reg#(Bool) frameValid <- mkReg(True);
    Reg#(RxPayloadSlot) currentSlot <- mkReg(0);
    Reg#(RxPayloadGeneration) currentGeneration <- mkReg(0);
    Reg#(Bit#(8)) wordIndex <- mkReg(0);
    Reg#(Bit#(14)) byteCount <- mkReg(0);
    Reg#(Bit#(256)) header0 <- mkReg(0);
    Reg#(Bit#(256)) header1 <- mkReg(0);
    Reg#(Bit#(256)) header2 <- mkReg(0);

    rule checkBeat;
        let beat = wireQ.first;
        wireQ.deq;
        inQ.enq(RxCheckedBeat{beat:beat, validBytes:pack(countOnes(beat.be)),
            validEncoding:beat.be != 0 && rxPrefixBe32(beat.be)
                && (beat.eof == 1 || beat.be == '1)});
    endrule

    (* descending_urgency = "releaseSlot, forwardReadError, assemble" *)
    // release 到达后停止发起新读，先捕获旧读数据，防止槽位复用覆盖在途读。
    rule releaseSlot(!readPlanQ.notEmpty && !readPendingQ.notEmpty);
        let tag = releaseQ.first.tag;
        releaseQ.deq;
        Bool validTag = tag.lane == lane && occupied[tag.slot] == 1
            && generations[tag.slot] == tag.generation;
        if (validTag) begin
            Bit#(RxPayloadSlots) nextOccupied = occupied;
            nextOccupied[tag.slot] = 0;
            occupied <= nextOccupied;
            generations[tag.slot] <= generations[tag.slot] + 1;
            slotBeats[tag.slot] <= 0;
        end
        else
            errorQ.enq(RxError{qpn:0, psn:0, code:RX_BUFFER_BAD_TAG});
    endrule

    rule forwardReadError;
        errorQ.enq(readErrorQ.first);
        readErrorQ.deq;
    endrule

    rule assemble;
        let checked = inQ.first;
        let beat = checked.beat;
        let free = rxFindFreeSlot(occupied);
        Bool haveFree = tpl_1(free);
        RxPayloadSlot freeSlot = tpl_2(free);
        Bool starts = beat.sof == 1;
        Bool canConsume = active || !starts || haveFree;
        if (canConsume) begin
            inQ.deq;
            if (!active && !starts)
                errorQ.enq(RxError{qpn:0, psn:0, code:RX_BAD_FRAME});
            else begin
                Bool abandoned = starts && active;
                RxPayloadSlot slot = starts ? (active ? currentSlot : freeSlot) : currentSlot;
                RxPayloadGeneration generation = starts
                    ? (active ? generations[slot] + 1 : generations[slot])
                    : currentGeneration;
                Bit#(8) index = starts ? 0 : wordIndex;
                Bit#(14) total = (starts ? 0 : byteCount) + zeroExtend(checked.validBytes);
                Bool validBeat = checked.validEncoding
                    && index < fromInteger(valueOf(RxFrameBeats))
                    && total <= fromInteger(rxBufferMaxFrameBytes);
                Bool validNow = (starts ? True : frameValid) && validBeat;
                Bit#(256) h0 = starts ? 0 : header0;
                Bit#(256) h1 = starts ? 0 : header1;
                Bit#(256) h2 = starts ? 0 : header2;
                if (index == 0) h0 = beat.data;
                if (index == 1) h1 = beat.data;
                if (index == 2) h2 = beat.data;
                if (index < fromInteger(valueOf(RxFrameBeats))) begin
                    let write = BRAMRequest{write:True, responseOnWrite:False,
                        address:rxBufferBankAddress(slot, index), datain:beat.data};
                    if (index[0] == 0) evenPayload.portA.request.put(write);
                    else oddPayload.portA.request.put(write);
                end

                Bit#(RxPayloadSlots) nextOccupied = occupied;
                Bool writeGeneration = starts;
                RxPayloadGeneration nextGeneration = generation;
                Bool writeBeats = starts;
                Bit#(8) nextBeats = 0;
                if (starts)
                    nextOccupied[slot] = 1;
                if (beat.eof == 1) begin
                    if (validNow) begin
                        Bit#(8) beats = index + 1;
                        writeBeats = True;
                        nextBeats = beats;
                        frameQ.enq(RxBufferedFrame{tag:RxPayloadTag{lane:lane,
                            slot:slot, generation:generation}, header0:h0,
                            header1:h1, header2:h2, bytes:truncate(total), beats:beats});
                    end
                    else begin
                        nextOccupied[slot] = 0;
                        writeGeneration = True;
                        nextGeneration = generation + 1;
                    end
                    if (abandoned || !validNow)
                        errorQ.enq(RxError{qpn:0, psn:0, code:RX_BAD_FRAME});
                    active <= False;
                    frameValid <= True;
                    wordIndex <= 0;
                    byteCount <= 0;
                    header0 <= 0;
                    header1 <= 0;
                    header2 <= 0;
                end
                else begin
                    if (abandoned)
                        errorQ.enq(RxError{qpn:0, psn:0, code:RX_BAD_FRAME});
                    active <= True;
                    frameValid <= validNow;
                    currentSlot <= slot;
                    currentGeneration <= generation;
                    wordIndex <= index + 1;
                    byteCount <= total;
                    header0 <= h0;
                    header1 <= h1;
                    header2 <= h2;
                end
                if (writeGeneration)
                    generations[slot] <= nextGeneration;
                if (writeBeats)
                    slotBeats[slot] <= nextBeats;
                occupied <= nextOccupied;
            end
        end
    endrule

    // 校验和地址运算与 RAM 输入分级；非法请求不向 RAM 发请求。
    rule prepareRead(!releaseQ.notEmpty);
        let request = readQ.first;
        readQ.deq;
        let tag = request.tag;
        Bool validTag = tag.lane == lane && occupied[tag.slot] == 1
            && generations[tag.slot] == tag.generation
            && request.wordIndex < slotBeats[tag.slot];
        Bit#(9) nextIndex = zeroExtend(request.wordIndex) + 1;
        Bool hasHigh = nextIndex < zeroExtend(slotBeats[tag.slot]);
        Bool odd = request.wordIndex[0] == 1;
        Bit#(8) evenIndex = odd && hasHigh ? truncate(nextIndex) : request.wordIndex;
        readPlanQ.enq(RxBufferReadPlan{request:request, valid:validTag,
            hasHigh:hasHigh, odd:odd,
            evenAddress:rxBufferBankAddress(tag.slot, evenIndex),
            oddAddress:rxBufferBankAddress(tag.slot, request.wordIndex)});
        if (!validTag)
            readErrorQ.enq(RxError{qpn:0, psn:0, code:RX_BUFFER_BAD_TAG});
    endrule

    rule issueRead;
        let plan = readPlanQ.first;
        readPlanQ.deq;
        if (plan.valid) begin
            evenPayload.portB.request.put(BRAMRequest{write:False,
                responseOnWrite:False, address:plan.evenAddress, datain:0});
            oddPayload.portB.request.put(BRAMRequest{write:False,
                responseOnWrite:False, address:plan.oddAddress, datain:0});
        end
        readPendingQ.enq(plan);
    endrule

    rule captureInvalidRead(!readPendingQ.first.valid);
        let plan = readPendingQ.first;
        readPendingQ.deq;
        readResponseQ.enq(RxPayloadReadResponse{tag:plan.request.tag,
            wordIndex:plan.request.wordIndex, low:0, high:0, valid:False});
    endrule

    rule captureRead(readPendingQ.first.valid);
        let plan = readPendingQ.first;
        readPendingQ.deq;
        let evenWord <- evenPayload.portB.response.get;
        let oddWord <- oddPayload.portB.response.get;
        readResponseQ.enq(RxPayloadReadResponse{tag:plan.request.tag,
            wordIndex:plan.request.wordIndex,
            low:plan.odd ? oddWord : evenWord,
            high:plan.hasHigh ? (plan.odd ? evenWord : oddWord) : 0,
            valid:True});
    endrule

    interface wireIn = toPipeIn(wireQ);
    interface frameOut = toPipeOut(frameQ);
    interface readRequest = toPipeIn(readQ);
    interface readResponse = toPipeOut(readResponseQ);
    interface releaseIn = toPipeIn(releaseQ);
    interface errorOut = toPipeOut(errorQ);
endmodule

interface RxPacketBufferIfc;
    interface Vector#(RxLaneCount, PipeIn#(RxWireBeat)) ports;
    interface Vector#(RxLaneCount, PipeOut#(RxBufferedFrame)) frames;
    interface Vector#(RxLaneCount, PipeIn#(RxPayloadReadRequest)) readRequests;
    interface Vector#(RxLaneCount, PipeOut#(RxPayloadReadResponse)) readResponses;
    interface Vector#(RxLaneCount, PipeIn#(RxBufferRelease)) releases;
    interface Vector#(RxLaneCount, PipeOut#(RxError)) errors;
endinterface

module mkRxPacketBuffer(RxPacketBufferIfc);
    Vector#(RxLaneCount, RxPortBufferIfc) lanes;
    Vector#(RxLaneCount, PipeIn#(RxWireBeat)) inputs;
    Vector#(RxLaneCount, PipeOut#(RxBufferedFrame)) outputs;
    Vector#(RxLaneCount, PipeIn#(RxPayloadReadRequest)) readInputs;
    Vector#(RxLaneCount, PipeOut#(RxPayloadReadResponse)) readOutputs;
    Vector#(RxLaneCount, PipeIn#(RxBufferRelease)) releaseInputs;
    Vector#(RxLaneCount, PipeOut#(RxError)) errorOutputs;
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        lanes[i] <- mkRxPortBuffer(fromInteger(i));
        inputs[i] = lanes[i].wireIn;
        outputs[i] = lanes[i].frameOut;
        readInputs[i] = lanes[i].readRequest;
        readOutputs[i] = lanes[i].readResponse;
        releaseInputs[i] = lanes[i].releaseIn;
        errorOutputs[i] = lanes[i].errorOut;
    end
    interface ports = inputs;
    interface frames = outputs;
    interface readRequests = readInputs;
    interface readResponses = readOutputs;
    interface releases = releaseInputs;
    interface errors = errorOutputs;
endmodule
endpackage
