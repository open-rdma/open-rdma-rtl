package DmaPayloadCompactor;

import Assert :: *;
import FIFOF :: *;
import Vector :: *;

import CommonTypes :: *;
import DmaTypes :: *;
import TxTypes :: *;

// Compactor 位于 DMA Engine 与 Phase-A M2 之间。DMA raw beat保留
// 128B memory-window lane，keep可以non-prefix；M2要求从byte0开始、
// non-EOP满128B的canonical MessagePayloadBeat。本模块完成二者转换。
//
// 不变量：cycle boundary上的residual少于128B，因此加上一个raw beat后
// 最多255B，2048-bit working window足够容纳全部待处理数据。

interface DmaPayloadCompactorIfc;
    interface PipeIn#(DmaPayloadBeat) payloadIn;
    interface PipeOut#(MessagePayloadBeat) payloadOut;
endinterface

(* synthesize *)
module mkDmaPayloadCompactor(DmaPayloadCompactorIfc);
    FIFOF#(DmaPayloadBeat) rawQ <- mkFIFOF;
    FIFOF#(Tuple3#(DmaPayloadBeat, Bit#(7), Bit#(8))) decodedQ <- mkFIFOF;
    FIFOF#(Tuple2#(DmaPayloadBeat, Bit#(8))) compactQ <- mkFIFOF;

    // Mask invalid lanes before shifting. Keep the popcount and the two wide
    // shifts in separate stages, outside the residual/queue control loop.
    rule decodeRaw;
        DmaPayloadBeat raw = rawQ.first;
        rawQ.deq;
        dynamicAssert(raw.keep != 0, "DMA_COMPACTOR_ZERO_KEEP");
        dynamicAssert(dmaKeepIsContiguous(raw.keep),
            "DMA_COMPACTOR_NONCONTIGUOUS_KEEP");
        Vector#(128, Bit#(8)) mask = newVector;
        for (Integer i = 0; i < 128; i = i + 1)
            mask[i] = signExtend(raw.keep[i]);
        raw.data = raw.data & pack(mask);
        decodedQ.enq(tuple3(raw, truncate(dmaKeepOffset(raw.keep)),
                            dmaKeepCount(raw.keep)));
    endrule

    rule compactLanes;
        match {.item, .lane, .count} = decodedQ.first;
        DmaPayloadBeat raw = item;
        decodedQ.deq;
        raw.data = raw.data >> {lane, 3'b0};
        compactQ.enq(tuple2(raw, count));
    endrule

    Reg#(MessagePayloadBeat) outHead <- mkReg(unpack(0));
    Reg#(MessagePayloadBeat) outTail <- mkReg(unpack(0));
    Reg#(Bool) outHeadValid <- mkReg(False);
    Reg#(Bool) outTailValid <- mkReg(False);
    Wire#(Maybe#(MessagePayloadBeat)) outEnqReq <- mkDWire(tagged Invalid);
    Wire#(Bool) outDeqReq <- mkDWire(False);

    // output queue使用同一elastic commit模式，使M2消费当前beat时，本模块
    // 可以同拍发布下一beat并保持持续吞吐。
    rule commitOutputQueue;
        if (outDeqReq) begin
            case (outEnqReq) matches
                tagged Valid .value: begin
                    if (outTailValid) begin
                        outHead <= outTail;
                        outHeadValid <= True;
                        outTail <= value;
                        outTailValid <= True;
                    end else begin
                        outHead <= value;
                        outHeadValid <= True;
                        outTailValid <= False;
                    end
                end
                tagged Invalid: begin
                    outHead <= outTail;
                    outHeadValid <= outTailValid;
                    outTailValid <= False;
                end
            endcase
        end else begin
            case (outEnqReq) matches
                tagged Valid .value: begin
                    if (outHeadValid) begin
                        outTail <= value;
                        outTailValid <= True;
                    end else begin
                        outHead <= value;
                        outHeadValid <= True;
                    end
                end
            endcase
        end
    endrule

    // residual 始终低位对齐，cycle boundary 上保持少于 128 bytes。
    Reg#(Bit#(1024)) residual <- mkReg(0);
    Reg#(Bit#(8)) residualBytes <- mkReg(0);

    // currentTag/nextRawOffset校验输入仍属于同一message且没有逻辑byte gap；
    // outputOffset独立记录已经发布给M2的canonical byte数。
    Reg#(DmaWqeTag) currentTag <- mkReg(0);
    Reg#(DmaMessageLength) nextRawOffset <- mkReg(0);
    Reg#(DmaMessageLength) outputOffset <- mkReg(0);
    Reg#(Bool) inMessage <- mkReg(False);
    // endPending表示final raw beat已经被消费，但一次full输出后仍有不足128B
    // residual，需要在没有新输入的情况下主动生成最后一个EOP tail。
    Reg#(Bool) endPending <- mkReg(False);

    // The validated stream offset modulo 128 equals the byte count waiting
    // in residual. It can drive the append shifter without a feedback path.
    let rawHead = tpl_1(compactQ.first);
    let headValidBytes = tpl_2(compactQ.first);
    Bit#(9) suppliedBytes = zeroExtend(residualBytes) + zeroExtend(headValidBytes);
    Bool headNeedsOutput = suppliedBytes >= 128 || rawHead.last == 1;

    rule processRawBeat (!endPending && (!headNeedsOutput || !outTailValid));
        let raw = rawHead;
        let totalBytes = suppliedBytes;
        Bit#(2048) combined = zeroExtend(residual) |
            (zeroExtend(raw.data) << {raw.messageOffset[6:0], 3'b0});
        Bit#(33) nextRawWide = zeroExtend(raw.messageOffset) + zeroExtend(headValidBytes);
        dynamicAssert(zeroExtend(raw.messageOffset[6:0]) == residualBytes,
            "DMA_COMPACTOR_RESIDUAL_OFFSET");
        dynamicAssert(nextRawWide[32] == 0, "DMA_COMPACTOR_OFFSET_OVERFLOW");
        dynamicAssert(totalBytes <= 9'd255, "DMA_COMPACTOR_BUFFER_OVERFLOW");

        if (!inMessage) begin
            dynamicAssert(raw.first == 1, "DMA_COMPACTOR_MISSING_SOP");
            dynamicAssert(raw.messageOffset == 0, "DMA_COMPACTOR_FIRST_OFFSET");
        end else begin
            dynamicAssert(raw.first == 0, "DMA_COMPACTOR_DUPLICATE_SOP");
            dynamicAssert(raw.wqeTag == currentTag, "DMA_COMPACTOR_TAG_CHANGED");
            dynamicAssert(raw.messageOffset == nextRawOffset,
                "DMA_COMPACTOR_RAW_OFFSET");
        end

        compactQ.deq;
        // 供应达到128B时优先发布full beat。若这也是message精确结尾，则
        // 该full beat同时携带EOP；否则保存剩余byte。
        if (totalBytes >= 9'd128) begin
            Bit#(33) nextOutputWide = zeroExtend(outputOffset) + 33'd128;
            dynamicAssert(nextOutputWide[32] == 0,
                "DMA_COMPACTOR_OUTPUT_OFFSET_OVERFLOW");
            dynamicAssert(outputOffset[31:25] == 0,
                "DMA_COMPACTOR_PHASEA_OFFSET_OVERFLOW");
            Bool completesNow = raw.last == 1 && totalBytes == 9'd128;
            outEnqReq <= tagged Valid MessagePayloadBeat {
                requestId: raw.wqeTag,
                messageOffset: truncate(outputOffset),
                data: truncate(combined),
                keep: '1,
                messageSop: pack(outputOffset == 0),
                messageEop: pack(completesNow)
            };

            Bit#(9) remaining = totalBytes - 9'd128;
            if (completesNow) begin
                residual <= 0;
                residualBytes <= 0;
                currentTag <= 0;
                nextRawOffset <= 0;
                outputOffset <= 0;
                inMessage <= False;
                endPending <= False;
            end else begin
                residual <= combined[2047:1024];
                residualBytes <= truncate(remaining);
                outputOffset <= truncate(nextOutputWide);
                nextRawOffset <= truncate(nextRawWide);
                currentTag <= raw.wqeTag;
                inMessage <= True;
                endPending <= raw.last == 1;
            end
        end else if (raw.last == 1) begin
            // final供应不足128B时直接生成prefix-keep EOP，不等待下一message补齐。
            dynamicAssert(totalBytes != 0, "DMA_COMPACTOR_EMPTY_EOP");
            dynamicAssert(outputOffset[31:25] == 0,
                "DMA_COMPACTOR_PHASEA_OFFSET_OVERFLOW");
            Bit#(8) outputBytes = truncate(totalBytes);
            outEnqReq <= tagged Valid MessagePayloadBeat {
                requestId: raw.wqeTag,
                messageOffset: truncate(outputOffset),
                data: truncate(combined),
                keep: dmaKeepMask(0, outputBytes),
                messageSop: pack(outputOffset == 0),
                messageEop: 1
            };
            residual <= 0;
            residualBytes <= 0;
            currentTag <= 0;
            nextRawOffset <= 0;
            outputOffset <= 0;
            inMessage <= False;
            endPending <= False;
        end else begin
            // 普通短beat只进入residual，直到后续raw beat将供应量补到128B。
            residual <= truncate(combined);
            residualBytes <= truncate(totalBytes);
            currentTag <= raw.wqeTag;
            nextRawOffset <= truncate(nextRawWide);
            inMessage <= True;
        end
    endrule

    // final raw beat 可能先产生一个 full beat，再留下不足 128B 的尾部。
    rule flushPendingTail (endPending && !outTailValid);
        dynamicAssert(residualBytes != 0, "DMA_COMPACTOR_EMPTY_PENDING_EOP");
        dynamicAssert(outputOffset[31:25] == 0,
            "DMA_COMPACTOR_PHASEA_OFFSET_OVERFLOW");
        outEnqReq <= tagged Valid MessagePayloadBeat {
            requestId: currentTag,
            messageOffset: truncate(outputOffset),
            data: residual,
            keep: dmaKeepMask(0, residualBytes),
            messageSop: pack(outputOffset == 0),
            messageEop: 1
        };
        residual <= 0;
        residualBytes <= 0;
        currentTag <= 0;
        nextRawOffset <= 0;
        outputOffset <= 0;
        inMessage <= False;
        endPending <= False;
    endrule

    interface payloadIn = toPipeIn(rawQ);

    interface PipeOut payloadOut;
        method MessagePayloadBeat first if (outHeadValid);
            return outHead;
        endmethod
        method Action deq if (outHeadValid);
            outDeqReq <= True;
        endmethod
        method Bit#(1) notEmpty = pack(outHeadValid);
    endinterface
endmodule

endpackage
