package RetxReplayStore;

import Assert :: *;
import FIFOF :: *;
import RegFile :: *;
import Vector :: *;

import CommonTypes :: *;
import E2eTypes :: *;
import RetxTypes :: *;
import TxTypes :: *;

// M9 owns allocation/retirement; the store owns bytes until its retired ACK.
// Admission leases in M9 cover queued grants/fetches through M11's final copy.
interface RetxReplayStoreIfc;
    interface PipeIn#(Tuple2#(Bit#(32), Bit#(13))) allocateIn;
    interface PipeIn#(Bit#(32)) retireIn;
    interface PipeOut#(Bit#(32)) retiredOut;
    interface PipeIn#(RetxReplayWriteHw) writeIn;
    interface PipeIn#(RetxFetchReqHw) fetchReqIn;
    interface PipeOut#(RetxFetchBeatHw) fetchBeatOut;
endinterface

module mkRetxReplayStore(RetxReplayStoreIfc);
    RegFile#(Bit#(11), Bit#(1024)) memory <- mkRegFileFull;
    Reg#(Vector#(64, Bit#(32))) tags <- mkReg(replicate(0));
    Reg#(Vector#(64, Bit#(13))) lengths <- mkRegU;
    Reg#(Vector#(64, Bit#(6))) written <- mkRegU;
    Reg#(Bit#(64)) allocated <- mkReg(0);
    Reg#(Bit#(64)) ready <- mkReg(0);

    FIFOF#(Tuple2#(Bit#(32), Bit#(13))) allocateQ <- mkSizedFIFOF(4);
    FIFOF#(Bit#(32)) retireQ <- mkFIFOF;
    FIFOF#(Bit#(32)) retiredQ <- mkFIFOF;
    FIFOF#(RetxReplayWriteHw) writeQ <- mkSizedFIFOF(8);
    FIFOF#(RetxFetchReqHw) requestQ <- mkSizedFIFOF(4);
    FIFOF#(RetxFetchBeatHw) beatQ <- mkSizedFIFOF(8);

    Reg#(Bool) active <- mkReg(False);
    Reg#(Bit#(16)) fetchId <- mkReg(0);
    Reg#(Bit#(32)) replayHandle <- mkReg(0);
    Reg#(Bit#(13)) remaining <- mkReg(0);
    Reg#(Bit#(5)) wordIndex <- mkReg(0);

    rule allocateSlot (allocateQ.notEmpty);
        match {.handle, .length} = allocateQ.first;
        Bit#(6) idx = truncate(handle);
        Bit#(26) previous = tags[idx][31:6];
        dynamicAssert(allocated[idx] == 0, "RETX_REPLAY_ALLOCATE_LIVE_SLOT");
        dynamicAssert(previous != '1 && handle[31:6] == previous + 1,
                      "RETX_REPLAY_ALLOCATE_GENERATION");
        dynamicAssert(length != 0 && length <= 4096, "RETX_REPLAY_ALLOCATE_LENGTH");
        tags <= update(tags, idx, handle);
        lengths <= update(lengths, idx, length);
        written <= update(written, idx, 0);
        allocated <= allocated | (64'h1 << idx);
        ready <= ready & ~(64'h1 << idx);
        allocateQ.deq;
    endrule

    rule acceptWrite (writeQ.notEmpty && !allocateQ.notEmpty);
        let write = writeQ.first;
        Bit#(6) idx = truncate(write.replayHandle);
        // A retired writer may still have FIFO copies in transit. Full identity
        // validation discards them rather than corrupting a newly allocated row.
        if (allocated[idx] == 1 && tags[idx] == write.replayHandle) begin
            dynamicAssert(write.beatIndex < 32 && zeroExtend(written[idx]) == write.beatIndex
                          && ready[idx] == 0, "RETX_REPLAY_WRITE_ORDER");
            memory.upd({idx, write.beatIndex[4:0]}, write.data);
            Bit#(6) count = written[idx] + 1;
            written <= update(written, idx, count);
            if (zeroExtend(count) * 128 >= lengths[idx])
                ready <= ready | (64'h1 << idx);
        end
        writeQ.deq;
    endrule

    // Retirement cannot pass a queued or active read. Queued response beats are
    // independent copies and no longer borrow packet memory.
    rule retireSlot (retireQ.notEmpty && !active && !requestQ.notEmpty
                     && !allocateQ.notEmpty && retiredQ.notFull);
        let handle = retireQ.first;
        Bit#(6) idx = truncate(handle);
        dynamicAssert(allocated[idx] == 1 && tags[idx] == handle,
                      "RETX_REPLAY_RETIRE_IDENTITY");
        allocated <= allocated & ~(64'h1 << idx);
        ready <= ready & ~(64'h1 << idx);
        retiredQ.enq(handle);
        retireQ.deq;
    endrule

    rule startFetch (!active && requestQ.notEmpty && !allocateQ.notEmpty);
        let request = requestQ.first;
        Bit#(6) idx = truncate(request.replayHandle);
        Bool valid = allocated[idx] == 1 && tags[idx] == request.replayHandle
                     && request.offset == 0 && request.length == lengths[idx];
        if (!valid) begin
            RetxFetchBeatHw invalid = unpack(0);
            invalid.fetchId = request.fetchId;
            invalid.sop = 1; invalid.eop = 1; invalid.last = 1;
            beatQ.enq(invalid);
            requestQ.deq;
        end
        else if (ready[idx] == 1) begin
            fetchId <= request.fetchId;
            replayHandle <= request.replayHandle;
            remaining <= request.length;
            wordIndex <= 0;
            active <= True;
            requestQ.deq;
        end
    endrule

    rule emitBeat (active && beatQ.notFull);
        Bit#(13) count = remaining > 128 ? 128 : remaining;
        Bit#(1) last = pack(remaining <= 128);
        beatQ.enq(RetxFetchBeatHw {
            fetchId: fetchId,
            data: memory.sub({replayHandle[5:0], wordIndex}),
            keep: byteMask128(truncate(count)),
            sop: pack(wordIndex == 0), eop: last, valid: 1, last: last
        });
        remaining <= remaining - count;
        wordIndex <= wordIndex + 1;
        if (last == 1) active <= False;
    endrule

    interface allocateIn = toPipeIn(allocateQ);
    interface retireIn = toPipeIn(retireQ);
    interface retiredOut = toPipeOut(retiredQ);
    interface writeIn = toPipeIn(writeQ);
    interface fetchReqIn = toPipeIn(requestQ);
    interface fetchBeatOut = toPipeOut(beatQ);
endmodule

endpackage
