package RxRqQuartusTop;
import Vector::*;
import FIFOF::*;
import CommonTypes::*;
import RxTypes::*;
import RxRqBitmapManager::*;

typedef struct {
    Bit#(8) opcode;
    Bit#(8) index;
    Bit#(32) data;
} RxRqCommand deriving(Bits, Eq, FShow);

// 每个请求由 header、data 两个 32-bit word 组成；返回一个状态/数据 word。
interface RxRqQuartusTopIfc;
    method Action request(Bit#(32) word);
    method ActionValue#(Bit#(32)) response;
    method Bool faulted;
endinterface

(* synthesize *)
module mkRxRqQuartusTop(RxRqQuartusTopIfc);
    let core <- mkRxRqBitmapManager;
    FIFOF#(Bit#(32)) requests <- mkSizedFIFOF(2);
    FIFOF#(Bit#(32)) responses <- mkSizedFIFOF(2);
    FIFOF#(RxRqCommand) commands <- mkSizedFIFOF(2);
    Reg#(Bool) awaitingData <- mkReg(False);
    Reg#(Bit#(32)) header <- mkRegU;
    Reg#(Bool) started <- mkReg(False);
    Vector#(10, Reg#(Bit#(32))) staging <- replicateM(mkReg(0));
    Vector#(10, Reg#(Bit#(32))) snapshot <- replicateM(mkReg(0));

    function Action capture(Bit#(320) bits);
        action
            for (Integer i = 0; i < 10; i = i + 1)
                snapshot[i] <= bits[i*32+31:i*32];
        endaction
    endfunction
    Vector#(10, Bit#(32)) staged = readVReg(staging);
    Bit#(320) stagedBits = 0;
    for (Integer i = 0; i < 10; i = i + 1)
        stagedBits[i*32+31:i*32] = staged[i];
    let cmd = commands.first;

    rule takeHeader(!awaitingData);
        header <= requests.first;
        requests.deq;
        awaitingData <= True;
    endrule
    rule takeData(awaitingData);
        commands.enq(RxRqCommand{opcode:header[31:24], index:header[23:16], data:requests.first});
        requests.deq;
        awaitingData <= False;
    endrule

    // 全部 staging word 由独立静态选择写入，避免宽 barrel shifter。
    for (Integer i = 0; i < 10; i = i + 1) begin
        rule writeWord(cmd.opcode == 8'h01 && cmd.index == fromInteger(i));
            staging[i] <= cmd.data;
            responses.enq(0);
            commands.deq;
        endrule
        rule readWord(cmd.opcode == 8'h02 && cmd.index == fromInteger(i));
            responses.enq(snapshot[i]);
            commands.deq;
        endrule
    end
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        rule configureQp(cmd.opcode == 8'h10 && cmd.index == fromInteger(i) && !started);
            core.configure(fromInteger(i), unpack(truncate(stagedBits)));
            responses.enq(0);
            commands.deq;
        endrule
        // 非阻塞 TRY：核心满时立即 BUSY，仍可继续发出排空输出的命令。
        rule injectPacket(cmd.opcode == 8'h20 && cmd.index == fromInteger(i)
                && core.packets[i].notFull == 1);
            core.packets[i].enq(unpack(truncate(stagedBits)));
            responses.enq(0);
            commands.deq;
        endrule
        rule injectBusy(cmd.opcode == 8'h20 && cmd.index == fromInteger(i)
                && core.packets[i].notFull == 0);
            responses.enq(core.faulted ? 4 : 1);
            commands.deq;
        endrule
        rule getAdmitted(cmd.opcode == 8'h30 && cmd.index == fromInteger(i)
                && core.admitted[i].notEmpty == 1);
            capture(zeroExtend(pack(core.admitted[i].first)));
            core.admitted[i].deq;
            responses.enq(0);
            commands.deq;
        endrule
        rule admittedEmpty(cmd.opcode == 8'h30 && cmd.index == fromInteger(i)
                && core.admitted[i].notEmpty == 0);
            responses.enq(2);
            commands.deq;
        endrule
        rule getRelease(cmd.opcode == 8'h31 && cmd.index == fromInteger(i)
                && core.releases[i].notEmpty == 1);
            capture(zeroExtend(pack(core.releases[i].first)));
            core.releases[i].deq;
            responses.enq(0);
            commands.deq;
        endrule
        rule releaseEmpty(cmd.opcode == 8'h31 && cmd.index == fromInteger(i)
                && core.releases[i].notEmpty == 0);
            responses.enq(2);
            commands.deq;
        endrule
        rule getProgress(cmd.opcode == 8'h34 && cmd.index == fromInteger(i));
            capture(zeroExtend(pack(core.progress(fromInteger(i)))));
            responses.enq(0);
            commands.deq;
        endrule
    end
    rule startCore(cmd.opcode == 8'h11 && !started);
        core.start;
        started <= True;
        responses.enq(0);
        commands.deq;
    endrule
    rule alreadyStarted((cmd.opcode == 8'h11 || cmd.opcode == 8'h10) && started);
        responses.enq(3);
        commands.deq;
    endrule
    rule getFeedback(cmd.opcode == 8'h32 && core.feedbackOut.notEmpty == 1);
        capture(zeroExtend(pack(core.feedbackOut.first)));
        core.feedbackOut.deq;
        responses.enq(0);
        commands.deq;
    endrule
    rule feedbackEmpty(cmd.opcode == 8'h32 && core.feedbackOut.notEmpty == 0);
        responses.enq(2);
        commands.deq;
    endrule
    rule getError(cmd.opcode == 8'h33 && core.errorOut.notEmpty == 1);
        capture(zeroExtend(pack(core.errorOut.first)));
        core.errorOut.deq;
        responses.enq(0);
        commands.deq;
    endrule
    rule errorEmpty(cmd.opcode == 8'h33 && core.errorOut.notEmpty == 0);
        responses.enq(2);
        commands.deq;
    endrule
    rule getStatus(cmd.opcode == 8'h35);
        Bit#(320) bits = zeroExtend(core.nextGlobalSeq);
        bits[64] = pack(core.faulted);
        bits[65] = pack(started);
        for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
            bits[66+i] = core.packets[i].notFull;
            bits[70+i] = core.admitted[i].notEmpty;
            bits[74+i] = core.releases[i].notEmpty;
        end
        bits[78] = core.feedbackOut.notEmpty;
        bits[79] = core.errorOut.notEmpty;
        capture(bits);
        responses.enq(0);
        commands.deq;
    endrule
    rule getAbi(cmd.opcode == 8'h00);
        responses.enq(32'h4d360001);
        commands.deq;
    endrule
    Bool wordOp = cmd.opcode == 8'h01 || cmd.opcode == 8'h02;
    Bool laneOp = cmd.opcode == 8'h10 || cmd.opcode == 8'h20 || cmd.opcode == 8'h30
        || cmd.opcode == 8'h31 || cmd.opcode == 8'h34;
    Bool otherOp = cmd.opcode == 0 || cmd.opcode == 8'h11 || cmd.opcode == 8'h32
        || cmd.opcode == 8'h33 || cmd.opcode == 8'h35;
    rule invalidCommand((wordOp && cmd.index >= 10) || (laneOp && cmd.index >= 4)
            || (!wordOp && !laneOp && !otherOp));
        responses.enq(3);
        commands.deq;
    endrule

    method Action request(Bit#(32) word);
        requests.enq(word);
    endmethod
    method ActionValue#(Bit#(32)) response;
        let word = responses.first;
        responses.deq;
        return word;
    endmethod
    method Bool faulted = core.faulted;
endmodule
endpackage
