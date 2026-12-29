package RxPacketBuffer;
import Vector::*;
import FIFOF::*;
import BRAM::*;
import GetPut::*;
import RWire::*;
import Assert::*;
import CommonTypes::*;
import RxTypes::*;

Integer rxBufferQueueDepth = 4;
Integer rxBufferReleaseQueueDepth = 8;
// Physical frame bytes, including the local MRC 74-byte header, 4096-byte
// payload, and worst-case three BTH pad bytes. Legacy logical 4138 stays in M5.
Integer rxBufferMaxFrameBytes = 4173;
Integer rxBufferMaxFrameLength = rxBufferMaxFrameBytes;
// 131 beats need 66 words in each even/odd bank per slot.
Integer rxBufferBankWords = 66;
Integer rxBufferMaxFrameBeats = 131;

typedef struct {
    RxWireBeat beat;
    Bit#(6) validBytes;
    Bool validEncoding;
} RxCheckedBeat deriving(Bits, Eq, FShow);

typedef struct {
    RxPayloadReadRequest request;
    Bit#(8) beats;
    Bool validTag;
} RxBufferReadSnapshot deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(11) address;
    Bit#(256) data;
    Bool odd;
    Bool publishFrame;
} RxBufferWritePlan deriving(Bits, Eq, FShow);

typedef struct {
    RxPayloadReadRequest request;
    Bit#(11) evenAddress;
    Bit#(11) oddAddress;
    Bool valid;
    Bool hasHigh;
    Bool odd;
} RxBufferReadPlan deriving(Bits, Eq, FShow);

// 每 bank 每槽 66 word，覆盖 131 个 256-bit beat，避免补齐到 128 word。
function Bit#(11) rxBufferBankAddress(RxPayloadSlot slot, Bit#(9) index);
    Bit#(11) base = zeroExtend(slot) * fromInteger(rxBufferBankWords);
    return base + zeroExtend(index[8:1]);
endfunction

function Bit#(2) rxFirstFree4(Bit#(4) freeBits);
    Bit#(2) index = 0;
    index[1] = pack(freeBits[1:0] == 0);
    index[0] = pack((freeBits[1:0] != 0 && freeBits[0] == 0)
        || (freeBits[1:0] == 0 && freeBits[2] == 0));
    return index;
endfunction

// Keep allocation one-hot through the occupied update; avoid encode/decode feedback.
function Bit#(16) rxFreeSlotMask(Bit#(16) occupied);
    Bit#(16) freeBits = ~occupied;
    Vector#(4, Bit#(4)) groups = unpack(freeBits);
    Bit#(4) available = 0;
    for (Integer i = 0; i < 4; i = i + 1)
        available[i] = pack(groups[i] != 0);
    Bit#(16) selected = 0;
    for (Integer i = 0; i < 4; i = i + 1) begin
        Bool firstGroup = (available & fromInteger((2 ** i) - 1)) == 0;
        for (Integer j = 0; j < 4; j = j + 1) begin
            Bool firstBit = (groups[i] & fromInteger((2 ** j) - 1)) == 0;
            selected[4*i+j] = pack(firstGroup && firstBit && groups[i][j] == 1);
        end
    end
    return selected;
endfunction

function Tuple2#(Bool, RxPayloadSlot) rxFindFreeSlot(Bit#(RxPayloadSlots) occupied);
    Bit#(16) selected = rxFreeSlotMask(occupied);
    RxPayloadSlot index = 0;
    for (Integer i = 0; i < 16; i = i + 1)
        index = index | (selected[i] == 1 ? fromInteger(i) : 0);
    return tuple2(selected != 0, index);
endfunction

function Bool rxBufferBytesFit(Bit#(13) remaining, Bit#(6) incoming);
    return remaining[12:6] != 0 || remaining[5:0] >= incoming;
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
    FIFOF#(RxBufferedFrame) frameReadyQ <- mkFIFOF;
    FIFOF#(RxBufferWritePlan) payloadWriteQ <- mkFIFOF;
    FIFOF#(RxPayloadReadRequest) readQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxPayloadReadResponse) readResponseQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxBufferRelease) releaseQ <- mkSizedFIFOF(rxBufferReleaseQueueDepth);
    FIFOF#(RxError) errorQ <- mkSizedFIFOF(rxBufferReleaseQueueDepth);
    FIFOF#(RxError) readErrorQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxError) ingressErrorQ <- mkFIFOF;
    FIFOF#(RxBufferReadSnapshot) readSnapshotQ <- mkFIFOF;
    FIFOF#(RxBufferReadPlan) readPlanQ <- mkSizedFIFOF(rxBufferQueueDepth);
    FIFOF#(RxBufferReadPlan) readPendingQ <- mkSizedFIFOF(rxBufferQueueDepth);
    // Only reads of the retiring slot delay its reuse. Responses already
    // copied into readResponseQ no longer depend on the payload RAM.
    Vector#(RxPayloadSlots, Reg#(Bit#(4))) slotReads <- replicateM(mkReg(0));
    RWire#(RxPayloadSlot) readStarted <- mkRWire;
    RWire#(RxPayloadSlot) readFinished <- mkRWire;
    for (Integer i = 0; i < valueOf(RxPayloadSlots); i = i + 1) begin
        rule trackSlotReads;
            let started = readStarted.wget;
            let finished = readFinished.wget;
            Bool add = isValid(started) && fromMaybe(0, started) == fromInteger(i);
            Bool remove = isValid(finished) && fromMaybe(0, finished) == fromInteger(i);
            if (add && !remove) begin
                dynamicAssert(slotReads[i] < 10, "M4 read ownership overflow");
                slotReads[i] <= slotReads[i] + 1;
            end
            else if (remove && !add) begin
                dynamicAssert(slotReads[i] != 0, "M4 read ownership underflow");
                slotReads[i] <= slotReads[i] - 1;
            end
        endrule
    end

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
    Reg#(Bool) releasing <- mkReg(False);
    Reg#(Bool) releasePrepared <- mkReg(False);
    Reg#(RxPayloadTag) releaseTag <- mkRegU;
    Reg#(Bool) releaseValid <- mkRegU;
    Reg#(Bool) allocationSelected <- mkReg(False);
    Reg#(Bool) allocationReady <- mkReg(False);
    Reg#(Bool) allocationAvailable <- mkRegU;
    Reg#(Bit#(16)) allocationMask <- mkRegU;
    Reg#(RxPayloadSlot) allocationSlot <- mkRegU;
    Reg#(RxPayloadGeneration) allocationGeneration <- mkRegU;
    Reg#(Bool) frameValid <- mkReg(True);
    Reg#(RxPayloadSlot) currentSlot <- mkReg(0);
    Reg#(RxPayloadGeneration) currentGeneration <- mkReg(0);
    Reg#(Bit#(9)) wordIndex <- mkReg(0);
    Reg#(Bit#(14)) byteCount <- mkReg(0);
    // Parallel remaining-byte accounting removes the wide sum from frame-valid.
    Reg#(Bit#(13)) byteBudget <- mkReg(fromInteger(rxBufferMaxFrameBytes));
    // SOF defines every header word before use; inactive stale data is never published.
    Reg#(Bit#(256)) header0 <- mkRegU;
    Reg#(Bit#(256)) header1 <- mkRegU;
    Reg#(Bit#(256)) header2 <- mkRegU;

    // Split lowest-free selection from generation lookup. State mutations
    // invalidate either speculative phase before a new frame can use it.
    rule selectAllocation(!releasing && !allocationSelected && !allocationReady);
        let free = rxFindFreeSlot(occupied);
        allocationMask <= rxFreeSlotMask(occupied);
        allocationSlot <= tpl_2(free);
        allocationAvailable <= tpl_1(free);
        allocationSelected <= True;
    endrule
    rule loadAllocationGeneration(!releasing && allocationSelected && !allocationReady);
        allocationGeneration <= generations[allocationSlot];
        allocationSelected <= False;
        allocationReady <= True;
    endrule

    rule checkBeat;
        let beat = wireQ.first;
        wireQ.deq;
        inQ.enq(RxCheckedBeat{beat:beat, validBytes:pack(countOnes(beat.be)),
            validEncoding:beat.be != 0 && rxPrefixBe32(beat.be)
                && (beat.eof == 1 || beat.be == '1)});
    endrule

    // FIFO order keeps every frame's writes ahead of its descriptor. Publish
    // only when the final RAM request is accepted, even under backpressure.
    function Action commitPayloadWrite(RxBufferWritePlan plan);
        action
            let write = BRAMRequest{write:True, responseOnWrite:False,
                address:plan.address, datain:plan.data};
            if (plan.odd) oddPayload.portA.request.put(write);
            else evenPayload.portA.request.put(write);
        endaction
    endfunction
    rule issuePayloadWrite(!payloadWriteQ.first.publishFrame);
        commitPayloadWrite(payloadWriteQ.first);
        payloadWriteQ.deq;
    endrule
    rule issuePayloadWriteAndFrame(payloadWriteQ.first.publishFrame);
        commitPayloadWrite(payloadWriteQ.first);
        frameQ.enq(frameReadyQ.first);
        frameReadyQ.deq;
        payloadWriteQ.deq;
    endrule

    // The head stays fixed until commit. Freeze only new uses of that slot;
    // unrelated slots can continue while its validated reads drain.
    rule beginRelease(!releasing && releaseQ.notEmpty);
        releaseTag <= releaseQ.first.tag;
        releasing <= True;
    endrule

    rule prepareRelease(releasing && !releasePrepared && slotReads[releaseTag.slot] == 0);
        let tag = releaseTag;
        releaseValid <= tag.lane == lane && occupied[tag.slot] == 1
            && generations[tag.slot] == tag.generation;
        releasePrepared <= True;
    endrule

    (* descending_urgency = "releaseSlot, forwardReadError, forwardIngressError, assemble, loadAllocationGeneration, selectAllocation" *)
    rule releaseSlot(releasing && releasePrepared);
        releasing <= False;
        releasePrepared <= False;
        let tag = releaseTag;
        releaseQ.deq;
        allocationSelected <= False;
        allocationReady <= False;
        Bool validTag = releaseValid;
        if (validTag) begin
            Bit#(RxPayloadSlots) nextOccupied = occupied;
            nextOccupied[tag.slot] = 0;
            occupied <= nextOccupied;
            for (Integer i = 0; i < valueOf(RxPayloadSlots); i = i + 1)
                if (tag.slot == fromInteger(i)) begin
                    generations[i] <= generations[i] + 1;
                    slotBeats[i] <= 0;
                end
        end
        else
            errorQ.enq(RxError{qpn:0, psn:0, code:RX_BUFFER_BAD_TAG});
    endrule

    rule forwardReadError;
        errorQ.enq(readErrorQ.first);
        readErrorQ.deq;
    endrule

    rule forwardIngressError;
        errorQ.enq(ingressErrorQ.first);
        ingressErrorQ.deq;
    endrule

    rule assemble((!releasing || (active ? currentSlot : allocationSlot) != releaseTag.slot)
            && (active || inQ.first.beat.sof == 0
            || (allocationReady && allocationAvailable)));
        let checked = inQ.first;
        let beat = checked.beat;
        Bool haveFree = allocationReady && allocationAvailable;
        RxPayloadSlot freeSlot = allocationSlot;
        Bool starts = beat.sof == 1;
        Bool canConsume = active || !starts || haveFree;
        if (canConsume) begin
            inQ.deq;
            if (!active && !starts)
                ingressErrorQ.enq(RxError{qpn:0, psn:0, code:RX_BAD_FRAME});
            else begin
                Bool abandoned = starts && active;
                RxPayloadSlot slot = starts ? (active ? currentSlot : freeSlot) : currentSlot;
                RxPayloadGeneration generation = starts
                    ? (active ? generations[slot] + 1 : allocationGeneration)
                    : currentGeneration;
                Bit#(9) index = starts ? 0 : wordIndex;
                Bit#(14) total = (starts ? 0 : byteCount) + zeroExtend(checked.validBytes);
                Bool validBeat = checked.validEncoding
                    && index < fromInteger(rxBufferMaxFrameBeats)
                    && (starts || rxBufferBytesFit(byteBudget, checked.validBytes));
                Bool validNow = (starts ? True : frameValid) && validBeat;
                Bit#(256) h0 = starts ? 0 : header0;
                Bit#(256) h1 = starts ? 0 : header1;
                Bit#(256) h2 = starts ? 0 : header2;
                if (index == 0) h0 = beat.data;
                if (index == 1) h1 = beat.data;
                if (index == 2) h2 = beat.data;
                if (index < fromInteger(rxBufferMaxFrameBeats)) begin
                    payloadWriteQ.enq(RxBufferWritePlan{
                        address:rxBufferBankAddress(slot, index), data:beat.data,
                        odd:index[0] == 1, publishFrame:beat.eof == 1 && validNow});
                end

                Bit#(16) slotMask = starts && !active
                    ? allocationMask : (16'b1 << currentSlot);
                Bit#(RxPayloadSlots) nextOccupied = occupied | (starts ? slotMask : 0);
                Bool writeGeneration = starts;
                Bool writeBeats = starts;
                Bit#(8) nextBeats = 0;
                if (beat.eof == 1) begin
                    if (validNow) begin
                        Bit#(8) beats = truncate(index + 1);
                        writeBeats = True;
                        nextBeats = beats;
                        frameReadyQ.enq(RxBufferedFrame{tag:RxPayloadTag{lane:lane,
                            slot:slot, generation:generation}, header0:h0,
                            header1:h1, header2:h2, bytes:truncate(total), beats:beats});
                    end
                    else begin
                        nextOccupied = nextOccupied & ~slotMask;
                        writeGeneration = True;
                    end
                    if (abandoned || !validNow)
                        ingressErrorQ.enq(RxError{qpn:0, psn:0, code:RX_BAD_FRAME});
                    active <= False;
                    frameValid <= True;
                    wordIndex <= 0;
                    byteCount <= 0;
                    byteBudget <= fromInteger(rxBufferMaxFrameBytes);
                end
                else begin
                    if (abandoned)
                        ingressErrorQ.enq(RxError{qpn:0, psn:0, code:RX_BAD_FRAME});
                    active <= True;
                    frameValid <= validNow;
                    currentSlot <= slot;
                    currentGeneration <= generation;
                    wordIndex <= index + 1;
                    byteCount <= total;
                    byteBudget <= (starts ? fromInteger(rxBufferMaxFrameBytes) : byteBudget)
                        - zeroExtend(checked.validBytes);
                    header0 <= h0;
                    header1 <= h1;
                    header2 <= h2;
                end
                // Keep each generation increment local to its slot instead of
                // feeding the selected counter back through every slot's mux.
                for (Integer i = 0; i < valueOf(RxPayloadSlots); i = i + 1) begin
                    if (writeGeneration && slotMask[i] == 1) begin
                        RxPayloadGeneration localGeneration = starts
                            ? (active ? generations[i] + 1 : generations[i])
                            : currentGeneration;
                        generations[i] <= beat.eof == 1 && !validNow
                            ? localGeneration + 1 : localGeneration;
                    end
                    if (writeBeats && slotMask[i] == 1)
                        slotBeats[i] <= nextBeats;
                end
                if (writeGeneration) begin
                    allocationSelected <= False;
                    allocationReady <= False;
                end
                occupied <= nextOccupied;
            end
        end
    endrule

    // Snapshot metadata before address arithmetic. A release waits for all
    // validated reads of its own slot before changing that slot's generation.
    rule snapshotRead(!releasing || readQ.first.tag.slot != releaseTag.slot);
        let request = readQ.first;
        readStarted.wset(request.tag.slot);
        readQ.deq;
        let tag = request.tag;
        readSnapshotQ.enq(RxBufferReadSnapshot{request:request,
            beats:slotBeats[tag.slot], validTag:tag.lane == lane
                && occupied[tag.slot] == 1
                && generations[tag.slot] == tag.generation});
    endrule

    rule prepareRead;
        let snapshot = readSnapshotQ.first;
        readSnapshotQ.deq;
        let request = snapshot.request;
        let tag = request.tag;
        Bool validTag = snapshot.validTag && request.wordIndex < snapshot.beats;
        Bit#(9) nextIndex = zeroExtend(request.wordIndex) + 1;
        Bool hasHigh = nextIndex < zeroExtend(snapshot.beats);
        Bool odd = request.wordIndex[0] == 1;
        Bit#(8) evenIndex = odd && hasHigh ? truncate(nextIndex) : request.wordIndex;
        readPlanQ.enq(RxBufferReadPlan{request:request, valid:validTag,
            hasHigh:hasHigh, odd:odd,
            evenAddress:rxBufferBankAddress(tag.slot, zeroExtend(evenIndex)),
            oddAddress:rxBufferBankAddress(tag.slot, zeroExtend(request.wordIndex))});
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
        readFinished.wset(plan.request.tag.slot);
        readPendingQ.deq;
        readResponseQ.enq(RxPayloadReadResponse{tag:plan.request.tag,
            wordIndex:plan.request.wordIndex, low:0, high:0, valid:False});
    endrule

    rule captureRead(readPendingQ.first.valid);
        let plan = readPendingQ.first;
        readFinished.wset(plan.request.tag.slot);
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
