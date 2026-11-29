package RxPacketBufferQuartus;
import Vector::*;
import FIFOF::*;
import CommonTypes::*;
import RxTypes::*;
import RxPacketBuffer::*;

typedef enum {CMD_HEADER, CMD_ARGUMENTS, CMD_EXECUTE, RSP_HEADER, RSP_DATA}
    M4TestState deriving(Bits, Eq, FShow);

interface RxPacketBufferQuartusIfc;
    interface PipeIn#(Bit#(32)) command;
    interface PipeOut#(Bit#(32)) response;
endinterface

// 窄诊断端口只减少板级引脚；完整四 lane 的存储和数据路径仍然保留。
(* synthesize *)
module mkRxPacketBufferQuartus(RxPacketBufferQuartusIfc);
    let core <- mkRxPacketBuffer;
    FIFOF#(Bit#(32)) commandQ <- mkSizedFIFOF(4);
    FIFOF#(Bit#(32)) responseQ <- mkSizedFIFOF(4);
    Reg#(M4TestState) state <- mkReg(CMD_HEADER);
    Reg#(Bit#(8)) opcode <- mkReg(0);
    Reg#(RxLaneId) lane <- mkReg(0);
    Reg#(Bit#(4)) argumentsLeft <- mkReg(0);
    Reg#(Bit#(320)) arguments <- mkReg(0);
    Reg#(Bit#(832)) result <- mkReg(0);
    Reg#(Bit#(6)) resultWords <- mkReg(0);
    Reg#(Bit#(16)) status <- mkReg(0);

    rule receiveHeader(state == CMD_HEADER);
        let word = commandQ.first;
        commandQ.deq;
        Bit#(8) op = word[7:0];
        opcode <= op;
        lane <= word[9:8];
        Bit#(4) count = op == 1 ? 10 : ((op == 3 || op == 5) ? 1 : 0);
        argumentsLeft <= count;
        state <= count == 0 ? CMD_EXECUTE : CMD_ARGUMENTS;
    endrule

    rule receiveArguments(state == CMD_ARGUMENTS);
        arguments <= {commandQ.first, arguments[319:32]};
        commandQ.deq;
        argumentsLeft <= argumentsLeft - 1;
        if (argumentsLeft == 1) state <= CMD_EXECUTE;
    endrule

    function Action beginReply(Bit#(832) data, Bit#(6) words, Bit#(16) code);
        return action
            result <= data;
            resultWords <= words;
            status <= code;
            state <= RSP_HEADER;
        endaction;
    endfunction

    // 每种操作单独成 rule，不能让空的 frame/error FIFO 隐式阻塞其他命令。
    for (Integer i = 0; i < valueOf(RxLaneCount); i = i + 1) begin
        rule getStatus(state == CMD_EXECUTE && lane == fromInteger(i) && opcode == 0);
            Bit#(32) flags = 0;
            flags[0] = pack(core.ports[i].notFull);
            flags[1] = pack(core.frames[i].notEmpty);
            flags[2] = pack(core.readRequests[i].notFull);
            flags[3] = pack(core.readResponses[i].notEmpty);
            flags[4] = pack(core.releases[i].notFull);
            flags[5] = pack(core.errors[i].notEmpty);
            beginReply(zeroExtend(flags), 1, 0);
        endrule
        rule putBeat(state == CMD_EXECUTE && lane == fromInteger(i) && opcode == 1);
            core.ports[i].enq(RxWireBeat{data:arguments[255:0],
                be:arguments[287:256], sof:arguments[288], eof:arguments[289]});
            beginReply(0, 0, 0);
        endrule
        rule getFrame(state == CMD_EXECUTE && lane == fromInteger(i) && opcode == 2);
            beginReply(zeroExtend(pack(core.frames[i].first)), 26, 0);
            core.frames[i].deq;
        endrule
        rule putRead(state == CMD_EXECUTE && lane == fromInteger(i) && opcode == 3);
            core.readRequests[i].enq(unpack(arguments[309:288]));
            beginReply(0, 0, 0);
        endrule
        rule getRead(state == CMD_EXECUTE && lane == fromInteger(i) && opcode == 4);
            beginReply(zeroExtend(pack(core.readResponses[i].first)), 17, 0);
            core.readResponses[i].deq;
        endrule
        rule putRelease(state == CMD_EXECUTE && lane == fromInteger(i) && opcode == 5);
            core.releases[i].enq(unpack(arguments[301:288]));
            beginReply(0, 0, 0);
        endrule
        rule getError(state == CMD_EXECUTE && lane == fromInteger(i) && opcode == 6);
            beginReply(zeroExtend(pack(core.errors[i].first)), 2, 0);
            core.errors[i].deq;
        endrule
    end

    rule badCommand(state == CMD_EXECUTE && opcode > 6);
        beginReply(0, 0, 1);
    endrule

    rule emitHeader(state == RSP_HEADER);
        responseQ.enq({status, resultWords, lane, opcode});
        state <= resultWords == 0 ? CMD_HEADER : RSP_DATA;
    endrule

    rule emitData(state == RSP_DATA);
        responseQ.enq(result[31:0]);
        result <= result >> 32;
        resultWords <= resultWords - 1;
        if (resultWords == 1) state <= CMD_HEADER;
    endrule

    interface command = toPipeIn(commandQ);
    interface response = toPipeOut(responseQ);
endmodule
endpackage
