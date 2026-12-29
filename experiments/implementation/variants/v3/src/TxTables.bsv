package TxTables;

import Assert :: *;
import FIFOF :: *;
import Vector :: *;

import CommonTypes :: *;
import TxMvpTypes :: *;
import TxPacketCountPipeline :: *;

typedef struct {
    SlotQueryResp response;
} ReadPendingSlotQueryResp deriving(Bits, Eq, FShow);

interface SlotTableIfc;
    interface ServerP#(SlotQueryReq, SlotQueryResp) query;
    interface ServerP#(SlotCfgReq, TxCfgResp) cfg;
endinterface

module mkSlotTable(SlotTableIfc);
    // Backing state.
    Vector#(16, Reg#(PayloadSlot)) entries <- replicateM(mkReg(unpack(0)));

    // Data-plane query service: request and ordered response.
    FIFOF#(SlotQueryReq) queryReqQ <- mkSizedFIFOF(4);
    FIFOF#(SlotQueryResp) queryRespQ <- mkSizedFIFOF(4);

    // V3: two explicit registered full-response snapshots follow the
    // production indexed read. They carry the complete response, not a tag.
    FIFOF#(ReadPendingSlotQueryResp) snapshotQ <- mkSizedFIFOF(4);
    FIFOF#(ReadPendingSlotQueryResp) snapshotStage1 <- mkSizedFIFOF(4);
    FIFOF#(ReadPendingSlotQueryResp) snapshotStage2 <- mkSizedFIFOF(4);
    rule registerSnapshot1;
        snapshotStage1.enq(snapshotQ.first);
        snapshotQ.deq;
    endrule
    rule registerSnapshot2;
        snapshotStage2.enq(snapshotStage1.first);
        snapshotStage1.deq;
    endrule
    rule emitRegisteredSnapshot;
        queryRespQ.enq(snapshotStage2.first.response);
        snapshotStage2.deq;
    endrule

    // Control-plane configuration service: request and commit response.
    FIFOF#(SlotCfgReq) cfgReqQ <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) cfgRespQ <- mkSizedFIFOF(2);

    rule handleQuery;
        let req = queryReqQ.first;
        TxSlotIndex index = truncate(req.slotId);
        dynamicAssert(req.slotId < 18'd16, "TX MVP slot index out of range");
        dynamicAssert(entries[index].valid == 1, "TX MVP queried invalid slot");
        queryReqQ.deq;
        snapshotQ.enq(ReadPendingSlotQueryResp { response: SlotQueryResp {
            slotId: req.slotId, entry: entries[index]
        } });
    endrule

    rule handleConfig;
        let req = cfgReqQ.first;
        cfgReqQ.deq;
        entries[req.index] <= req.entry;
        cfgRespQ.enq(TxCfgResp { success: 1 });
    endrule

    interface query = toServerP(toPipeIn(queryReqQ), toPipeOut(queryRespQ));
    interface cfg = toServerP(toPipeIn(cfgReqQ), toPipeOut(cfgRespQ));
endmodule

typedef struct {
    MrQueryResp response;
} ReadPendingMrQueryResp deriving(Bits, Eq, FShow);

interface MrTableIfc;
    interface ServerP#(MrQueryReq, MrQueryResp) query;
    interface ServerP#(MrCfgReq, TxCfgResp) cfg;
endinterface

module mkMrTable(MrTableIfc);
    // Backing state.
    Vector#(16, Reg#(MrEntry)) entries <- replicateM(mkReg(unpack(0)));

    // Data-plane query service: request and ordered response.
    FIFOF#(MrQueryReq) queryReqQ <- mkSizedFIFOF(4);
    FIFOF#(MrQueryResp) queryRespQ <- mkSizedFIFOF(4);

    // V3: two explicit registered full-response snapshots follow the
    // production indexed read. They carry the complete response, not a tag.
    FIFOF#(ReadPendingMrQueryResp) snapshotQ <- mkSizedFIFOF(4);
    FIFOF#(ReadPendingMrQueryResp) snapshotStage1 <- mkSizedFIFOF(4);
    FIFOF#(ReadPendingMrQueryResp) snapshotStage2 <- mkSizedFIFOF(4);
    rule registerSnapshot1;
        snapshotStage1.enq(snapshotQ.first);
        snapshotQ.deq;
    endrule
    rule registerSnapshot2;
        snapshotStage2.enq(snapshotStage1.first);
        snapshotStage1.deq;
    endrule
    rule emitRegisteredSnapshot;
        queryRespQ.enq(snapshotStage2.first.response);
        snapshotStage2.deq;
    endrule

    // Control-plane configuration service: request and commit response.
    FIFOF#(MrCfgReq) cfgReqQ <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) cfgRespQ <- mkSizedFIFOF(2);

    rule handleQuery;
        let req = queryReqQ.first;
        TxMrLookupIndex logicalIndex = txLocalLkeyMrIndex(req.localLkey);
        Bit#(4) physicalIndex = truncate(logicalIndex);
        dynamicAssert(logicalIndex < 13'd16, "TX MVP MR index out of range");
        dynamicAssert(entries[physicalIndex].valid == 1, "TX MVP queried invalid MR");
        queryReqQ.deq;
        snapshotQ.enq(ReadPendingMrQueryResp { response: MrQueryResp {
            localLkey: req.localLkey, entry: entries[physicalIndex]
        } });
    endrule

    rule handleConfig;
        let req = cfgReqQ.first;
        Bit#(4) physicalIndex = truncate(req.index);
        dynamicAssert(req.index < 13'd16, "TX MVP MR config index out of range");
        cfgReqQ.deq;
        entries[physicalIndex] <= req.entry;
        cfgRespQ.enq(TxCfgResp { success: 1 });
    endrule

    interface query = toServerP(toPipeIn(queryReqQ), toPipeOut(queryRespQ));
    interface cfg = toServerP(toPipeIn(cfgReqQ), toPipeOut(cfgRespQ));
endmodule

interface QpStateIfc;
    interface ServerP#(QpReserveReq, QpReserveResp) reserve;
    interface ServerP#(QpCfgReq, TxCfgResp) cfg;
endinterface

module mkQpState(QpStateIfc);
    // Backing state: immutable QP configuration plus mutable TX PSN state.
    Vector#(4, Reg#(QpEntry)) entries <- replicateM(mkReg(unpack(0)));
    Vector#(4, Reg#(TxPsn)) nextPsn <- replicateM(mkReg(0));

    // Data-plane reservation service: request and ordered response.
    FIFOF#(QpReserveReq) reserveReqQ <- mkSizedFIFOF(4);
    FIFOF#(QpReserveResp) reserveRespQ <- mkSizedFIFOF(4);

    // Control-plane configuration service: request and commit response.
    FIFOF#(QpCfgReq) cfgReqQ <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) cfgRespQ <- mkSizedFIFOF(2);

    let packetCounts <- mkQpPacketCountPipeline;
    // Configuration cannot overtake an issued reservation, including requests
    // together; fewer than 256 requests can reside in this bounded pipeline.
    Reg#(Bit#(8)) issued <- mkReg(0);
    Reg#(Bit#(8)) committed <- mkReg(0);

    rule handleReserve (!cfgReqQ.notEmpty);
        let req = reserveReqQ.first;
        TxQpIndex index = truncate(req.qpn);
        QpEntry entry = entries[index];
        dynamicAssert(req.qpn < 24'd4, "TX MVP QPN out of range");
        dynamicAssert(entry.valid == 1, "TX MVP queried invalid QP");
        dynamicAssert(txPmtuIsValid(entry.pmtu), "TX MVP invalid PMTU");
        reserveReqQ.deq;
        packetCounts.request.enq(QpCountReq {
            qpn: req.qpn, pmtu: entry.pmtu, len: req.len,
            mrcProfile: req.mrcProfile
        });
        issued <= issued + 1;
    endrule

    rule commitReserve;
        let result = packetCounts.response.first;
        TxQpIndex index = truncate(result.qpn);
        TxPsn firstPsn = nextPsn[index];
        packetCounts.response.deq;
        reserveRespQ.enq(QpReserveResp {
            qpn: result.qpn,
            pmtu: result.pmtu,
            startPsn: firstPsn,
            psnCount: result.count
        });
        nextPsn[index] <= firstPsn + zeroExtend(result.count);
        committed <= committed + 1;
    endrule

    rule handleConfig (issued == committed);
        let req = cfgReqQ.first;
        cfgReqQ.deq;
        entries[req.index] <= req.entry;
        nextPsn[req.index] <= req.entry.initialPsn;
        cfgRespQ.enq(TxCfgResp { success: 1 });
    endrule

    interface reserve = toServerP(toPipeIn(reserveReqQ), toPipeOut(reserveRespQ));
    interface cfg = toServerP(toPipeIn(cfgReqQ), toPipeOut(cfgRespQ));
endmodule

typedef struct {
    PgtQueryResp response;
} ReadPendingPgtQueryResp deriving(Bits, Eq, FShow);

interface PgtTableIfc;
    interface ServerP#(PgtQueryReq, PgtQueryResp) query;
    interface ServerP#(PgtCfgReq, TxCfgResp) cfg;
endinterface

module mkPgtTable(PgtTableIfc);
    // Backing state.
    Vector#(128, Reg#(PteEntry)) entries <- replicateM(mkReg(unpack(0)));

    // Data-plane query service: request and ordered response.
    FIFOF#(PgtQueryReq) queryReqQ <- mkSizedFIFOF(4);
    FIFOF#(PgtQueryResp) queryRespQ <- mkSizedFIFOF(4);

    // V3: two explicit registered full-response snapshots follow the
    // production indexed read. They carry the complete response, not a tag.
    FIFOF#(ReadPendingPgtQueryResp) snapshotQ <- mkSizedFIFOF(4);
    FIFOF#(ReadPendingPgtQueryResp) snapshotStage1 <- mkSizedFIFOF(4);
    FIFOF#(ReadPendingPgtQueryResp) snapshotStage2 <- mkSizedFIFOF(4);
    rule registerSnapshot1;
        snapshotStage1.enq(snapshotQ.first);
        snapshotQ.deq;
    endrule
    rule registerSnapshot2;
        snapshotStage2.enq(snapshotStage1.first);
        snapshotStage1.deq;
    endrule
    rule emitRegisteredSnapshot;
        queryRespQ.enq(snapshotStage2.first.response);
        snapshotStage2.deq;
    endrule

    // Control-plane configuration service: request and commit response.
    FIFOF#(PgtCfgReq) cfgReqQ <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) cfgRespQ <- mkSizedFIFOF(2);

    rule handleQuery;
        let req = queryReqQ.first;
        TxPteIndex index = truncate(req.pteIndex);
        dynamicAssert(req.pteIndex < 64'd128, "TX MVP PGT index out of range");
        dynamicAssert(entries[index].valid == 1, "TX MVP queried invalid PTE");
        queryReqQ.deq;
        snapshotQ.enq(ReadPendingPgtQueryResp { response: PgtQueryResp {
            pteIndex: req.pteIndex, entry: entries[index]
        } });
    endrule

    rule handleConfig;
        let req = cfgReqQ.first;
        cfgReqQ.deq;
        entries[req.index] <= req.entry;
        cfgRespQ.enq(TxCfgResp { success: 1 });
    endrule

    interface query = toServerP(toPipeIn(queryReqQ), toPipeOut(queryRespQ));
    interface cfg = toServerP(toPipeIn(cfgReqQ), toPipeOut(cfgRespQ));
endmodule

endpackage
