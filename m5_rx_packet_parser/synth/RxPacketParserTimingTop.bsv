package RxPacketParserTimingTop;

import Vector::*;
import FIFOF::*;
import CommonTypes::*;
import RxTypes::*;
import RxPacketParser::*;

// 独立综合/测试入口；生产 RX 仍直接使用 mkRxPacketParser 的宽接口。
interface RxPacketParserTimingTopIfc;
    method Action command(Bit#(8) op, Bit#(32) data);
    interface PipeOut#(Bit#(32)) response;
endinterface

typedef struct {
    Bit#(8) op;
    Bit#(32) data;
} TimingCommand deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(4) kind;
    Bit#(2) lane;
    Bit#(4) channel;
    Bool counterZero;
    Bit#(32) data;
} DecodedCommand deriving(Bits, Eq, FShow);

(* synthesize *)
module mkRxPacketParserTimingTop(RxPacketParserTimingTopIfc);
    let parser <- mkRxPacketParser;
    FIFOF#(TimingCommand) commands <- mkSizedFIFOF(2);
    FIFOF#(DecodedCommand) decoded <- mkFIFOF;
    FIFOF#(Bit#(32)) responses <- mkFIFOF;
    Reg#(Bit#(160)) configShift <- mkReg(0);
    Reg#(Bit#(3)) configWords <- mkReg(0);
    // 26 word 装满后才能提交，不复位/清零 832-bit 数据寄存器。
    Reg#(Bit#(832)) frameShift <- mkRegU;
    Reg#(Bit#(5)) frameWords <- mkReg(0);
    Reg#(Bit#(224)) resultShift <- mkRegU;
    Reg#(Bit#(3)) resultWords <- mkReg(0);
    Reg#(Bit#(32)) submitted <- mkReg(0);
    Reg#(Bit#(32)) collected <- mkReg(0);

    function Bit#(11) readyMask();
        Bit#(11) mask = 0;
        for (Integer i = 0; i < 4; i = i + 1) begin
            mask[i] = pack(parser.packets[i].notEmpty);
            mask[i + 4] = pack(parser.releases[i].notEmpty);
        end
        mask[8] = pack(parser.feedbackOut.notEmpty);
        mask[9] = pack(parser.ecnOut.notEmpty);
        mask[10] = pack(parser.errorOut.notEmpty);
        return mask;
    endfunction

    // 32-bit channel 合法性检查先寄存，不与命令执行/响应多路选择串联。
    rule decodeCommand;
        let cmd = commands.first;
        decoded.enq(DecodedCommand{kind:cmd.op[7:4], lane:cmd.op[1:0],
            channel:cmd.data <= 10 ? truncate(cmd.data) : 15,
            counterZero:cmd.data == 0, data:cmd.data});
        commands.deq;
    endrule

    rule status(decoded.first.kind == 0);
        responses.enq({16'h4d35, readyMask(), resultWords,
            pack(configWords == 5), pack(frameWords == 26)});
        decoded.deq;
    endrule
    rule beginConfig(decoded.first.kind == 1);
        configShift <= 0;
        configWords <= 0;
        responses.enq(0);
        decoded.deq;
    endrule
    rule loadConfig(decoded.first.kind == 2);
        if (configWords < 5) begin
            configShift <= {decoded.first.data, configShift[159:32]};
            configWords <= configWords + 1;
            responses.enq(0);
        end
        else responses.enq(32'he0000002);
        decoded.deq;
    endrule
    rule commitConfig(decoded.first.kind == 3);
        if (configWords == 5) begin
            parser.configure(unpack(configShift));
            configWords <= 0;
            responses.enq(0);
        end
        else responses.enq(32'he0000002);
        decoded.deq;
    endrule
    rule beginFrame(decoded.first.kind == 4);
        frameWords <= 0;
        responses.enq(0);
        decoded.deq;
    endrule
    rule loadFrame(decoded.first.kind == 5);
        if (frameWords < 26) begin
            frameShift <= {decoded.first.data, frameShift[831:32]};
            frameWords <= frameWords + 1;
            responses.enq(0);
        end
        else responses.enq(32'he0000002);
        decoded.deq;
    endrule
    RxBufferedFrame stagedFrame = unpack(truncate(frameShift));
    Bool frameComplete = frameWords == 26 && frameShift[831:803] == 0;
    rule badFrame(decoded.first.kind == 6
            && (!frameComplete || stagedFrame.tag.lane != decoded.first.lane));
        responses.enq(!frameComplete ? 32'he0000002 : 32'he0000005);
        decoded.deq;
    endrule
    // 每 lane 静态实例化握手；错误响应不依赖被测输入 FIFO 的 ready。
    for (Integer i = 0; i < 4; i = i + 1) begin
        rule busyFrame(decoded.first.kind == 6
                && decoded.first.lane == fromInteger(i)
                && frameComplete && stagedFrame.tag.lane == fromInteger(i)
                && !unpack(parser.frames[i].notFull));
            // 不在命令队头等待：主机必须仍能发读输出命令来解除反压。
            responses.enq(32'he0000003);
            decoded.deq;
        endrule
        rule submitFrame(decoded.first.kind == 6
                && decoded.first.lane == fromInteger(i)
                && frameComplete && stagedFrame.tag.lane == fromInteger(i)
                && unpack(parser.frames[i].notFull));
            parser.frames[i].enq(stagedFrame);
            frameWords <= 0;
            submitted <= submitted + 1;
            responses.enq(0);
            decoded.deq;
        endrule
    end

    // BUSY/EMPTY 与读 FIFO 分开，不能让 first/deq 的隐式 guard 阻塞错误响应。
    for (Integer i = 0; i < 11; i = i + 1) begin
        rule unavailableResult(decoded.first.kind == 7
                && decoded.first.channel == fromInteger(i)
                && (resultWords != 0 || readyMask()[i] == 0));
            responses.enq(resultWords != 0 ? 32'he0000003 : 32'he0000004);
            decoded.deq;
        endrule
        rule selectResult(decoded.first.kind == 7
                && decoded.first.channel == fromInteger(i)
                && resultWords == 0 && readyMask()[i] == 1);
            Bit#(224) value = 0;
            Bit#(3) words = 0;
            Bit#(12) width = 0;
            if (i < 4) begin
                value = zeroExtend(pack(parser.packets[i].first));
                parser.packets[i].deq;
                words = 7;
                width = 217;
            end
            else if (i < 8) begin
                value = zeroExtend(pack(parser.releases[i - 4].first));
                parser.releases[i - 4].deq;
                words = 1;
                width = 14;
            end
            else if (i == 8) begin
                value = zeroExtend(pack(parser.feedbackOut.first));
                parser.feedbackOut.deq;
                words = 3;
                width = 80;
            end
            else if (i == 9) begin
                value = zeroExtend(pack(parser.ecnOut.first));
                parser.ecnOut.deq;
                words = 2;
                width = 52;
            end
            else begin
                value = zeroExtend(pack(parser.errorOut.first));
                parser.errorOut.deq;
                words = 2;
                width = 53;
            end
            resultShift <= value;
            resultWords <= words;
            collected <= collected + 1;
            responses.enq(32'h80000000 | (zeroExtend(width) << 8) | zeroExtend(words));
            decoded.deq;
        endrule
    end
    rule badSelection(decoded.first.kind == 7 && decoded.first.channel > 10);
        responses.enq(32'he0000001);
        decoded.deq;
    endrule
    rule readResult(decoded.first.kind == 8);
        if (resultWords == 0) responses.enq(32'he0000002);
        else begin
            responses.enq(resultShift[31:0]);
            resultShift <= {32'b0, resultShift[223:32]};
            resultWords <= resultWords - 1;
        end
        decoded.deq;
    endrule
    rule counters(decoded.first.kind == 9);
        responses.enq(decoded.first.counterZero ? submitted : collected);
        decoded.deq;
    endrule
    rule badCommand(decoded.first.kind > 9);
        responses.enq(32'he0000001);
        decoded.deq;
    endrule

    method Action command(Bit#(8) op, Bit#(32) data);
        commands.enq(TimingCommand{op:op, data:data});
    endmethod
    interface response = toPipeOut(responses);
endmodule
endpackage
