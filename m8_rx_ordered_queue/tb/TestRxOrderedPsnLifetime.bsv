package TestRxOrderedPsnLifetime;
import CommonTypes::*;
import RxTypes::*;
import RxOrderedQueueManager::*;

(* synthesize *)
module mkTestRxOrderedPsnLifetime(Empty);
    let dut <- mkRxOrderedQueueManager;
    Reg#(Bit#(4)) phase <- mkReg(0);
    Reg#(Bit#(24)) sent <- mkReg(0);
    Reg#(Bit#(26)) cycles <- mkReg(0);

    rule watchdog;
        cycles <= cycles + 1;
        if (cycles == 40000000)
            $fatal(1, "M8 PSN lifetime timeout: phase=%0d retired=%0d watermark=%0h", phase, sent, dut.dmaAckPsn(0));
        if (dut.faulted) $fatal(1, "M8 valid long-lifetime flag caused fail-stop");
    endrule
    rule configure(phase == 0);
        RxQpConfig cfg = unpack(0);
        cfg.valid = True;
        cfg.qpn = 7;
        cfg.initialPsn = 100;
        cfg.rkey = 32'h1234;
        cfg.virtualBase = 64'h2000;
        cfg.physicalBase = 64'h8000;
        cfg.regionBytes = 4096;
        cfg.remoteWrite = True;
        dut.configure(0, cfg);
        dut.configureEpoch(1);
        phase <= 1;
    endrule
    rule start(phase == 1);
        dut.start;
        phase <= 2;
    endrule
    rule firstFlag(phase == 2);
        dut.orderedFlagIn.enq(RxOrderedFlagIngress{qpn:7, barrierPsn:99,
            flagAddr:64'h2000, rkey:32'h1234, value:1});
        phase <= 3;
    endrule
    rule firstRequest(phase == 3);
        let request = dut.flagRequestOut.first;
        if (request.orderedSeq != 0 || request.barrierPsn != 99)
            $fatal(1, "Wrong first flag request");
        dut.flagRequestOut.deq;
        phase <= 4;
    endrule
    rule queuedFlag(phase == 4);
        dut.orderedFlagIn.enq(RxOrderedFlagIngress{qpn:7, barrierPsn:100,
            flagAddr:64'h2004, rkey:32'h1234, value:2});
        phase <= 5;
    endrule
    // Keep the first flag's response blocked while retiring real consecutive
    // packets past the half-range boundary. No test-only state poke or ACK jump.
    rule retirePackets(phase == 5 && sent < 24'h800002);
        RxDmaRetire retired = unpack(0);
        retired.globalSeq = zeroExtend(sent);
        retired.qp = 0;
        retired.qpn = 7;
        retired.psn = 100 + sent;
        retired.success = True;
        retired.ackValid = True;
        retired.ackPsnAfterMerge = 100 + sent;
        dut.retireIn.enq(retired);
        sent <= sent + 1;
    endrule
    rule unblockFirst(phase == 5 && sent == 24'h800002 && dut.dmaAckPsn(0) == 24'h800065);
        dut.flagResponseIn.enq(RxFlagDmaResponse{orderedSeq:0, epoch:1, success:True});
        phase <= 6;
    endrule
    rule secondRequest(phase == 6);
        let request = dut.flagRequestOut.first;
        if (request.orderedSeq != 1 || request.barrierPsn != 100)
            $fatal(1, "Wrong queued flag request after long DMA progress");
        dut.flagRequestOut.deq;
        phase <= 7;
    endrule
    rule respondSecond(phase == 7);
        dut.flagResponseIn.enq(RxFlagDmaResponse{orderedSeq:1, epoch:1, success:True});
        phase <= 8;
    endrule
    rule lateFlag(phase == 8);
        dut.orderedFlagIn.enq(RxOrderedFlagIngress{qpn:7, barrierPsn:24'h800065,
            flagAddr:64'h2008, rkey:32'h1234, value:3});
        phase <= 9;
    endrule
    rule finalRequest(phase == 9);
        let request = dut.flagRequestOut.first;
        if (request.orderedSeq != 2 || request.barrierPsn != 24'h800065)
            $fatal(1, "Wrong late flag request");
        dut.flagRequestOut.deq;
        $display("PASS: 8388610 consecutive retires preserve queued and late ordered flags");
        $finish(0);
    endrule
    rule drainCredit;
        dut.creditOut.deq;
    endrule
endmodule
endpackage
