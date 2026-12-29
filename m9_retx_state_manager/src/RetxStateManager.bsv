package RetxStateManager;

import Vector::*;
import FIFOF::*;
import Assert::*;
import DReg::*;
import RetxTypes::*;
import CommonTypes::*;

// ---------------------------------------------------------------------------
// m9: SQ Scoreboard, WQE Record and snapshot authority.
// Functional MVP model: 4 QP x 16 PSN window, 64 records, 64 packet journals.
// ---------------------------------------------------------------------------

typedef struct {
    Bool valid;
    Bit#(32) handle;
    Bit#(24) qpn;
    Bit#(24) destQpn;
    Bit#(16) epoch;
    Bit#(16) requestId;
    Bit#(24) psnBase;
    Bit#(18) psnCount;
    Bit#(18) packetCount;
    Bit#(18) remaining;
    Bit#(3) pmtu;
    Bit#(25) messageLen;
    Bit#(64) addr;
    Bit#(32) key;
    Bit#(8) opcode;
    Bit#(18) slotId;
    Bit#(2) wp;
    Bit#(2) ep;
    Bit#(16) mrcMsn;
    Bit#(1) msnValid;
    Bit#(2) state; // 0 free, 1 active, 2 complete
} Rec deriving(Bits, Eq, FShow);

typedef struct {
    Bool valid;
    Bit#(3) state; // 0 free,1 reserved,2 sent,3 sacked,4 cum-acked/reset-retiring
    Bit#(24) qpn;
    Bit#(24) destQpn;
    Bit#(16) epoch;
    Bit#(24) psn;
    Bit#(32) handle;
    Bit#(18) pidx;
    Bit#(32) replay;
    Bit#(25) msgOff;
    Bit#(13) plen;
    Bit#(25) msgLen;
    Bit#(64) addr;
    Bit#(32) key;
    Bit#(8) opcode;
    Bit#(3) pmtu;
    Bit#(18) slot;
    Bit#(2) wp;
    Bit#(2) ep;
    Bit#(16) msn;
    Bit#(1) msnValid;
    Bit#(1) first;
    Bit#(1) last;
    Bit#(16) reqId;
    Bit#(18) pcount;
} Jnl deriving(Bits, Eq, FShow);

typedef struct {
    Bool enabled;
    Bit#(24) qpn;
    Bit#(16) epoch;
    Bit#(24) ackPsn;
    Bit#(24) maxPsn;
    Bit#(32) sbGen;
    Bit#(1) nakValid;
    Bit#(7) nakCode;
    Bit#(24) nakPsn;
    Bit#(16) ooo;
} Qp deriving(Bits, Eq, FShow);

function Vector#(64, Rec) withRecordValidity(Vector#(64, Rec) data, Bit#(64) validMask);
    Vector#(64, Rec) entries = data;
    for (Integer k = 0; k < 64; k = k + 1) begin
        Rec r = data[k];
        r.valid = validMask[k] == 1;
        entries[k] = r;
    end
    return entries;
endfunction

function Vector#(64, Jnl) withJournalValidity(Vector#(64, Jnl) data,
                                             Vector#(64, Bit#(3)) states, Bit#(64) validMask);
    Vector#(64, Jnl) entries = data;
    for (Integer k = 0; k < 64; k = k + 1) begin
        Jnl j = data[k];
        j.valid = validMask[k] == 1;
        j.state = states[k];
        entries[k] = j;
    end
    return entries;
endfunction

interface RetxStateManagerIfc;
    method Action configureQp(RetxQpConfigHw cfg);
    method Action configureQpAt(Bit#(2) idx, RetxQpConfigHw cfg);
    method Action resetQp(Bit#(24) qpn);
    interface PipeIn#(RetxWqeRegisterHw) wqeRegisterIn;
    interface PipeOut#(RetxWqeRegisterRespHw) wqeRegisterRespOut;
    interface PipeIn#(RetxPacketReserveHw) packetReserveIn;
    interface PipeOut#(RetxPacketGrantHw) packetGrantOut;
    interface PipeIn#(RetxSentEventHw) sentEventIn;
    interface PipeIn#(RetxFeedbackEventHw) feedbackIn;
    interface PipeIn#(RetxSnapshotReqHw) snapshotReqIn;
    interface PipeOut#(RetxSnapshotHdrHw) snapshotHdrOut;
    interface PipeOut#(RetxHoleEntry) snapshotEntryOut;
    interface PipeIn#(RetxAdmissionReqHw) admissionReqIn;
    interface PipeOut#(RetxAdmissionGrantHw) admissionGrantOut;
    interface PipeOut#(RetxRecordTerminateHw) releaseOut;
    interface PipeOut#(Tuple2#(Bit#(32), Bit#(13))) replayAllocateOut;
    interface PipeOut#(Bit#(32)) replayRetireOut;
    interface PipeIn#(Bit#(32)) replayRetiredIn;
    interface PipeIn#(Bit#(32)) retryDoneIn;
    method Bool resetComplete(Bit#(24) qpn);
    method Bit#(16) debugAckQp(Bit#(2) idx);
endinterface

function Bool psnLE(Bit#(24) a, Bit#(24) b);
    return ((b - a) & 24'hFFFFFF) < 24'h800000;
endfunction

function Bool psnInWindow(Bit#(24) ackPsn, Bit#(24) psn);
    Bit#(24) d = psn - ackPsn;
    return d != 0 && d <= 16;
endfunction

function Maybe#(Bit#(6)) firstSetBit(Bit#(64) m, Integer i);
    Vector#(64, Maybe#(Bit#(6))) hits = newVector;
    for (Integer k = 0; k < 64; k = k + 1)
        hits[k] = k >= i && m[k] == 1 ? tagged Valid fromInteger(k) : tagged Invalid;
    for (Integer stride = 1; stride < 64; stride = stride * 2)
        for (Integer k = 0; k < 64; k = k + 2 * stride)
            hits[k] = isValid(hits[k]) ? hits[k] : hits[k + stride];
    return hits[0];
endfunction

function Vector#(4, Qp) disableQp(Vector#(4, Qp) qs, Bit#(24) qpn, Integer i);
    if (i >= 4) return qs;
    else begin
        Qp q = qs[i];
        Qp nq = q;
        if (q.qpn == qpn) nq.enabled = False;
        return disableQp(update(qs, fromInteger(i), nq), qpn, i + 1);
    end
endfunction

function Maybe#(Bit#(2)) findQp(Vector#(4, Qp) qps, Bit#(24) qpn, Integer i);
    if (i >= 4) return tagged Invalid;
    else if (qps[i].qpn == qpn) return tagged Valid fromInteger(i);
    else return findQp(qps, qpn, i + 1);
endfunction

function Bool isTerminal(Bit#(3) st);
    return st == 3 || st == 4;
endfunction

function Jnl ackJournal(Jnl j, Bit#(24) qpn, Bit#(16) epoch,
                        Bit#(24) ackPsn, Bit#(24) sackBase,
                        Bit#(128) bitmap, Bit#(16) validBits);
    Jnl n = j;
    if (j.valid && j.qpn == qpn && j.epoch == epoch) begin
        Bool cum = psnLE(j.psn, ackPsn);
        Bit#(24) off = j.psn - sackBase;
        Bool inCoverage = off < zeroExtend(validBits);
        Bool sack = inCoverage && bitmap[off[6:0]] == 1;
        if (cum) n.state = 4;
        else if (sack && j.state == 2) n.state = 3;
    end
    return n;
endfunction

function Vector#(64, Jnl) ackJournals(Vector#(64, Jnl) v, Integer i,
                                      Bit#(24) qpn, Bit#(16) epoch,
                                      Bit#(24) ackPsn, Bit#(24) sackBase,
                                      Bit#(128) bitmap, Bit#(16) validBits);
    if (i >= 64) return v;
    else begin
        Vector#(64, Jnl) nv = update(v, fromInteger(i),
            ackJournal(v[i], qpn, epoch, ackPsn, sackBase, bitmap, validBits));
        return ackJournals(nv, i + 1, qpn, epoch, ackPsn, sackBase, bitmap, validBits);
    end
endfunction

function Bit#(64) releaseMaskFor(Vector#(64, Jnl) old, Vector#(64, Jnl) nw, Integer i);
    if (i >= 64) return 0;
    else begin
        Bool newly = old[i].valid && old[i].state == 2 && isTerminal(nw[i].state);
        Bit#(64) rest = releaseMaskFor(old, nw, i + 1);
        return newly ? (rest | (1 << fromInteger(i))) : rest;
    end
endfunction

function Vector#(64, Rec) completeRecords(Vector#(64, Rec) rs, Bit#(24) qpn,
                                         Bit#(16) epoch, Bit#(24) ackPsn, Integer i);
    if (i >= 64) return rs;
    else begin
        Rec r = rs[i];
        Rec nr = r;
        if (r.valid && r.qpn == qpn && r.epoch == epoch) begin
            Bit#(24) lastPsn = r.psnBase + zeroExtend(r.packetCount) - 1;
            if (psnLE(lastPsn, ackPsn)) nr.state = 2;
        end
        return completeRecords(update(rs, fromInteger(i), nr), qpn, epoch, ackPsn, i + 1);
    end
endfunction

function Bit#(64) journalHits(Vector#(64, Jnl) v, Bit#(24) qpn,
                              Bit#(16) epoch, Bit#(24) psn);
    Bit#(64) hitMask = 0;
    for (Integer k = 0; k < 64; k = k + 1)
        hitMask[k] = pack(v[k].valid && v[k].qpn == qpn
                         && v[k].epoch == epoch && v[k].psn == psn);
    return hitMask;
endfunction

function Bit#(64) replayHandleHits(Vector#(64, Jnl) v, Bit#(32) handle);
    Bit#(64) hitMask = 0;
    for (Integer k = 0; k < 64; k = k + 1)
        hitMask[k] = pack(v[k].valid && v[k].replay == handle);
    return hitMask;
endfunction

function Vector#(64, Bit#(3)) markSentStates(Vector#(64, Bit#(3)) v, Maybe#(Bit#(6)) m);
    Vector#(64, Bit#(3)) nv = v;
    for (Integer k = 0; k < 64; k = k + 1)
        if (isValid(m) && fromMaybe(0, m) == fromInteger(k)) nv[k] = 2;
    return nv;
endfunction

function Qp applyFeedbackQp(Qp q, RetxFeedbackEventHw fb);
    Qp n = q;
    if (q.enabled && q.qpn == fb.qpn && q.epoch == fb.qpEpoch) begin
        if (psnLE(q.ackPsn, fb.ackPsn)) n.ackPsn = fb.ackPsn;
        n.sbGen = q.sbGen + 1;
        n.nakValid = fb.nakValid; n.nakCode = fb.nakCode;
        n.nakPsn = fb.nakPsn; n.ooo = fb.oooCount;
    end
    return n;
endfunction

function Vector#(4, Qp) applyFeedbackAll(Vector#(4, Qp) qs, RetxFeedbackEventHw fb, Integer i);
    if (i >= 4) return qs;
    else return applyFeedbackAll(update(qs, fromInteger(i),
        applyFeedbackQp(qs[i], fb)), fb, i + 1);
endfunction

function Vector#(4, Qp) applySentAll(Vector#(4, Qp) qs, RetxSentEventHw ev,
                                     Bool hit, Integer i);
    if (i >= 4) return qs;
    else begin
        Qp q = qs[i];
        Qp nq = q;
        if (hit && q.qpn == ev.qpn && q.epoch == ev.qpEpoch) begin
            nq.maxPsn = ev.psn;
            nq.sbGen = q.sbGen + 1;
        end
        return applySentAll(update(qs, fromInteger(i), nq), ev, hit, i + 1);
    end
endfunction

function Jnl fillFromRec(Jnl j, Rec r);
    Jnl n = j;
    n.destQpn = r.destQpn;
    n.addr = r.addr; n.key = r.key; n.opcode = r.opcode; n.pmtu = r.pmtu;
    n.slot = r.slotId; n.wp = r.wp; n.ep = r.ep; n.msn = r.mrcMsn;
    n.msnValid = r.msnValid; n.msgLen = r.messageLen;
    return n;
endfunction

function Jnl reservedJournal(RetxPacketReserveHw req, Rec record, Bit#(6) slot);
    Jnl j = Jnl { valid: True, state: 1, qpn: req.qpn,
        destQpn: 0, epoch: req.qpEpoch, psn: req.psn, handle: req.recordHandle,
        pidx: req.packetIndex, replay: {26'd1, slot}, msgOff: 0, plen: 0,
        msgLen: 0, addr: 0, key: 0, opcode: 0, pmtu: 0, slot: 0,
        wp: 0, ep: 0, msn: 0, msnValid: 0, first: 0, last: 0,
        reqId: req.requestId, pcount: req.packetCount };
    j = fillFromRec(j, record);
    j.msgOff = req.messageOffset;
    j.plen = req.payloadLength;
    j.opcode = req.opcode;
    j.first = req.first;
    j.last = req.last;
    return j;
endfunction

function Bit#(128) bitmapFor(Vector#(64, Jnl) js, Bit#(24) ackPsn, Bit#(24) sackBase,
                             Bit#(16) validBits, Integer i);
    if (i >= 64) return 0;
    else begin
        Bit#(128) rest = bitmapFor(js, ackPsn, sackBase, validBits, i + 1);
        Bit#(24) off = js[i].psn - sackBase;
        Bool inCov = off < zeroExtend(validBits);
        return (js[i].valid && js[i].state == 3 && inCov)
            ? (rest | (128'h1 << off[6:0])) : rest;
    end
endfunction

function Bit#(16) countState(Vector#(64, Jnl) js, Bit#(24) qpn, Bit#(16) epoch,
                             Bit#(3) st, Integer i);
    Vector#(64, Bit#(7)) counts = newVector;
    for (Integer k = 0; k < 64; k = k + 1)
        counts[k] = (k >= i && js[k].valid && js[k].qpn == qpn
                      && js[k].epoch == epoch && js[k].state == st) ? 1 : 0;
    // Six reduction levels instead of a serial chain of 64 wide additions.
    for (Integer stride = 1; stride < 64; stride = stride * 2)
        for (Integer k = 0; k < 64; k = k + 2 * stride)
            counts[k] = counts[k] + counts[k + stride];
    return zeroExtend(counts[0]);
endfunction

// Three-entry control FIFO implemented with registers, not inferred RAM.
module mkRetxSmallQueue3(FIFOF#(t)) provisos(Bits#(t, width));
    Vector#(3, Reg#(t)) data <- replicateM(mkRegU);
    Reg#(Bit#(2)) readPtr <- mkReg(0);
    Reg#(Bit#(2)) writePtr <- mkReg(0);
    Reg#(Bit#(2)) count <- mkReg(0);

    method Action enq(t value) if (count < 3);
        data[writePtr] <= value;
        writePtr <= writePtr == 2 ? 0 : writePtr + 1;
        count <= count + 1;
    endmethod
    method Action deq if (count != 0);
        readPtr <= readPtr == 2 ? 0 : readPtr + 1;
        count <= count - 1;
    endmethod
    method t first if (count != 0);
        return data[readPtr];
    endmethod
    method Bool notEmpty = count != 0;
    method Bool notFull = count < 3;
    method Action clear;
        readPtr <= 0;
        writePtr <= 0;
        count <= 0;
    endmethod
endmodule

// Keep the total depth; mutually exclusive head fill/drain avoids a scheduling loop.
module mkRetxIngressQueue#(Integer depth)(FIFOF#(t)) provisos(Bits#(t, width));
    FIFOF#(t) backlog <- (depth == 4 ? mkRetxSmallQueue3 : mkSizedFIFOF(depth - 1));
    Reg#(t) headData <- mkRegU;
    Reg#(Bool) headValid <- mkReg(False);

    rule prefetch (backlog.notEmpty && !headValid);
        headData <= backlog.first;
        backlog.deq;
        headValid <= True;
    endrule

    method Action enq(t value) = backlog.enq(value);
    method Action deq if (headValid);
        headValid <= False;
    endmethod
    method t first if (headValid);
        return headData;
    endmethod
    method Bool notEmpty = headValid;
    method Bool notFull = backlog.notFull;
    method Action clear;
        backlog.clear;
        headValid <= False;
    endmethod
endmodule

(* synthesize, mutually_exclusive = "doReserve, doFeedback",
   descending_urgency = "emitSnapshotHeader, holdSnapshotEmit, activateSnapshot, holdSnapshotActivate" *)
module mkRetxStateManager(RetxStateManagerIfc);
    // Each writer touches only its fields; sent/ACK never clock static QP keys.
    Vector#(4, Reg#(Bit#(40))) qpsKeys <- replicateM(mkReg(0));
    Vector#(4, Reg#(Bool)) qpsEnabled <- replicateM(mkReg(False));
    Vector#(4, Reg#(Bool)) qpsConfigured <- replicateM(mkReg(False));
    Vector#(4, Reg#(Bit#(24))) qpsAck <- replicateM(mkReg(0));
    Vector#(4, Reg#(Bit#(24))) qpsMax <- replicateM(mkReg(0));
    Vector#(4, Reg#(Bit#(32))) qpsGeneration <- replicateM(mkReg(0));
    Vector#(4, Reg#(Bit#(32))) qpsNak <- replicateM(mkReg(0));
    Vector#(4, Reg#(Bit#(16))) qpsOoo <- replicateM(mkReg(0));
    Vector#(4, Qp) qps = newVector;
    for (Integer i = 0; i < 4; i = i + 1) begin
        Bit#(40) key = qpsKeys[i];
        Bit#(32) nak = qpsNak[i];
        qps[i] = Qp { enabled: qpsEnabled[i], qpn: key[39:16], epoch: key[15:0],
                      ackPsn: qpsAck[i], maxPsn: qpsMax[i], sbGen: qpsGeneration[i],
                      nakValid: nak[31], nakCode: nak[30:24], nakPsn: nak[23:0], ooo: qpsOoo[i] };
    end
    Reg#(Vector#(64, Rec)) recordStorage <- mkRegU;
    Vector#(64, Reg#(Jnl)) journalRows <- replicateM(mkRegU);
    let journalStorage = readVReg(journalRows);
    Reg#(Jnl) journalWriteData <- mkRegU;
    Reg#(Bit#(64)) journalWriteMask <- mkDReg(0);

    rule commitJournalMetadata;
        for (Integer i = 0; i < 64; i = i + 1)
            if (journalWriteMask[i] == 1) journalRows[i] <= journalWriteData;
    endrule
    // Only reserve writes wide metadata; sent/ACK mutate this narrow state plane.
    Reg#(Vector#(64, Bit#(3))) journalStates <- mkRegU;
    // Generation never wraps: an exhausted slot stays unavailable until a
    // drained physical reset with a new NIC session. QP reset preserves tags.
    Reg#(Vector#(64, Bit#(26))) recordGeneration <- mkReg(replicate(0));
    Reg#(Vector#(64, Bit#(26))) journalGeneration <- mkReg(replicate(1));
    Reg#(Bit#(64)) recordExhausted <- mkReg(0);
    Reg#(Bit#(64)) journalExhausted <- mkReg(0);
    Reg#(Bit#(64)) recordValidMask <- mkReg(0);
    Reg#(Bit#(64)) journalValidMask <- mkReg(0);
    Reg#(Bit#(64)) replayLeased <- mkReg(0);
    Reg#(Bit#(4)) resetting <- mkReg(0);
    Reg#(Bool) retirePending <- mkReg(False);
    Reg#(Bit#(32)) retiringHandle <- mkRegU;
    Reg#(Bit#(6)) reclaimCursor <- mkReg(0);
    Reg#(Bit#(6)) recordReclaimCursor <- mkReg(0);
    let recs = withRecordValidity(recordStorage, recordValidMask);
    let jnls = withJournalValidity(journalStorage, journalStates, journalValidMask);
    Reg#(Bit#(64)) pendingRelease <- mkReg(0);
    Reg#(RetxFeedbackEventHw) feedbackFront <- mkRegU;
    Reg#(Bool) feedbackFrontValid <- mkReg(False);
    Reg#(RetxFeedbackEventHw) feedbackEvent <- mkRegU;
    Reg#(Vector#(64, Bit#(24))) feedbackOffsets <- mkRegU;
    Reg#(Bit#(64)) feedbackMatches <- mkRegU;
    Reg#(Bit#(64)) feedbackCumulative <- mkRegU;
    Reg#(Bit#(64)) feedbackSacked <- mkRegU;
    Reg#(Bit#(3)) feedbackPhase <- mkReg(0);
    Reg#(RetxFeedbackEventHw) completionEvent <- mkRegU;
    Reg#(Bool) completionPending <- mkReg(False);

    FIFOF#(RetxWqeRegisterHw) wqeQ <- mkRetxIngressQueue(4);
    FIFOF#(RetxWqeRegisterRespHw) wqeRespQ <- mkSizedFIFOF(4);
    FIFOF#(RetxPacketReserveHw) resQ <- mkRetxIngressQueue(4);
    FIFOF#(RetxPacketGrantHw) grantQ <- mkSizedFIFOF(4);
    FIFOF#(RetxSentEventHw) sentQ <- mkRetxIngressQueue(8);
    FIFOF#(RetxFeedbackEventHw) fbQ <- mkSizedFIFOF(8);
    FIFOF#(RetxSnapshotReqHw) snapReqQ <- mkRetxIngressQueue(4);
    FIFOF#(RetxSnapshotHdrHw) snapHdrQ <- mkSizedFIFOF(4);
    FIFOF#(RetxHoleEntry) snapEntryQ <- mkSizedFIFOF(16);
    FIFOF#(RetxAdmissionReqHw) admQ <- mkRetxIngressQueue(4);
    FIFOF#(RetxAdmissionGrantHw) admGrantQ <- mkSizedFIFOF(4);
    FIFOF#(RetxRecordTerminateHw) relQ <- mkSizedFIFOF(64);
    FIFOF#(Tuple2#(Bit#(32), Bit#(13))) allocateQ <- mkSizedFIFOF(4);
    FIFOF#(Bit#(32)) retireQ <- mkFIFOF;
    FIFOF#(Bit#(32)) retiredQ <- mkFIFOF;
    FIFOF#(Bit#(32)) retryDoneQ <- mkSizedFIFOF(4);
    FIFOF#(Tuple3#(Bool, Bit#(2), RetxQpConfigHw)) configQ <- mkSizedFIFOF(4);
    FIFOF#(Bit#(24)) resetQ <- mkSizedFIFOF(4);

    Reg#(Bool) scanning <- mkReg(False);
    Reg#(Bit#(6)) scanIndex <- mkReg(0);
    Reg#(Bit#(24)) scanQpn <- mkReg(0);
    Reg#(Bit#(16)) scanEpoch <- mkReg(0);
    Reg#(Bit#(18)) emitted <- mkReg(0);
    Reg#(Bit#(3)) snapshotPhase <- mkDReg(0);
    Reg#(RetxSnapshotReqHw) snapshotRequest <- mkRegU;
    Reg#(Bool) snapshotPending <- mkReg(False);
    Reg#(Bool) snapshotQpFound <- mkRegU;
    Reg#(Maybe#(Bit#(2))) snapshotQpMatch <- mkRegU;
    Reg#(Qp) snapshotQp <- mkRegU;
    Reg#(Bit#(16)) snapshotSpan <- mkReg(0);
    Reg#(Bit#(16)) snapshotValidBits <- mkReg(0);
    Reg#(Bit#(64)) snapshotHoleMask <- mkReg(0);
    Reg#(Vector#(64, Bit#(5))) snapshotSackFacts <- mkRegU;
    Reg#(Vector#(8, Bit#(4))) snapshotHoleCounts <- mkRegU;
    Reg#(Vector#(8, Bit#(16))) snapshotSackMaps <- mkRegU;
    Reg#(Vector#(8, Jnl)) scanBanks <- mkRegU;
    Reg#(Jnl) scanJournal <- mkRegU;
    Reg#(Bool) scanJournalValid <- mkRegU;
    Reg#(Bit#(2)) scanPhase <- mkReg(0);

    Reg#(Bit#(6)) releaseIndex <- mkRegU;
    Reg#(Vector#(8, RetxRecordTerminateHw)) releaseBanks <- mkRegU;
    Reg#(RetxRecordTerminateHw) releaseRecord <- mkRegU;
    Reg#(Bit#(2)) releasePhase <- mkReg(0);

    rule chooseRelease (pendingRelease != 0 && releasePhase == 0);
        releaseIndex <= fromMaybe(0, firstSetBit(pendingRelease, 0));
        releasePhase <= 1;
    endrule

    rule readReleaseBanks (releasePhase == 1);
        Vector#(8, RetxRecordTerminateHw) rows = newVector;
        for (Integer bank = 0; bank < 8; bank = bank + 1) begin
            Bit#(3) b = fromInteger(bank);
            let j = jnls[{b, releaseIndex[2:0]}];
            rows[bank] = RetxRecordTerminateHw { qpn: j.qpn, qpEpoch: j.epoch,
                                               psn: j.psn, recordHandle: j.handle };
        end
        releaseBanks <= rows;
        pendingRelease <= pendingRelease & ~(64'h1 << releaseIndex);
        releasePhase <= 2;
    endrule

    rule selectReleaseRow (releasePhase == 2);
        releaseRecord <= releaseBanks[releaseIndex[5:3]];
        releasePhase <= 3;
    endrule

    rule emitRelease (releasePhase == 3 && relQ.notFull);
        relQ.enq(releaseRecord);
        releasePhase <= 0;
    endrule

    Reg#(RetxWqeRegisterRespHw) wqeResponse <- mkRegU;
    Reg#(Bool) wqeResponsePending <- mkReg(False);

    rule doWqeRegister (wqeQ.notEmpty && !configQ.notEmpty && !resetQ.notEmpty
                        && !wqeResponsePending && wqeRespQ.notFull
                        && (~recordValidMask & ~recordExhausted) != 0);
        let req = wqeQ.first;
        let qm = findQp(qps, req.qpn, 0);
        Bit#(2) qi = fromMaybe(0, qm);
        if (isValid(qm) && qps[qi].enabled && qps[qi].epoch == req.qpEpoch) begin
            Bit#(6) idx = fromMaybe(0, firstSetBit(~recordValidMask & ~recordExhausted, 0));
            Bit#(26) generation = recordGeneration[idx];
            Bit#(32) handle = {generation, idx};
            Rec r = Rec { valid: True, handle: handle, qpn: req.qpn,
                destQpn: req.destQpn, epoch: req.qpEpoch,
                requestId: req.requestId, psnBase: req.psnBase,
                psnCount: req.psnCount, packetCount: req.packetCount,
                remaining: req.packetCount, pmtu: req.pmtu,
                messageLen: req.messageLength, addr: req.remoteAddr,
                key: req.remoteKey, opcode: req.opcode, slotId: req.slotId,
                wp: req.wireProfile, ep: req.evProfile, mrcMsn: req.mrcMsn,
                msnValid: req.msnValid, state: 1 };
            recordStorage <= update(recs, idx, r);
            recordGeneration <= update(recordGeneration, idx, generation + 1);
            if (generation == '1) recordExhausted <= recordExhausted | (64'h1 << idx);
            recordValidMask <= recordValidMask | (64'h1 << idx);
            wqeResponse <= RetxWqeRegisterRespHw { ok: 1, recordHandle: handle };
            wqeResponsePending <= True;
        end
        else begin
            wqeResponse <= RetxWqeRegisterRespHw { ok: 0, recordHandle: 0 };
            wqeResponsePending <= True;
        end
        wqeQ.deq;
    endrule

    rule emitWqeResponse (wqeResponsePending && wqeRespQ.notFull);
        wqeRespQ.enq(wqeResponse);
        wqeResponsePending <= False;
    endrule

    Reg#(RetxPacketReserveHw) reserveReq <- mkRegU;
    Reg#(RetxPacketGrantHw) reserveGrant <- mkRegU;
    Reg#(Bit#(32)) reserveReplay <- mkRegU;
    Reg#(Bit#(6)) reserveSlot <- mkRegU;
    Reg#(Rec) reserveRec <- mkRegU;
    Reg#(Qp) reserveQp <- mkRegU;
    Reg#(Bool) reserveQpFound <- mkRegU;
    Reg#(Bool) reserveAccept <- mkRegU;
    Reg#(Bool) reserveReject <- mkRegU;
    Reg#(Vector#(8, Rec)) reserveBanks <- mkRegU;
    Reg#(Bit#(4)) reservePhase <- mkReg(0);
    Reg#(Bool) reserveWindowOk <- mkReg(False);
    Reg#(Bool) reserveRecordOk <- mkReg(False);
    Reg#(RetxSentEventHw) sentEvent <- mkRegU;
    Reg#(Bool) sentPending <- mkReg(False);
    Reg#(Bool) sentCommitReady <- mkReg(False);
    Reg#(Bool) sentCommitHit <- mkRegU;
    Reg#(Maybe#(Bit#(6))) sentMatch <- mkReg(tagged Invalid);
    Reg#(Bit#(64)) sentHitMask <- mkReg(0);
    Reg#(Bool) sentCompared <- mkReg(False);
    Reg#(Bool) sentMatched <- mkReg(False);

    rule armReserve (resQ.notEmpty && reservePhase == 0 && !scanning && feedbackPhase == 0
                     && snapshotPhase == 0 && !sentCommitReady);
        reservePhase <= 6;
    endrule

    rule captureReserve (reservePhase == 6 && resQ.notEmpty);
        reserveReq <= resQ.first;
        resQ.deq;
        reservePhase <= 1;
    endrule

    rule readReserveRecord (reservePhase == 1 && grantQ.notFull);
        Vector#(8, Rec) rows = newVector;
        for (Integer bank = 0; bank < 8; bank = bank + 1) begin
            Bit#(3) b = fromInteger(bank);
            rows[bank] = recs[{b, reserveReq.recordHandle[2:0]}];
        end
        reserveBanks <= rows;
        reservePhase <= 2;
    endrule

    rule selectReserveRecord (reservePhase == 2);
        reserveRec <= reserveBanks[reserveReq.recordHandle[5:3]];
        let qm = findQp(qps, reserveReq.qpn, 0);
        reserveQp <= qps[fromMaybe(0, qm)];
        reserveQpFound <= isValid(qm);
        reservePhase <= 3;
    endrule

    rule checkReserve (reservePhase == 3);
        let req = reserveReq;
        reserveWindowOk <= reserveQpFound && reserveQp.enabled
            && reserveQp.epoch == req.qpEpoch
            && psnInWindow(reserveQp.ackPsn, req.psn);
        reserveRecordOk <= reserveRec.valid && reserveRec.handle == req.recordHandle
            && reserveRec.qpn == req.qpn && reserveRec.epoch == req.qpEpoch;
        reservePhase <= 4;
    endrule

    rule decideReserve (reservePhase == 4);
        Bit#(64) available = ~journalValidMask & ~journalExhausted;
        Bit#(6) slot = fromMaybe(0, firstSetBit(available, 0));
        Bit#(32) replay = {journalGeneration[slot], slot};
        Bool accept = reserveWindowOk && reserveRecordOk && available != 0;
        reserveSlot <= slot;
        reserveReplay <= replay;
        reserveAccept <= accept;
        reserveReject <= !reserveWindowOk || !reserveRecordOk;
        if (accept) begin
            let journal = reservedJournal(reserveReq, reserveRec, slot);
            journal.replay = replay;
            journalWriteData <= journal;
            journalWriteMask <= 64'h1 << slot;
        end
        reservePhase <= 5;
    endrule

    rule doReserve (reservePhase == 5 && allocateQ.notFull);
        let req = reserveReq;
        if (reserveAccept) begin
            Bit#(6) idx = reserveSlot;
            Bit#(26) generation = journalGeneration[idx];
            Bit#(32) replay = reserveReplay;
            journalStates <= update(journalStates, idx, 1);
            journalGeneration <= update(journalGeneration, idx, generation + 1);
            if (generation == '1) journalExhausted <= journalExhausted | (64'h1 << idx);
            journalValidMask <= journalValidMask | (64'h1 << idx);
            allocateQ.enq(tuple2(replay, req.payloadLength));
            reserveGrant <= RetxPacketGrantHw { ok: 1, reason: 0, replayHandle: replay };
            reservePhase <= 7;
        end
        else if (reserveReject) begin
            reserveGrant <= RetxPacketGrantHw { ok: 0, reason: 3, replayHandle: 0 };
            reservePhase <= 7;
        end
        else reservePhase <= 8;
    endrule

    rule retryReserveCapacity (reservePhase == 8
                               && (~journalValidMask & ~journalExhausted) != 0);
        reservePhase <= 1;
    endrule

    rule emitReserveGrant (reservePhase == 7 && grantQ.notFull);
        grantQ.enq(reserveGrant);
        reservePhase <= 0;
    endrule

    rule captureSent (sentQ.notEmpty && !sentPending && !sentCommitReady && feedbackPhase == 0 && snapshotPhase == 0);
        sentEvent <= sentQ.first;
        sentQ.deq;
        sentPending <= True;
        sentCompared <= False;
        sentMatched <= False;
    endrule

    rule compareSent (sentPending && !sentCompared);
        sentHitMask <= journalHits(jnls, sentEvent.qpn, sentEvent.qpEpoch, sentEvent.psn);
        sentCompared <= True;
    endrule

    rule searchSent (sentPending && sentCompared && !sentMatched);
        sentMatch <= firstSetBit(sentHitMask, 0);
        sentMatched <= True;
    endrule

    rule prepareSentCommit (sentPending && sentMatched && !sentCommitReady && reservePhase == 0
                            && snapshotPhase == 0 && feedbackPhase == 0);
        let ev = sentEvent;
        let m = sentMatch;
        let j = jnls[fromMaybe(0, m)];
        Bool hit = isValid(m) && j.valid && j.state == 1
            && j.handle == ev.recordHandle && j.replay == ev.replayHandle
            && j.pidx == ev.packetIndex;
        journalStates <= markSentStates(journalStates, hit ? m : tagged Invalid);
        sentCommitHit <= hit;
        sentCommitReady <= True;
    endrule

    rule doSent (sentCommitReady);
        for (Integer i = 0; i < 4; i = i + 1) begin
            let q = qps[i];
            if (sentCommitHit && q.enabled && q.qpn == sentEvent.qpn && q.epoch == sentEvent.qpEpoch) begin
                qpsMax[i] <= sentEvent.psn;
                qpsGeneration[i] <= q.sbGen + 1;
            end
        end
        sentCommitReady <= False;
        sentPending <= False;
    endrule

    rule prefetchFeedback (fbQ.notEmpty && !feedbackFrontValid);
        feedbackFront <= fbQ.first;
        fbQ.deq;
        feedbackFrontValid <= True;
    endrule

    rule beginFeedback (feedbackFrontValid && feedbackPhase == 0 && !completionPending && !sentPending
                        && !sentQ.notEmpty && (reservePhase == 0 || reservePhase == 8) && snapshotPhase == 0
                        && (scanning || !resQ.notEmpty || reservePhase == 8));
        feedbackPhase <= 4;
    endrule

    rule captureFeedback (feedbackPhase == 4 && feedbackFrontValid);
        feedbackEvent <= feedbackFront;
        feedbackFrontValid <= False;
        feedbackPhase <= 1;
    endrule

    rule classifyFeedback (feedbackPhase == 1);
        let fb = feedbackEvent;
        Vector#(64, Bit#(24)) offsets = newVector;
        Bit#(64) matched = 0;
        Bit#(64) cumulative = 0;
        for (Integer k = 0; k < 64; k = k + 1) begin
            let j = jnls[k];
            offsets[k] = j.psn - fb.sackBase;
            let qm = findQp(qps, fb.qpn, 0);
            Bool current = isValid(qm) && qps[fromMaybe(0, qm)].enabled
                           && qps[fromMaybe(0, qm)].epoch == fb.qpEpoch;
            matched[k] = pack(current && j.valid && j.qpn == fb.qpn && j.epoch == fb.qpEpoch);
            cumulative[k] = pack(psnLE(j.psn, fb.ackPsn));
        end
        feedbackOffsets <= offsets;
        feedbackMatches <= matched;
        feedbackCumulative <= cumulative;
        feedbackPhase <= 2;
    endrule

    rule selectFeedbackBitmap (feedbackPhase == 2);
        let fb = feedbackEvent;
        Bit#(64) sacked = 0;
        for (Integer k = 0; k < 64; k = k + 1) begin
            let off = feedbackOffsets[k];
            sacked[k] = pack(feedbackMatches[k] == 1 && off < zeroExtend(fb.sackValidBits)
                            && fb.sackBitmap[off[6:0]] == 1);
        end
        feedbackSacked <= sacked;
        feedbackPhase <= 3;
    endrule

    rule doFeedback (feedbackPhase == 3 && !sentCommitReady);
        let fb = feedbackEvent;
        Vector#(64, Bit#(3)) nextStates = journalStates;
        Bit#(64) rel = 0;
        for (Integer k = 0; k < 64; k = k + 1) begin
            let old = jnls[k];
            Bit#(3) state = old.state;
            if (feedbackMatches[k] == 1) begin
                if (feedbackCumulative[k] == 1) state = 4;
                else if (feedbackSacked[k] == 1 && old.state == 2) state = 3;
                rel[k] = pack(old.state == 2 && isTerminal(state));
            end
            nextStates[k] = state;
        end
        pendingRelease <= pendingRelease | rel;
        journalStates <= nextStates;
        completionEvent <= fb;
        completionPending <= True;
        for (Integer i = 0; i < 4; i = i + 1) begin
            let q = qps[i];
            if (q.enabled && q.qpn == fb.qpn && q.epoch == fb.qpEpoch) begin
                if (psnLE(q.ackPsn, fb.ackPsn)) qpsAck[i] <= fb.ackPsn;
                qpsGeneration[i] <= q.sbGen + 1;
                qpsNak[i] <= {fb.nakValid, fb.nakCode, fb.nakPsn};
                qpsOoo[i] <= fb.oooCount;
            end
        end
        feedbackPhase <= 0;
    endrule

    // Record bookkeeping must not gate the journal/QP commit through WQE FIFO urgency.
    rule completeWqeRecords (completionPending && feedbackPhase == 0);
        let fb = completionEvent;
        recordStorage <= completeRecords(recs, fb.qpn, fb.qpEpoch, fb.ackPsn, 0);
        completionPending <= False;
    endrule

    rule captureSnapshotRequest (snapReqQ.notEmpty && !snapshotPending && snapshotPhase == 0);
        snapshotRequest <= snapReqQ.first;
        snapReqQ.deq;
        snapshotPending <= True;
    endrule

    rule startSnapshot (snapshotPending && !scanning && snapHdrQ.notFull && snapshotPhase == 0
                        && reservePhase == 0 && feedbackPhase == 0 && !resQ.notEmpty
                        && !sentPending && !sentQ.notEmpty && !fbQ.notEmpty && !feedbackFrontValid);
        snapshotPending <= False;
        snapshotPhase <= 4;
    endrule

    rule lookupSnapshotQp (snapshotPhase == 4);
        let qm = findQp(qps, snapshotRequest.qpn, 0);
        snapshotQpMatch <= qm;
        snapshotQpFound <= isValid(qm);
        snapshotPhase <= 6;
    endrule

    rule readSnapshotQp (snapshotPhase == 6);
        snapshotQp <= qps[fromMaybe(0, snapshotQpMatch)];
        snapshotPhase <= 5;
    endrule

    rule activateSnapshot (snapshotPhase == 5 && snapHdrQ.notFull);
        if (snapshotQpFound && snapshotQp.enabled
            && snapshotQp.epoch == snapshotRequest.qpEpoch) begin
            let q = snapshotQp;
            snapshotPhase <= 1;
            scanQpn <= q.qpn; scanEpoch <= q.epoch;
            scanIndex <= 0; emitted <= 0; scanning <= True;
        end
        else begin
            snapHdrQ.enq(unpack(0));
            snapshotPhase <= 0;
        end
    endrule

    // Only FIFO-facing phases can stall; other stages always advance or idle.
    rule holdSnapshotActivate (snapshotPhase == 5);
        snapshotPhase <= 5;
    endrule

    rule holdSnapshotEmit (snapshotPhase == 3);
        snapshotPhase <= 3;
    endrule

    rule captureSnapshotFacts (snapshotPhase == 1);
        let q = snapshotQp;
        Bit#(16) span = truncate(q.maxPsn - q.ackPsn);
        Bit#(16) validBits = span > 16 ? 16 : span;
        Bit#(64) holes = 0;
        Vector#(64, Bit#(5)) facts = newVector;
        for (Integer k = 0; k < 64; k = k + 1) begin
            let j = jnls[k];
            holes[k] = pack(j.valid && j.qpn == q.qpn && j.epoch == q.epoch && j.state == 2);
            Bit#(24) off = j.psn - (q.ackPsn + 1);
            // The hardware window is at most 16; upper 112 ABI bitmap bits are zero.
            Bool sack = j.valid && j.qpn == q.qpn && j.epoch == q.epoch
                        && j.state == 3 && off < zeroExtend(validBits);
            facts[k] = {pack(sack), off[3:0]};
        end
        snapshotSpan <= span;
        snapshotValidBits <= validBits;
        snapshotHoleMask <= holes;
        snapshotSackFacts <= facts;
        snapshotPhase <= 2;
    endrule

    rule reduceSnapshotGroups (snapshotPhase == 2);
        Vector#(8, Bit#(4)) totals = newVector;
        Vector#(8, Bit#(16)) maps = newVector;
        for (Integer group = 0; group < 8; group = group + 1) begin
            Vector#(8, Bit#(4)) counts = newVector;
            Bit#(16) bitmap = 0;
            for (Integer k = 0; k < 8; k = k + 1) begin
                Integer idx = group * 8 + k;
                counts[k] = zeroExtend(snapshotHoleMask[idx]);
                let fact = snapshotSackFacts[idx];
                if (fact[4] == 1) bitmap = bitmap | (16'h1 << fact[3:0]);
            end
            for (Integer stride = 1; stride < 8; stride = stride * 2)
                for (Integer k = 0; k < 8; k = k + 2 * stride)
                    counts[k] = counts[k] + counts[k + stride];
            totals[group] = counts[0];
            maps[group] = bitmap;
        end
        snapshotHoleCounts <= totals;
        snapshotSackMaps <= maps;
        snapshotPhase <= 3;
    endrule

    rule emitSnapshotHeader (snapshotPhase == 3 && snapHdrQ.notFull);
        Vector#(8, Bit#(7)) counts = newVector;
        Bit#(16) bitmap = 0;
        for (Integer k = 0; k < 8; k = k + 1) begin
            counts[k] = zeroExtend(snapshotHoleCounts[k]);
            bitmap = bitmap | snapshotSackMaps[k];
        end
        for (Integer stride = 1; stride < 8; stride = stride * 2)
            for (Integer k = 0; k < 8; k = k + 2 * stride)
                counts[k] = counts[k] + counts[k + stride];
        Bit#(16) holes = zeroExtend(counts[0]);
        let q = snapshotQp;
        snapHdrQ.enq(RetxSnapshotHdrHw {
            qpn: q.qpn, qpEpoch: q.epoch, scoreboardGeneration: q.sbGen,
            ackPsn: q.ackPsn, sackBase: q.ackPsn + 1,
            outstandingCount: snapshotSpan, holeCount: holes, sackValidBits: snapshotValidBits,
            nakValid: q.nakValid, nakCode: q.nakCode, nakPsn: q.nakPsn,
            oooCount: q.ooo, bitmap: zeroExtend(bitmap), flags: 0, entryCount: truncate(holes) });
        snapshotPhase <= 0;
    endrule

    rule readSnapshotBanks (scanning && snapshotPhase == 0 && scanPhase == 0);
        Vector#(8, Jnl) rows = newVector;
        for (Integer bank = 0; bank < 8; bank = bank + 1) begin
            Bit#(3) b = fromInteger(bank);
            rows[bank] = jnls[{b, scanIndex[2:0]}];
        end
        scanBanks <= rows;
        scanPhase <= 1;
    endrule

    rule selectSnapshotRow (scanning && scanPhase == 1);
        scanJournal <= scanBanks[scanIndex[5:3]];
        scanJournalValid <= snapshotHoleMask[scanIndex] == 1;
        scanPhase <= 2;
    endrule

    rule scanSnapshot (scanning && scanPhase == 2 && snapEntryQ.notFull);
        let j = scanJournal;
        // Metadata is immutable until reset; use the captured status for a coherent snapshot.
        if (scanJournalValid) begin
            snapEntryQ.enq(RetxHoleEntry {
                psn: j.psn, record_handle: j.handle, request_id: j.reqId,
                packet_index: j.pidx, packet_count: j.pcount,
                message_offset: j.msgOff, payload_length: j.plen,
                remote_addr: j.addr, remote_key: j.key, opcode: j.opcode,
                pmtu: j.pmtu, slot_id: j.slot, wire_profile: j.wp,
                ev_profile: j.ep, mrc_msn: j.msn, msn_valid: j.msnValid,
                is_first: j.first, is_last: j.last, reserved0: 0 });
        end
        scanPhase <= 0;
        if (scanIndex == 63) scanning <= False;
        else scanIndex <= scanIndex + 1;
    endrule

    Reg#(RetxAdmissionReqHw) admissionReq <- mkRegU;
    Reg#(Maybe#(Bit#(6))) admissionMatch <- mkReg(tagged Invalid);
    Reg#(Bit#(64)) retryDoneHitMask <- mkReg(0);
    Reg#(Maybe#(Bit#(6))) retryDoneMatch <- mkReg(tagged Invalid);
    Reg#(Bit#(64)) admissionHitMask <- mkReg(0);
    Reg#(Vector#(8, Jnl)) admissionBanks <- mkRegU;
    Reg#(Jnl) admissionJournal <- mkRegU;
    Reg#(Bool) admissionQpOk <- mkRegU;
    Reg#(Bool) admissionPsnOk <- mkRegU;
    Reg#(Bool) admissionRecordOk <- mkRegU;
    Reg#(RetxAdmissionGrantHw) admissionGrant <- mkRegU;
    Reg#(Bit#(4)) admissionPhase <- mkReg(0);

    rule captureAdmission (admQ.notEmpty && admissionPhase == 0);
        admissionReq <= admQ.first;
        admQ.deq;
        admissionPhase <= 1;
    endrule

    rule compareAdmission (admissionPhase == 1);
        admissionHitMask <= journalHits(jnls, admissionReq.qpn,
                                       admissionReq.qpEpoch, admissionReq.psn);
        admissionPhase <= 2;
    endrule

    rule searchAdmission (admissionPhase == 2);
        admissionMatch <= firstSetBit(admissionHitMask, 0);
        admissionPhase <= 3;
    endrule

    rule readAdmission (admissionPhase == 3);
        Bit#(6) idx = truncate(pack(admissionMatch));
        Vector#(8, Jnl) rows = newVector;
        for (Integer bank = 0; bank < 8; bank = bank + 1) begin
            Bit#(3) b = fromInteger(bank);
            rows[bank] = jnls[{b, idx[2:0]}];
        end
        admissionBanks <= rows;
        admissionPhase <= 4;
    endrule

    rule selectAdmission (admissionPhase == 4);
        Bit#(6) idx = truncate(pack(admissionMatch));
        admissionJournal <= admissionBanks[idx[5:3]];
        admissionPhase <= 5;
    endrule

    // Only this engine produces grants: reserve space before accepting against live state.
    rule checkAdmission (admissionPhase == 5 && admGrantQ.notFull);
        let req = admissionReq;
        Maybe#(Bit#(2)) qm = findQp(qps, req.qpn, 0);
        admissionQpOk <= isValid(qm) && qps[fromMaybe(0, qm)].enabled
            && qps[fromMaybe(0, qm)].epoch == req.qpEpoch;
        let jm = admissionMatch;
        let selected = admissionJournal;
        // Invalid indices may carry arbitrary bits; validity always masks their payload.
        Bit#(6) idx = truncate(pack(jm));
        admissionPsnOk <= isValid(jm) && jnls[idx].state == 2;
        admissionRecordOk <= isValid(jm) && selected.handle == req.recordHandle
            && selected.pidx == req.expectedPacketIndex
            && selected.reqId == req.expectedRequestId;
        admissionPhase <= 6;
    endrule

    rule buildAdmissionGrant (admissionPhase == 6);
        let req = admissionReq;
        let selected = admissionJournal;
        Bit#(32) replay = selected.replay;
        RetxAdmissionGrantHw g = unpack(0);
        Bit#(6) idx = fromMaybe(0, admissionMatch);
        if (!admissionQpOk) begin g.ok = 0; g.status = 6; g.reason = 9; end
        else if (!admissionPsnOk || !jnls[idx].valid || jnls[idx].state != 2) begin
            g.ok = 0; g.status = 3; g.reason = 1;
        end
        else if (!admissionRecordOk) begin g.ok = 0; g.status = 6; g.reason = 10; end
        else if (replayLeased[idx] == 1) begin g.ok = 0; g.status = 4; g.reason = 0; end
        else begin
            replayLeased <= replayLeased | (64'h1 << idx);
            g.ok = 1; g.status = 1; g.reason = 0;
            g.recordHandle = req.recordHandle; g.replayHandle = replay;
            let j = selected;
            g.requestId = j.reqId; g.packetIndex = j.pidx;
            g.packetCount = j.pcount; g.psn = j.psn; g.opcode = j.opcode;
            g.pmtu = j.pmtu; g.remoteAddr = j.addr; g.remoteKey = j.key;
            g.messageOffset = j.msgOff; g.payloadLength = j.plen;
            g.messageLength = j.msgLen; g.destQpn = j.destQpn;
            g.first = j.first; g.last = j.last; g.wireProfile = j.wp;
            g.evProfile = j.ep; g.mrcMsn = j.msn;
        end
        admissionGrant <= g;
        admissionPhase <= 7;
    endrule

    rule emitAdmissionGrant (admissionPhase == 7 && admGrantQ.notFull);
        admGrantQ.enq(admissionGrant);
        admissionPhase <= 0;
    endrule

    rule captureRetryDone (retryDoneQ.notEmpty && admissionPhase == 0);
        let handle = retryDoneQ.first;
        retryDoneHitMask <= replayHandleHits(jnls, handle);
        retryDoneQ.deq;
        admissionPhase <= 8;
    endrule

    rule selectRetryDone (admissionPhase == 8);
        retryDoneMatch <= firstSetBit(retryDoneHitMask, 0);
        admissionPhase <= 9;
    endrule

    // Release by the complete generation-qualified replay handle. Truncating a
    // handle such as 65 to a 6-bit journal index would target slot 1 instead.
    rule releaseRetryLease (admissionPhase == 9);
        Bit#(6) idx = fromMaybe(0, retryDoneMatch);
        if (isValid(retryDoneMatch) && replayLeased[idx] == 1)
            replayLeased <= replayLeased & ~(64'h1 << idx);
        admissionPhase <= 0;
    endrule

    // No physical row reuse while any multi-cycle reader can retain that row.
    // SACKED rows stay resident: they are the source of future SACK bitmaps.
    rule retireJournal (!retirePending && !scanning && snapshotPhase == 0
                        && admissionPhase == 0 && (reservePhase == 0 || reservePhase == 8)
                        && feedbackPhase == 0 && !completionPending && !sentPending
                        && !sentCommitReady && pendingRelease == 0 && releasePhase == 0);
        let j = jnls[reclaimCursor];
        let qm = findQp(qps, j.qpn, 0);
        Bit#(2) qi = fromMaybe(0, qm);
        Bool resetOwner = isValid(qm) && resetting[qi] == 1 && qps[qi].epoch == j.epoch;
        if (j.valid && (j.state == 4 || resetOwner) && replayLeased[reclaimCursor] == 0) begin
            retireQ.enq(j.replay);
            retiringHandle <= j.replay;
            retirePending <= True;
        end
        reclaimCursor <= reclaimCursor + 1;
    endrule

    rule finishJournalRetirement (retiredQ.notEmpty && !scanning && snapshotPhase == 0
                                  && admissionPhase == 0 && (reservePhase == 0 || reservePhase == 8)
                                  && feedbackPhase == 0 && !sentPending && !sentCommitReady);
        let handle = retiredQ.first;
        Bit#(6) idx = truncate(handle);
        if (retirePending && handle == retiringHandle) begin
            dynamicAssert(jnls[idx].valid && jnls[idx].replay == handle
                          && replayLeased[idx] == 0, "RETX_RETIRE_OWNERSHIP");
            journalValidMask <= journalValidMask & ~(64'h1 << idx);
            retirePending <= False;
        end
        retiredQ.deq;
    endrule

    rule advanceRecordReclaimCursor;
        recordReclaimCursor <= recordReclaimCursor + 1;
    endrule

    let reclaimRec = recs[recordReclaimCursor];
    let reclaimQm = findQp(qps, reclaimRec.qpn, 0);
    Bit#(2) reclaimQi = fromMaybe(0, reclaimQm);
    Bool reclaimResetOwner = isValid(reclaimQm) && resetting[reclaimQi] == 1
                            && qps[reclaimQi].epoch == reclaimRec.epoch;
    Bool recordReferenced = False;
    for (Integer k = 0; k < 64; k = k + 1)
        recordReferenced = recordReferenced || (jnls[k].valid && jnls[k].handle == reclaimRec.handle);
    Bool recordReclaimable = reclaimRec.valid && (reclaimRec.state == 2 || reclaimResetOwner)
                             && !recordReferenced;
    rule reclaimRecord (recordReclaimable && !configQ.notEmpty && !resetQ.notEmpty
                        && (reservePhase == 0 || reservePhase == 8) && !wqeResponsePending
                        && !completionPending && feedbackPhase == 0);
        recordValidMask <= recordValidMask & ~(64'h1 << recordReclaimCursor);
    endrule

    Bit#(4) resetClear = 0;
    for (Integer qi = 0; qi < 4; qi = qi + 1) begin
        Bool owned = False;
        for (Integer k = 0; k < 64; k = k + 1)
            owned = owned || (recs[k].valid && recs[k].qpn == qps[qi].qpn)
                          || (jnls[k].valid && jnls[k].qpn == qps[qi].qpn);
        if (!owned) resetClear[qi] = resetting[qi];
    end
    rule finishQpReset (resetClear != 0 && !resetQ.notEmpty);
        resetting <= resetting & ~resetClear;
    endrule

    Reg#(Bool) ownershipCheckReady <- mkReg(False);
    rule initializeOwnershipCheck;
        ownershipCheckReady <= True;
    endrule

    rule checkMutationOwnership (ownershipCheckReady);
        dynamicAssert(!(feedbackPhase != 0 && reservePhase != 0 && reservePhase != 8),
                      "Feedback and reserve mutation owners overlap");
        dynamicAssert(!(feedbackPhase != 0 && snapshotPhase != 0),
                      "Feedback and snapshot header owners overlap");
    endrule

    rule applyConfiguration (configQ.notEmpty && !resetQ.notEmpty && reservePhase == 0 && !sentPending && !sentCommitReady && feedbackPhase == 0 && !completionPending && snapshotPhase == 0 && !scanning && admissionPhase == 0);
        match {.explicitIndex, .requestedIndex, .cfg} = configQ.first;
        let qm = findQp(qps, cfg.qpn, 0);
        Bit#(2) idx = explicitIndex ? requestedIndex : (isValid(qm) ? fromMaybe(0, qm) : truncate(cfg.qpn));
        Bool owned = False;
        for (Integer k = 0; k < 64; k = k + 1)
            owned = owned || (recs[k].valid && recs[k].qpn == qps[idx].qpn)
                          || (jnls[k].valid && jnls[k].qpn == qps[idx].qpn);
        dynamicAssert(!owned && resetting[idx] == 0, "RETX_CONFIG_REQUIRES_DRAIN");
        dynamicAssert(!qpsConfigured[idx] ||
                      (cfg.qpEpoch != qps[idx].epoch
                       && (cfg.qpEpoch - qps[idx].epoch) < 16'h8000),
                      "RETX_CONFIG_REQUIRES_FRESH_EPOCH");
        qpsConfigured[idx] <= True;
        qpsKeys[idx] <= {cfg.qpn, cfg.qpEpoch};
        qpsEnabled[idx] <= cfg.enable == 1;
        qpsAck[idx] <= cfg.initialPsn - 1;
        qpsMax[idx] <= cfg.initialPsn - 1;
        qpsGeneration[idx] <= 0;
        qpsNak[idx] <= 0;
        qpsOoo[idx] <= 0;
        configQ.deq;
    endrule

    rule beginQpReset (resetQ.notEmpty && reservePhase == 0 && !sentPending && !sentCommitReady && feedbackPhase == 0 && !completionPending && snapshotPhase == 0 && !scanning && admissionPhase == 0);
        let qpn = resetQ.first;
        Bit#(4) pending = resetting;
        for (Integer i = 0; i < 4; i = i + 1)
            if (qps[i].qpn == qpn) begin
                qpsEnabled[i] <= False;
                pending[i] = 1;
            end
        Bit#(64) releaseMask = 0;
        Vector#(64, Bit#(3)) states = journalStates;
        for (Integer k = 0; k < 64; k = k + 1)
            if (jnls[k].valid && jnls[k].qpn == qpn) begin
                releaseMask[k] = pack(jnls[k].state == 1 || jnls[k].state == 2);
                states[k] = 4;
            end
        pendingRelease <= pendingRelease | releaseMask;
        journalStates <= states;
        resetting <= pending;
        resetQ.deq;
    endrule

    method Action configureQp(RetxQpConfigHw cfg);
        configQ.enq(tuple3(False, 0, cfg));
    endmethod
    method Action configureQpAt(Bit#(2) idx, RetxQpConfigHw cfg);
        configQ.enq(tuple3(True, idx, cfg));
    endmethod
    method Action resetQp(Bit#(24) qpn);
        resetQ.enq(qpn);
    endmethod

    interface wqeRegisterIn = toPipeIn(wqeQ);
    interface wqeRegisterRespOut = toPipeOut(wqeRespQ);
    interface packetReserveIn = toPipeIn(resQ);
    interface packetGrantOut = toPipeOut(grantQ);
    interface sentEventIn = toPipeIn(sentQ);
    interface feedbackIn = toPipeIn(fbQ);
    interface snapshotReqIn = toPipeIn(snapReqQ);
    interface snapshotHdrOut = toPipeOut(snapHdrQ);
    interface snapshotEntryOut = toPipeOut(snapEntryQ);
    interface admissionReqIn = toPipeIn(admQ);
    interface admissionGrantOut = toPipeOut(admGrantQ);
    interface releaseOut = toPipeOut(relQ);
    interface replayAllocateOut = toPipeOut(allocateQ);
    interface replayRetireOut = toPipeOut(retireQ);
    interface replayRetiredIn = toPipeIn(retiredQ);
    interface retryDoneIn = toPipeIn(retryDoneQ);
    method Bool resetComplete(Bit#(24) qpn);
        let qm = findQp(qps, qpn, 0);
        return !resetQ.notEmpty && (!isValid(qm) || resetting[fromMaybe(0, qm)] == 0);
    endmethod
    method Bit#(16) debugAckQp(Bit#(2) idx) = qps[idx].ackPsn[15:0];
endmodule

endpackage
