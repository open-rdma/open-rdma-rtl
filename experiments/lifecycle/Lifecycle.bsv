package Lifecycle;

import RetxTop::*;
import RetxReplayStore::*;
import RetxTypes::*;
import E2eTypes::*;
import CommonTypes::*;
import Connectable::*;

// Test-only backpressure controls. The trace is emitted by the same atomic
// rules that transfer ownership; it has no ready signal and cannot stall them.
interface Lifecycle;
    interface RetxTopIfc manager;
    interface PipeIn#(RetxReplayWriteHw) capture;
    method Action hold(Bool fetch, Bool ack);
endinterface

(* synthesize *)
module mkLifecycle(Lifecycle);
    let top <- mkRetxTop;
    let store <- mkRetxReplayStore;
    Reg#(Bool) blockFetch <- mkReg(False);
    Reg#(Bool) blockAck <- mkReg(False);

    rule allocate;
        match {.tag, .len} = top.replayAllocateOut.first;
        store.allocateIn.enq(tuple2(tag, len));
        top.replayAllocateOut.deq;
        $display("OWNER %0t allocate %0d %0d", $time, tag, len);
    endrule
    rule fetchRequest;
        let req = top.fetchReqOut.first;
        store.fetchReqIn.enq(req);
        top.fetchReqOut.deq;
        $display("OWNER %0t fetch %0d %0d", $time, req.replayHandle, req.fetchId);
    endrule
    rule fetchResponse (!blockFetch);
        let beat = store.fetchBeatOut.first;
        top.fetchBeatIn.enq(beat);
        store.fetchBeatOut.deq;
        $display("OWNER %0t beat %0d %0d", $time, beat.fetchId, beat.last);
    endrule
    rule retire;
        let tag = top.replayRetireOut.first;
        store.retireIn.enq(tag);
        top.replayRetireOut.deq;
        $display("OWNER %0t retire %0d 0", $time, tag);
    endrule
    rule retired (!blockAck);
        let tag = store.retiredOut.first;
        top.replayRetiredIn.enq(tag);
        store.retiredOut.deq;
        $display("OWNER %0t retired %0d 0", $time, tag);
    endrule
    method Action hold(Bool fetch, Bool ack);
        blockFetch <= fetch;
        blockAck <= ack;
    endmethod
    interface manager = top;
    interface capture = store.writeIn;
endmodule
endpackage
