package RetxRetryEngine;

import FIFOF::*;
import Vector::*;
import RetxTypes::*;
import CommonTypes::*;

// m11: Retry Request validation, Admission, payload replay fetch, M3 dispatch
// and Retry Result emission. One active request at a time in this MVP model.
interface RetxRetryEngineIfc;
    method Action configure(Bit#(32) hostSession, Bit#(32) nicSession);
    interface PipeIn#(RetxRetryEntry) retryIn;
    interface PipeOut#(RetxAdmissionReqHw) admissionReqOut;
    interface PipeIn#(RetxAdmissionGrantHw) admissionGrantIn;
    interface PipeOut#(RetxFetchReqHw) fetchReqOut;
    interface PipeIn#(RetxFetchBeatHw) fetchBeatIn;
    interface PipeOut#(RetxM3DescHw) m3DescOut;
    interface PipeOut#(RetxM3BeatHw) m3BeatOut;
    interface PipeOut#(RetxRetryResultHw) resultOut;
    interface PipeOut#(Bit#(32)) retryDoneOut;
    method Bit#(1) busy;
endinterface

typedef enum { IDLE, WAIT_GRANT, FETCH } Phase deriving(Bits, Eq, FShow);

(* synthesize *)
module mkRetxRetryEngine(RetxRetryEngineIfc);
    Reg#(Bool) descSent <- mkReg(False);
    Reg#(Bit#(32)) hostSession <- mkReg(0);
    Reg#(Bit#(32)) nicSession <- mkReg(0);
    Reg#(Phase) phase <- mkReg(IDLE);
    // WAIT_GRANT/FETCH are entered only after their payload registers are written.
    Reg#(RetxRetryEntry) cur <- mkRegU;
    Reg#(RetxAdmissionGrantHw) grant <- mkRegU;
    Reg#(Bit#(16)) fetchId <- mkReg(0);
    Reg#(Bit#(16)) beatsSeen <- mkReg(0);
    Reg#(Bit#(13)) bytesSeen <- mkReg(0);
    Reg#(Bit#(13)) expectedKeep <- mkReg(0);

    FIFOF#(RetxRetryEntry) retryQ <- mkSizedFIFOF(8);
    FIFOF#(RetxAdmissionReqHw) admQ <- mkSizedFIFOF(4);
    FIFOF#(RetxAdmissionGrantHw) grantQ <- mkSizedFIFOF(4);
    FIFOF#(RetxFetchReqHw) fetchQ <- mkSizedFIFOF(4);
    FIFOF#(RetxFetchBeatHw) beatQ <- mkSizedFIFOF(64);
    FIFOF#(RetxM3DescHw) descQ <- mkSizedFIFOF(4);
    FIFOF#(RetxM3BeatHw) m3BeatQ <- mkSizedFIFOF(64);
    FIFOF#(RetxRetryResultHw) resultQ <- mkSizedFIFOF(16);
    FIFOF#(Bit#(32)) doneQ <- mkSizedFIFOF(4);

    function RetxRetryResultHw mkResult(RetxRetryEntry e, Bit#(8) status,
                                        Bit#(8) reason, Bit#(8) resultSeq);
        RetxRetryResultHw r = unpack(0);
        r.retryRequestId = e.retry_request_id;
        r.hostSessionId = hostSession;
        r.nicSessionId = nicSession;
        r.qpn = e.qpn;
        r.qpEpoch = e.qp_epoch;
        r.psn = e.psn;
        r.status = status;
        r.reason = reason;
        r.fetchId = fetchId;
        r.reportGeneration = e.report_generation;
        r.egressSequence = 0;
        r.resultSequence = resultSeq;
        return r;
    endfunction

    function Bit#(8) popcount(Bit#(128) bits);
        Vector#(8, Bit#(8)) sums;
        for (Integer i = 0; i < 8; i = i + 1)
            sums[i] = zeroExtend(bits[16*i])
                     + zeroExtend(bits[16*i+1]) + zeroExtend(bits[16*i+2])
                     + zeroExtend(bits[16*i+3]) + zeroExtend(bits[16*i+4])
                     + zeroExtend(bits[16*i+5]) + zeroExtend(bits[16*i+6])
                     + zeroExtend(bits[16*i+7]) + zeroExtend(bits[16*i+8])
                     + zeroExtend(bits[16*i+9]) + zeroExtend(bits[16*i+10])
                     + zeroExtend(bits[16*i+11]) + zeroExtend(bits[16*i+12])
                     + zeroExtend(bits[16*i+13]) + zeroExtend(bits[16*i+14])
                     + zeroExtend(bits[16*i+15]);
        popcount = sums[0] + sums[1] + sums[2] + sums[3]
                 + sums[4] + sums[5] + sums[6] + sums[7];
    endfunction

    function Bit#(128) payloadKeep(Bit#(13) remaining);
        payloadKeep = remaining >= 13'd128
                    ? 128'hffffffffffffffffffffffffffffffff
                    : (128'h1 << remaining) - 128'h1;
    endfunction

    rule startRequest (phase == IDLE && retryQ.notEmpty && admQ.notFull);
        let e = retryQ.first;
        // A session-foreign entry must not consume a NIC admission/fetch slot.
        if (e.host_session_id != hostSession) begin
            retryQ.deq;
            RetxRetryResultHw r = mkResult(e, 3, 1, 0); // REJECTED, terminal
            r.hostSessionId = e.host_session_id;
            resultQ.enq(r);
        end
        else begin
            cur <= e;
            fetchId <= fetchId + 1;
            beatsSeen <= 0;
            bytesSeen <= 0;
            descSent <= False;
            RetxAdmissionReqHw req = unpack(0);
            req.retryRequestId = e.retry_request_id;
            req.hostSessionId = e.host_session_id;
            req.nicSessionId = nicSession;
            req.qpn = e.qpn;
            req.qpEpoch = e.qp_epoch;
            req.psn = e.psn;
            req.recordHandle = e.record_handle;
            req.expectedRequestId = e.expected_request_id;
            req.expectedPacketIndex = truncate(e.expected_packet_index);
            req.reportGeneration = e.report_generation;
            req.triggerReason = truncate(e.trigger_reason);
            req.retryAttempt = e.retry_attempt;
            admQ.enq(req);
            retryQ.deq;
            phase <= WAIT_GRANT;
        end
    endrule

    rule handleGrant (phase == WAIT_GRANT && grantQ.notEmpty && resultQ.notFull);
        let g = grantQ.first;
        grantQ.deq;
        if (g.ok == 0) begin
            resultQ.enq(mkResult(cur, zeroExtend(g.status), g.reason, 0));
            phase <= IDLE;
        end
        else begin
            grant <= g;
            beatsSeen <= 0;
            bytesSeen <= 0;
            expectedKeep <= g.payloadLength;
            resultQ.enq(mkResult(cur, 1, 0, 0)); // ACCEPTED_FETCHING, non-terminal
            RetxFetchReqHw f = unpack(0);
            f.fetchId = fetchId;
            f.replayHandle = g.replayHandle;
            f.offset = 0;
            f.length = g.payloadLength;
            f.token = g.recordHandle;
            fetchQ.enq(f);
            phase <= FETCH;
        end
    endrule

    function Bool bValid(Bit#(1) valid);
        bValid = valid == 1;
    endfunction

    function Bool bLastBeat(Bit#(128) keep, Bit#(13) bytesSeenReg,
                            Bit#(13) expectedKeepReg);
        Bit#(14) lastRemaining = zeroExtend(expectedKeepReg) - zeroExtend(bytesSeenReg);
        Bit#(13) remaining = truncate(lastRemaining);
        Bit#(128) expectedMask = payloadKeep(remaining);
        bLastBeat = bytesSeenReg < expectedKeepReg && keep == expectedMask;
    endfunction

    function Bool bOverrun(Bit#(1) eop, Bit#(128) keep, Bit#(13) bytesSeenReg,
                           Bit#(13) expectedKeepReg);
        Bit#(14) remainingBytes = zeroExtend(expectedKeepReg) - zeroExtend(bytesSeenReg);
        Bit#(13) remaining = truncate(remainingBytes);
        Bit#(128) validBytes = payloadKeep(remaining);
        bOverrun = eop == 1 && bytesSeenReg <= expectedKeepReg
                   && (keep & ~validBytes) != 0;
    endfunction

    function Bool bValidForForward(RetxFetchBeatHw b);
        Bit#(8) reason =
            !bValid(b.valid) ? 1 :
            b.fetchId != fetchId ? 2 :
            (beatsSeen == 0 && b.sop == 0) ? 3 :
            (b.eop == 1 && bLastBeat(b.keep, bytesSeen, expectedKeep) == False) ? 4 :
            (b.eop == 1 && b.last == 0) ? 5 :
            bOverrun(b.eop, b.keep, bytesSeen, expectedKeep) ? 6 : 0;
        bValidForForward = reason == 0;
    endfunction

    rule forwardFetch (phase == FETCH && beatQ.notEmpty
                       && resultQ.notFull && doneQ.notFull
                       && descQ.notFull && m3BeatQ.notFull
                       && bValidForForward(beatQ.first));
        let b = beatQ.first;
        beatQ.deq;
        if (!descSent) begin
            descSent <= True;
            RetxM3DescHw d = unpack(0);
            d.qpn = cur.qpn; d.destQpn = grant.destQpn;
            d.qpEpoch = cur.qp_epoch;
            d.requestId = grant.requestId; d.psn = cur.psn;
            d.packetIndex = grant.packetIndex;
            d.packetCount = grant.packetCount;
            d.pmtu = grant.pmtu; d.opcode = grant.opcode;
            d.remoteAddr = grant.remoteAddr; d.remoteKey = grant.remoteKey;
            d.messageOffset = grant.messageOffset;
            d.payloadLength = grant.payloadLength;
            d.messageLength = grant.messageLength;
            d.first = grant.first; d.last = grant.last;
            d.wireProfile = grant.wireProfile; d.evProfile = grant.evProfile;
            d.mrcMsn = grant.mrcMsn;
            descQ.enq(d);
        end
        RetxM3BeatHw mb = unpack(0);
        mb.requestId = grant.requestId;
        mb.psn = cur.psn;
        mb.data = b.data; mb.keep = b.keep; mb.sop = b.sop; mb.eop = b.eop;
        m3BeatQ.enq(mb);
        beatsSeen <= beatsSeen + 1;
        bytesSeen <= bytesSeen + zeroExtend(popcount(b.keep));
        if (b.eop == 1) begin
            resultQ.enq(mkResult(cur, 2, 0, 1)); // SENT, terminal
            // All bytes now have independently owned M3 FIFO copies.
            doneQ.enq(grant.replayHandle);
            phase <= IDLE;
        end
    endrule

    // Bad metadata consumes the beat but never creates even a partial M3
    // descriptor/beat. Retry later; the replay lease is explicitly done.
    rule rejectBadFetch (phase == FETCH && beatQ.notEmpty
                         && resultQ.notFull && doneQ.notFull
                         && !bValidForForward(beatQ.first));
        let b = beatQ.first;
        Bit#(8) reason =
            !bValid(b.valid) ? 1 :
            b.fetchId != fetchId ? 2 :
            (beatsSeen == 0 && b.sop == 0) ? 3 :
            (b.eop == 1 && bLastBeat(b.keep, bytesSeen, expectedKeep) == False) ? 4 :
            (b.eop == 1 && b.last == 0) ? 5 :
            bOverrun(b.eop, b.keep, bytesSeen, expectedKeep) ? 6 : 0;
        beatQ.deq;
        resultQ.enq(mkResult(cur, 4, reason, 1)); // FETCH_ERROR, retryable
        doneQ.enq(grant.replayHandle);
        phase <= IDLE;
    endrule
    interface retryIn = (interface PipeIn#(RetxRetryEntry);
        method Action enq(RetxRetryEntry value) if (retryQ.notFull);
            retryQ.enq(value);
        endmethod
        method Bit#(1) notFull = pack(retryQ.notFull);
    endinterface);
    interface admissionReqOut = toPipeOut(admQ);
    interface admissionGrantIn = toPipeIn(grantQ);
    interface fetchReqOut = toPipeOut(fetchQ);
    interface fetchBeatIn = toPipeIn(beatQ);
    interface m3DescOut = toPipeOut(descQ);
    interface m3BeatOut = toPipeOut(m3BeatQ);
    interface resultOut = toPipeOut(resultQ);
    interface retryDoneOut = toPipeOut(doneQ);
    method Action configure(Bit#(32) hostS, Bit#(32) nicS);
        hostSession <= hostS; nicSession <= nicS;
    endmethod
    method Bit#(1) busy = phase == IDLE ? 0 : 1;
endmodule

endpackage
