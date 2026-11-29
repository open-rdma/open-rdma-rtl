// 低引脚综合入口：32-bit ready/valid 命令流，不自动消费核心输出。
package RxOrderedQueueSynth;
import RWire::*;
import CommonTypes::*;
import TxTypes::*;
import RxTypes::*;
import RxOrderedQueueManager::*;

typedef enum { SYNTH_HEADER, SYNTH_PAYLOAD, SYNTH_EXECUTE, SYNTH_REGISTER,
    SYNTH_RESPONSE } RxOrderedSynthPhase deriving(Bits, Eq, FShow);

interface RxOrderedQueueSynthIfc;
    (* always_ready, always_enabled, prefix="" *)
    method Action drive((* port="cmd_data" *) Bit#(32) commandDataIn,
        (* port="cmd_valid" *) Bool commandValidIn,
        (* port="rsp_ready" *) Bool responseReadyIn);
    (* always_ready, result="cmd_ready", prefix="" *) method Bool cmdReady;
    (* always_ready, result="rsp_data", prefix="" *) method Bit#(32) rspData;
    (* always_ready, result="rsp_valid", prefix="" *) method Bool rspValid;
    (* always_ready, result="faulted", prefix="" *) method Bool faulted;
endinterface

function Bit#(8) rxSynthCommandWords(Bit#(8) opcode);
    case (opcode)
        8'h00, 8'h02, 8'h30, 8'h31, 8'h32, 8'h33,
        8'h40, 8'h41, 8'h42, 8'h43: return 0;
        8'h01: return 1;
        8'h10, 8'h11, 8'h12, 8'h13: return 9;
        8'h20, 8'h21: return 6;
        8'h22: return 3;
        default: return 8'hff;
    endcase
endfunction

function Bool rxSynthPayloadValid(Bit#(8) opcode, Bit#(288) payload);
    case (opcode)
        8'h01: return payload[287:16] == 0;
        8'h10, 8'h11, 8'h12, 8'h13: return payload[287:277] == 0;
        8'h20: return payload[287:190] == 0;
        8'h21: return payload[287:176] == 0;
        8'h22: return payload[287:81] == 0;
        default: return True;
    endcase
endfunction

// 固定字数对齐，避免变量移位器。
function Bit#(256) rxSynthResponse(Bit#(8) opcode, Bit#(8) status,
        Bit#(8) words, Bit#(224) payload);
    Bit#(32) header = {8'h52, opcode, words, status};
    case (words)
        0: return {header, 224'b0};
        1: return {header, payload[31:0], 192'b0};
        2: return {header, payload[63:0], 160'b0};
        3: return {header, payload[95:0], 128'b0};
        7: return {header, payload};
        default: return {header, 224'b0};
    endcase
endfunction

(* synthesize *)
module mkRxOrderedQueueSynth(RxOrderedQueueSynthIfc);
    let core <- mkRxOrderedQueueManager;
    Reg#(RxOrderedSynthPhase) phase <- mkReg(SYNTH_HEADER);
    Reg#(Bit#(8)) opcode <- mkReg(0);
    Reg#(Bit#(4)) remaining <- mkReg(0);
    Reg#(Bit#(288)) commandPayload <- mkReg(0);
    Reg#(Bool) started <- mkReg(False);
    Reg#(Bool) epochSet <- mkReg(False);
    Reg#(Bit#(4)) configured <- mkReg(0);
    Reg#(Bit#(8)) replyStatus <- mkReg(0);
    Reg#(Bit#(8)) replyWords <- mkReg(0);
    Reg#(Bit#(224)) replyPayload <- mkReg(0);
    Reg#(Bit#(256)) responseShift <- mkReg(0);
    Reg#(Bit#(4)) responseRemaining <- mkReg(0);
    Wire#(Bit#(32)) commandDataWire <- mkDWire(0);
    Wire#(Bool) commandValidWire <- mkDWire(False);
    Wire#(Bool) responseReadyWire <- mkDWire(False);

    rule receiveHeader(phase == SYNTH_HEADER && commandValidWire);
        Bit#(8) op = commandDataWire[23:16];
        Bit#(8) words = commandDataWire[15:8];
        Bool valid = commandDataWire[31:24] == 8'h4d && commandDataWire[7:0] == 0
            && words == rxSynthCommandWords(op) && words <= 9;
        opcode <= op;
        commandPayload <= 0;
        remaining <= truncate(words);
        replyPayload <= 0;
        replyWords <= 0;
        replyStatus <= valid ? 0 : 2;
        phase <= !valid ? SYNTH_REGISTER
            : (words == 0 ? SYNTH_EXECUTE : SYNTH_PAYLOAD);
    endrule
    rule receivePayload(phase == SYNTH_PAYLOAD && commandValidWire);
        Bit#(288) nextPayload = {commandPayload[255:0], commandDataWire};
        commandPayload <= nextPayload;
        remaining <= remaining - 1;
        if (remaining == 1) begin
            if (rxSynthPayloadValid(opcode, nextPayload)) phase <= SYNTH_EXECUTE;
            else begin
                replyStatus <= 2;
                phase <= SYNTH_REGISTER;
            end
        end
    endrule

    rule executeStatus(phase == SYNTH_EXECUTE && opcode == 8'h00);
        Bit#(32) status = 0;
        status[0] = pack(core.faulted);
        status[1] = pack(started);
        status[2] = pack(epochSet);
        status[6:3] = configured;
        status[7] = core.retireIn.notFull;
        status[8] = core.orderedFlagIn.notFull;
        status[9] = core.flagResponseIn.notFull;
        status[10] = core.flagRequestOut.notEmpty;
        status[11] = core.creditOut.notEmpty;
        status[12] = core.completionOut.notEmpty;
        status[13] = core.errorOut.notEmpty;
        replyPayload <= zeroExtend(status);
        replyWords <= 1;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeEpoch(phase == SYNTH_EXECUTE && opcode == 8'h01 && !started);
        core.configureEpoch(truncate(commandPayload));
        epochSet <= True;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeStart(phase == SYNTH_EXECUTE && opcode == 8'h02 && !started && epochSet);
        core.start;
        started <= True;
        phase <= SYNTH_REGISTER;
    endrule
    // 拒绝规则不能调用 guarded 方法，否则可能无法返回拒绝响应。
    rule rejectLifecycle(phase == SYNTH_EXECUTE
            && (((opcode == 8'h01 || (opcode >= 8'h10 && opcode <= 8'h13)) && started)
                || (opcode == 8'h02 && (started || !epochSet))));
        replyStatus <= 3;
        phase <= SYNTH_REGISTER;
    endrule
    for (Integer i = 0; i < 4; i = i + 1) begin
        rule executeConfig(phase == SYNTH_EXECUTE && opcode == fromInteger(16 + i) && !started);
            core.configure(fromInteger(i), unpack(truncate(commandPayload)));
            configured <= configured | (1 << i);
            phase <= SYNTH_REGISTER;
        endrule
        rule executeAck(phase == SYNTH_EXECUTE && opcode == fromInteger(64 + i));
            replyPayload <= zeroExtend(core.dmaAckPsn(fromInteger(i)));
            replyWords <= 1;
            phase <= SYNTH_REGISTER;
        endrule
    end
    rule executeRetire(phase == SYNTH_EXECUTE && opcode == 8'h20 && core.retireIn.notFull == 1);
        core.retireIn.enq(unpack(truncate(commandPayload)));
        phase <= SYNTH_REGISTER;
    endrule
    rule rejectRetire(phase == SYNTH_EXECUTE && opcode == 8'h20 && core.retireIn.notFull == 0);
        replyStatus <= 3;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeFlag(phase == SYNTH_EXECUTE && opcode == 8'h21 && core.orderedFlagIn.notFull == 1);
        core.orderedFlagIn.enq(unpack(truncate(commandPayload)));
        phase <= SYNTH_REGISTER;
    endrule
    rule rejectFlag(phase == SYNTH_EXECUTE && opcode == 8'h21 && core.orderedFlagIn.notFull == 0);
        replyStatus <= 3;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeFlagResponse(phase == SYNTH_EXECUTE && opcode == 8'h22
            && started && !core.faulted && core.flagResponseIn.notFull == 1);
        core.flagResponseIn.enq(unpack(truncate(commandPayload)));
        phase <= SYNTH_REGISTER;
    endrule
    rule rejectFlagResponse(phase == SYNTH_EXECUTE && opcode == 8'h22
            && (!started || core.faulted || core.flagResponseIn.notFull == 0));
        replyStatus <= 3;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeGetRequest(phase == SYNTH_EXECUTE && opcode == 8'h30 && core.flagRequestOut.notEmpty == 1);
        replyPayload <= pack(core.flagRequestOut.first);
        replyWords <= 7;
        core.flagRequestOut.deq;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeGetCredit(phase == SYNTH_EXECUTE && opcode == 8'h31 && core.creditOut.notEmpty == 1);
        replyPayload <= zeroExtend(pack(core.creditOut.first));
        replyWords <= 3;
        core.creditOut.deq;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeGetCompletion(phase == SYNTH_EXECUTE && opcode == 8'h32 && core.completionOut.notEmpty == 1);
        replyPayload <= zeroExtend(pack(core.completionOut.first));
        replyWords <= 3;
        core.completionOut.deq;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeGetError(phase == SYNTH_EXECUTE && opcode == 8'h33 && core.errorOut.notEmpty == 1);
        replyPayload <= zeroExtend(pack(core.errorOut.first));
        replyWords <= 2;
        core.errorOut.deq;
        phase <= SYNTH_REGISTER;
    endrule
    rule executeGetEmpty(phase == SYNTH_EXECUTE
            && ((opcode == 8'h30 && core.flagRequestOut.notEmpty == 0)
                || (opcode == 8'h31 && core.creditOut.notEmpty == 0)
                || (opcode == 8'h32 && core.completionOut.notEmpty == 0)
                || (opcode == 8'h33 && core.errorOut.notEmpty == 0)));
        replyStatus <= 1;
        phase <= SYNTH_REGISTER;
    endrule
    rule registerResponse(phase == SYNTH_REGISTER);
        responseShift <= rxSynthResponse(opcode, replyStatus, replyWords, replyPayload);
        responseRemaining <= truncate(replyWords + 1);
        phase <= SYNTH_RESPONSE;
    endrule
    rule sendResponse(phase == SYNTH_RESPONSE && responseReadyWire);
        responseShift <= {responseShift[223:0], 32'b0};
        responseRemaining <= responseRemaining - 1;
        if (responseRemaining == 1) phase <= SYNTH_HEADER;
    endrule
    method Action drive(Bit#(32) commandDataIn, Bool commandValidIn, Bool responseReadyIn);
        commandDataWire <= commandDataIn;
        commandValidWire <= commandValidIn;
        responseReadyWire <= responseReadyIn;
    endmethod
    method Bool cmdReady = phase == SYNTH_HEADER || phase == SYNTH_PAYLOAD;
    method Bit#(32) rspData = responseShift[255:224];
    method Bool rspValid = phase == SYNTH_RESPONSE;
    method Bool faulted = core.faulted;
endmodule
endpackage
