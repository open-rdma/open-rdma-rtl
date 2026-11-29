package M7QuartusTop;

import CommonTypes::*;
import RxTypes::*;
import RxDmaPlacement::*;

// 同 CLK 的分字诊断口；不是原生 DMA 带宽接口。
interface M7QuartusIfc;
    method Action shiftIn(Bit#(32) word);
    method Action execute(Bit#(4) operation, RxLaneId lane);
    method Bit#(32) responseWord;
    method Action advanceResponse;
    method Bit#(5) responseWords;
    method Bool busy;
    method Bool faulted;
endinterface

function Bit#(5) inputWords(Bit#(4) operation);
    case (operation)
        0: return 1;  // epoch
        1: return 10; // admitted: 291 bit
        2: return 3;  // completion: 83 bit
        3: return 17; // read response: 535 bit
        default: return 0;
    endcase
endfunction

(* synthesize *)
module mkM7QuartusTop(M7QuartusIfc);
    RxDmaPlacementIfc dut <- mkRxDmaPlacement;
    Reg#(Bit#(544)) staging <- mkRegU;
    Reg#(Bit#(5)) stagedWords <- mkReg(0);
    Reg#(Bit#(5)) submittedWords <- mkReg(0);
    Reg#(Bool) pending <- mkReg(False);
    Reg#(Bit#(4)) op <- mkReg(0);
    Reg#(RxLaneId) selectedLane <- mkReg(0);
    Reg#(Bit#(544)) reply <- mkRegU;
    Reg#(Bit#(5)) wordsLeft <- mkReg(0);

    Bool commandValid = op <= 10 && submittedWords == inputWords(op);

    function Action respond(Bit#(544) value, Bit#(5) words);
        action
            reply <= value;
            wordsLeft <= words;
            pending <= False;
        endaction
    endfunction

    rule rejectCommand(pending && wordsLeft == 0 && !commandValid);
        respond(zeroExtend(32'hbad00001), 1);
    endrule

    rule configure(pending && wordsLeft == 0 && commandValid && op == 0);
        dut.configureEpoch(truncate(staging));
        respond(0, 1);
    endrule

    // 静态连接每个 Pipe，命令寄存后再访问 DUT，避免外部 ready 组合穿透。
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        rule admit(pending && wordsLeft == 0 && commandValid && op == 1 && selectedLane == fromInteger(i));
            dut.admitted[i].enq(unpack(truncate(staging)));
            respond(0, 1);
        endrule
        rule complete(pending && wordsLeft == 0 && commandValid && op == 2 && selectedLane == fromInteger(i));
            dut.completions[i].enq(unpack(truncate(staging)));
            respond(0, 1);
        endrule
        rule readResponse(pending && wordsLeft == 0 && commandValid && op == 3 && selectedLane == fromInteger(i));
            dut.readResponses[i].enq(unpack(truncate(staging)));
            respond(0, 1);
        endrule
        rule getRequest(pending && wordsLeft == 0 && commandValid && op == 4 && selectedLane == fromInteger(i));
            respond(zeroExtend(pack(dut.requests[i].first)), 7);
            dut.requests[i].deq;
        endrule
        rule getPayload(pending && wordsLeft == 0 && commandValid && op == 5 && selectedLane == fromInteger(i));
            respond(zeroExtend(pack(dut.payloads[i].first)), 12);
            dut.payloads[i].deq;
        endrule
        rule getReadRequest(pending && wordsLeft == 0 && commandValid && op == 6 && selectedLane == fromInteger(i));
            respond(zeroExtend(pack(dut.readRequests[i].first)), 1);
            dut.readRequests[i].deq;
        endrule
        rule getRelease(pending && wordsLeft == 0 && commandValid && op == 7 && selectedLane == fromInteger(i));
            respond(zeroExtend(pack(dut.releases[i].first)), 1);
            dut.releases[i].deq;
        endrule
        rule getError(pending && wordsLeft == 0 && commandValid && op == 8 && selectedLane == fromInteger(i));
            respond(zeroExtend(pack(dut.errors[i].first)), 2);
            dut.errors[i].deq;
        endrule
    end

    rule getRetire(pending && wordsLeft == 0 && commandValid && op == 9);
        respond(zeroExtend(pack(dut.retireOut.first)), 6);
        dut.retireOut.deq;
    endrule
    rule getStatus(pending && wordsLeft == 0 && commandValid && op == 10);
        Bit#(98) status = zeroExtend(dut.retireHead);
        status[64] = pack(dut.faulted);
        status[65] = dut.retireOut.notEmpty;
        for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
            status[66 + i*8] = dut.admitted[i].notFull;
            status[67 + i*8] = dut.completions[i].notFull;
            status[68 + i*8] = dut.readResponses[i].notFull;
            status[69 + i*8] = dut.requests[i].notEmpty;
            status[70 + i*8] = dut.payloads[i].notEmpty;
            status[71 + i*8] = dut.readRequests[i].notEmpty;
            status[72 + i*8] = dut.releases[i].notEmpty;
            status[73 + i*8] = dut.errors[i].notEmpty;
        end
        respond(zeroExtend(status), 4);
    endrule

    // 输入 MSW-first；不足 32 bit 的高字补零，execute 后清空字计数。
    method Action shiftIn(Bit#(32) word) if (!pending && wordsLeft == 0 && stagedWords < 17);
        staging <= {staging[511:0], word};
        stagedWords <= stagedWords + 1;
    endmethod
    method Action execute(Bit#(4) operation, RxLaneId lane) if (!pending && wordsLeft == 0);
        op <= operation;
        selectedLane <= lane;
        submittedWords <= stagedWords;
        stagedWords <= 0;
        pending <= True;
    endmethod
    // 输出 LSW-first；读取 first 不消费，advance 才移位，支持任意长反压。
    method Bit#(32) responseWord if (wordsLeft != 0);
        return truncate(reply);
    endmethod
    method Action advanceResponse if (wordsLeft != 0);
        reply <= reply >> 32;
        wordsLeft <= wordsLeft - 1;
    endmethod
    method Bit#(5) responseWords = wordsLeft;
    method Bool busy = pending || wordsLeft != 0;
    method Bool faulted = dut.faulted;
endmodule
endpackage
