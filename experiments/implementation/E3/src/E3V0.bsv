// E3 V0: real full-WQE fetch/decode for the frozen first-party 128-byte schema.
// Experiment-local ownership: WQE request_id/start_psn and resolved addresses
// bypass compact QP reservation only here. Production M0MessageAdapter/M1/M2/M3
// are unchanged. Truncated SHA-256 metadata is NOT verified; equivalence scope
// explicitly excludes both digest checks.
package E3V0;
import Assert::*;
import FIFOF::*;
import Vector::*;
import CommonTypes::*;
import TxMvpTypes::*;

interface E3V0Ifc;
    interface PipeIn#(Bit#(64)) wqeAddressIn;
    interface PipeOut#(Bit#(64)) wqeReadReqOut;
    interface PipeIn#(E3V0ReadResp) wqeReadRespIn;
    interface PipeOut#(TxDmaReadRequest) requestOut;
endinterface

typedef struct { Bit#(4) index; Bit#(64) data; } E3V0ReadResp deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(16) requestId;
    TxQpn qpn;
    TxSlotId slotId;
    Bit#(4) debugSeq;
    TxLength len;
    Bit#(3) pmtu;
    TxPsn startPsn;
    Bit#(64) remoteAddr;
    Bit#(32) remoteKey;
    Bit#(64) localAddr;
} WqeItem deriving(Bits, Eq, FShow);

function TxPsnCount v0PacketCount(TxLength len, Bit#(3) pmtu);
    TxLength firstLimit = pmtu == 0 ? 228 : pmtu == 1 ? 484 : pmtu == 2 ? 996 : pmtu == 3 ? 2020 : 4068;
    TxLength continuationLimit = pmtu == 0 ? 244 : pmtu == 1 ? 500 : pmtu == 2 ? 1012 : pmtu == 3 ? 2036 : 4084;
    if (len <= firstLimit) begin
        return 1;
    end else begin
        return 1 + truncate((len - firstLimit + continuationLimit - 1) / continuationLimit);
    end
endfunction

(* synthesize *)
module mkE3V0(E3V0Ifc);
    FIFOF#(E3V0ReadResp) responseQ <- mkSizedFIFOF(2);
    FIFOF#(E3V0ReadResp) readRespQ <- mkSizedFIFOF(2);
    FIFOF#(Bit#(64)) addressQ <- mkSizedFIFOF(2);
    FIFOF#(Bit#(64)) readReqQ <- mkSizedFIFOF(2);
    FIFOF#(WqeItem) decodedQ <- mkSizedFIFOF(2);
    FIFOF#(TxDmaReadRequest) requestQ <- mkSizedFIFOF(2);
    Vector#(16, Reg#(Bit#(64))) words <- replicateM(mkReg(0));
    Reg#(Bool) active <- mkReg(False);
    Reg#(Bool) decodeReady <- mkReg(False);
    Reg#(Bool) decoded <- mkReg(False);
    Reg#(Bool) fetchDone <- mkReg(False);
    Reg#(Bit#(4)) capturedWords <- mkReg(0);
    Reg#(Bool) captureComplete <- mkReg(False);
    Reg#(Bool) issueComplete <- mkReg(False);
    Reg#(Bit#(64)) currentAddress <- mkReg(0);
    Reg#(Bit#(4)) issueIndex <- mkReg(0);
    Reg#(Bit#(4)) receiveIndex <- mkReg(0);

    // One fetch is active at a time. decodeReady holds the completed words
    // until decodeWqe consumes them; decodedQ retains the semantic item while
    // the independent burst engine emits its requests. A later fetch may then
    // overlap burst emission without reusing any live words or item state.
    rule startFetch(addressQ.notEmpty && !active && !decodeReady);
        currentAddress <= addressQ.first;
        issueIndex <= 0;
        receiveIndex <= 0;
        capturedWords <= 0;
        captureComplete <= False;
        fetchDone <= False;
        issueComplete <= False;
        active <= True;
        decoded <= False;
        addressQ.deq;
    endrule

    // Address ownership is retained in currentAddress until every response is
    // captured. Requests may queue, but no new WQE starts while one is in flight.
    rule issueRead(active && !issueComplete && readReqQ.notFull);
        readReqQ.enq(currentAddress + (zeroExtend(issueIndex) << 3));
        if (issueIndex == 15) begin issueIndex <= 0; issueComplete <= True; end
        else issueIndex <= issueIndex + 1;
    endrule

    // This frontend defines ordered, exactly-once word responses. A mismatched
    // index fails stopped instead of silently assembling a different WQE.
    rule captureRead(active && readRespQ.notFull);
        dynamicAssert(readRespQ.first.index == receiveIndex, "E3_V0_FETCH_ORDER");
        words[receiveIndex] <= readRespQ.first.data;
        capturedWords <= receiveIndex + 1;
        if (receiveIndex == 15) captureComplete <= True;
        readRespQ.deq;
        if (receiveIndex == 15) begin
            receiveIndex <= 0;
            decodeReady <= True;
            active <= False;
            fetchDone <= True;
        end else receiveIndex <= receiveIndex + 1;
    endrule

    rule decodeWqe(fetchDone && captureComplete && !active && !decoded && decodedQ.notFull);
        let w = words;
        dynamicAssert(w[0][31:0] == 32'h5751524F, "E3_V0_BAD_MAGIC");
        dynamicAssert(w[0][39:32] == 8'd1, "E3_V0_BAD_VERSION");
        dynamicAssert(w[0][63:40] == 0, "E3_V0_BAD_FLAGS");
        dynamicAssert(w[2][63:53] == 0 && w[3][63:56] == 0, "E3_V0_RESERVED");
        for (Integer i = 8; i < 16; i = i + 1)
            dynamicAssert(w[i] == 0, "E3_V0_RESERVED_TAIL");
        WqeItem item;
        item.requestId = w[1][57:42];
        item.qpn = zeroExtend(w[1][23:0]);
        item.slotId = w[1][41:24];
        item.debugSeq = w[1][61:58];
        item.len = truncate(w[2][31:0]);
        item.pmtu = w[2][34:32];
        item.startPsn = w[3][23:0];
        item.remoteAddr = w[4];
        item.remoteKey = w[3][55:24];
        item.localAddr = w[5];
        dynamicAssert(item.qpn < 4, "E3_V0_QPN_RANGE");
        dynamicAssert(item.slotId < 16, "E3_V0_SLOT_RANGE");
        dynamicAssert(item.pmtu <= 4 && item.len != 0 && item.len <= 25'h1000000, "E3_V0_RANGE");
        Bit#(18) actualCount = zeroExtend(w[2][52:35]);
        Bit#(18) expectedCount = zeroExtend(v0PacketCount(item.len, item.pmtu));
        dynamicAssert(actualCount == expectedCount, "E3_V0_PSN_COUNT");
        decodedQ.enq(item);
        decodeReady <= False;
        decoded <= True;
    endrule

    Reg#(Bool) burstActive <- mkReg(False);
    Reg#(WqeItem) burstItem <- mkReg(unpack(0));
    Reg#(TxLength) burstOffset <- mkReg(0);
    Reg#(TxDmaSeq) burstSeq <- mkReg(0);
    rule loadBurst(!burstActive && decodedQ.notEmpty);
        burstItem <= decodedQ.first;
        burstOffset <= 0;
        burstSeq <= 0;
        burstActive <= True;
        decodedQ.deq;
    endrule
    rule emitBurst(burstActive && requestQ.notFull);
        let item = burstItem;
        Bit#(64) address = item.localAddr + zeroExtend(burstOffset);
        Bit#(11) lowOffset = zeroExtend(address[9:0]);
        Bit#(11) limit = address[11:10] == 3 ? 11'd1024 - lowOffset : 11'd1024;
        TxLength remaining = item.len - burstOffset;
        TxLength burstLen = remaining <= zeroExtend(limit) ? remaining : zeroExtend(limit);
        TxLength nextOffset = burstOffset + burstLen;
        Bool last = nextOffset == item.len;
        requestQ.enq(TxDmaReadRequest {
            requestId: item.requestId, qpn: item.qpn, slotId: item.slotId,
            debugSeq: item.debugSeq, pmtu: item.pmtu, startPsn: item.startPsn,
            psnCount: v0PacketCount(item.len, item.pmtu), messageLength: item.len,
            mrcProfile: False, dmaSeq: burstSeq, physicalAddr: address,
            remoteAddr: item.remoteAddr + zeroExtend(burstOffset), len: burstLen,
            remoteKey: item.remoteKey, isFirst: pack(burstOffset == 0), isLast: pack(last)
        });
        burstOffset <= nextOffset;
        if (last) begin burstActive <= False; burstSeq <= 0; end
        else burstSeq <= burstSeq + 1;
    endrule

    rule acceptReadResponse(readRespQ.notFull);
        readRespQ.enq(responseQ.first);
        responseQ.deq;
    endrule

    interface wqeAddressIn = toPipeIn(addressQ);
    interface wqeReadReqOut = toPipeOut(readReqQ);
    interface wqeReadRespIn = toPipeIn(responseQ);
    interface requestOut = toPipeOut(requestQ);
endmodule
endpackage
