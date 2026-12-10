package PacketByteAligner;

import Assert :: *;
import FIFOF :: *;
import CommonTypes :: *;
import TxTypes :: *;

typedef struct {
    Bit#(8) need;
    TxLength offset;
    Bool crossesBeat;
    Bool consumeHead;
    Bool consumeBoth;
    PacketPayloadBeat meta;
} PacketAlignmentRequest deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(2016) data;
    Bit#(5) shift;
    PacketPayloadBeat meta;
} AlignmentLow deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(1920) data;
    Bit#(3) shift;
    PacketPayloadBeat meta;
} AlignmentHigh deriving(Bits, Eq, FShow);

// The framed input requires a nonzero prefix keep. Encode its single 1->0
// transition with a parallel OR tree instead of a 128-bit population count.
function Bit#(8) prefixByteCount(Bit#(128) keep);
    Bit#(8) count = 0;
    for (Integer i = 0; i < 128; i = i + 1) begin
        Bool last = False;
        if (i == 127)
            last = keep[i] == 1;
        else
            last = keep[i] == 1 && keep[i+1] == 0;
        count = count | (last ? fromInteger(i+1) : 0);
    end
    return count;
endfunction

function Bit#(128) packetKeep128(Bit#(8) bytes);
    Bit#(128) keep = 0;
    for (Integer i = 0; i < 128; i = i + 1)
        keep[i] = pack(fromInteger(i) < bytes);
    return keep;
endfunction

interface PacketByteAlignerIfc;
    interface PipeIn#(MessagePayloadBeat) payloadIn;
    interface PipeIn#(PacketAlignmentRequest) requestIn;
    interface PipeOut#(PacketPayloadBeat) payloadOut;
endinterface

(* synthesize *)
module mkPacketByteAligner(PacketByteAlignerIfc);
    Reg#(MessagePayloadBeat) qHead <- mkRegU;
    Reg#(MessagePayloadBeat) qTail <- mkRegU;
    Reg#(MessagePayloadBeat) qSpare <- mkRegU;
    Reg#(Bit#(8)) headBytes <- mkReg(0);
    Reg#(Bit#(8)) tailBytes <- mkReg(0);
    Reg#(Bit#(8)) spareBytes <- mkReg(0);
    Reg#(Bool) qHeadV <- mkReg(False);
    Reg#(Bool) qTailV <- mkReg(False);
    Reg#(Bool) qSpareV <- mkReg(False);
    Wire#(Maybe#(MessagePayloadBeat)) enqReq <- mkDWire(tagged Invalid);
    Wire#(Bool) deqReq <- mkDWire(False);
    Wire#(Bool) deq2Req <- mkDWire(False);

    FIFOF#(PacketAlignmentRequest) requests <- mkSizedFIFOF(2);
    FIFOF#(AlignmentLow) lowQ <- mkSizedFIFOF(2);
    FIFOF#(AlignmentHigh) highQ <- mkSizedFIFOF(2);
    FIFOF#(PacketPayloadBeat) outputQ <- mkSizedFIFOF(2);

    // A spare beat permits enqueue + head rotation without a combinational
    // ready path. Two entries alone would halve throughput at nonzero offsets.
    rule commitQueue;
        case (enqReq) matches
            tagged Valid .v: begin
                let bytes = prefixByteCount(v.keep);
                if (deq2Req) begin
                    qHead <= v;
                    headBytes <= bytes;
                    qHeadV <= True;
                    qTailV <= False;
                    qSpareV <= False;
                end else if (deqReq) begin
                    if (qTailV) begin
                        qHead <= qTail;
                        headBytes <= tailBytes;
                        qHeadV <= True;
                        qTail <= v;
                        tailBytes <= bytes;
                        qTailV <= True;
                    end else begin
                        qHead <= v;
                        headBytes <= bytes;
                        qHeadV <= True;
                        qTailV <= False;
                    end
                    qSpareV <= False;
                end else if (!qHeadV) begin
                    qHead <= v;
                    headBytes <= bytes;
                    qHeadV <= True;
                end else if (!qTailV) begin
                    qTail <= v;
                    tailBytes <= bytes;
                    qTailV <= True;
                end else begin
                    qSpare <= v;
                    spareBytes <= bytes;
                    qSpareV <= True;
                end
            end
            tagged Invalid: begin
                if (deq2Req) begin
                    qHead <= qSpare;
                    headBytes <= spareBytes;
                    qHeadV <= qSpareV;
                    qTailV <= False;
                    qSpareV <= False;
                end else if (deqReq) begin
                    qHead <= qTail;
                    headBytes <= tailBytes;
                    qHeadV <= qTailV;
                    qTail <= qSpare;
                    tailBytes <= spareBytes;
                    qTailV <= qSpareV;
                    qSpareV <= False;
                end
            end
        endcase
    endrule

    // Request-side address arithmetic is already registered. The input queue
    // control therefore depends only on valid bits and predecoded beat crosses.
    rule alignLow (qHeadV && (!requests.first.crossesBeat || qTailV));
        let req = requests.first;
        Bit#(7) readOffset = truncate(req.offset);
        Bit#(8) nextOffset = zeroExtend(readOffset) + req.need;
        Bit#(9) supply = zeroExtend(headBytes)
            + (qTailV ? zeroExtend(tailBytes) : 0) - zeroExtend(readOffset);
        dynamicAssert(supply >= zeroExtend(req.need),
            "M2 pipelined aligner request exceeds supply");
        dynamicAssert(req.need != 0 && req.need <= 128,
            "M2 pipelined aligner request size invalid");
        dynamicAssert(qHead.requestId == req.meta.requestId,
            "M2 payload requestId mismatch");
        dynamicAssert(qHead.messageOffset + zeroExtend(readOffset) == req.offset,
            "M2 payload messageOffset mismatch");
        if (nextOffset > headBytes) begin
            dynamicAssert(qHead.messageEop == 0 && qTailV,
                "M2 request crosses message boundary or missing tail");
            dynamicAssert(qTail.requestId == req.meta.requestId &&
                qTail.messageOffset == qHead.messageOffset + zeroExtend(headBytes),
                "M2 payload stream has an offset gap");
        end
        Bit#(2048) window = {qTail.data, qHead.data};
        Bit#(5) shift = zeroExtend(readOffset[1:0]) << 3;
        lowQ.enq(AlignmentLow {
            data: truncate(window >> shift), shift: readOffset[6:2], meta: req.meta
        });
        if (req.consumeBoth)
            deq2Req <= True;
        else if (req.consumeHead)
            deqReq <= True;
        dynamicAssert(req.consumeHead == (nextOffset >= headBytes),
            "M2 context length does not match framed payload");
        dynamicAssert(!req.consumeBoth ||
            (qTailV && nextOffset - headBytes == tailBytes),
            "M2 final request does not consume the complete tail");
        requests.deq;
    endrule

    rule alignMiddle;
        let v = lowQ.first;
        Bit#(7) shift = zeroExtend(v.shift[1:0]) << 5;
        highQ.enq(AlignmentHigh {
            data: truncate(v.data >> shift), shift: v.shift[4:2], meta: v.meta
        });
        lowQ.deq;
    endrule

    rule alignHigh;
        let v = highQ.first;
        Bit#(10) shift = zeroExtend(v.shift) << 7;
        PacketPayloadBeat result = v.meta;
        result.data = truncate(v.data >> shift);
        outputQ.enq(result);
        highQ.deq;
    endrule

    interface PipeIn payloadIn;
        method Action enq(MessagePayloadBeat v) if (!qSpareV);
            dynamicAssert(isPrefixKeep128(v.keep),
                "M2 input keep must be non-zero and prefix-contiguous");
            dynamicAssert(v.messageSop == pack(v.messageOffset == 0),
                "M2 input SOP does not match message offset");
            dynamicAssert(v.messageEop == 1 || v.keep == '1,
                "M2 non-EOP input beat must be full width");
            enqReq <= tagged Valid v;
        endmethod
        method Bit#(1) notFull = pack(!qSpareV);
    endinterface
    interface requestIn = toPipeIn(requests);
    interface payloadOut = toPipeOut(outputQ);
endmodule

endpackage
