package MrcTxBenchmark;
import CommonTypes::*;
import FIFOF::*;
import MrcTxScheduler::*;
import MrcTxTypes::*;
import TxTypes::*;

interface MrcTxBenchmarkIfc;
    interface PipeIn#(PacketDescriptor) firstDescriptorPipeIn;
    interface PipeIn#(PacketPayloadBeat) firstPayloadPipeIn;
    interface PipeIn#(PacketDescriptor) retryDescriptorPipeIn;
    interface PipeIn#(PacketPayloadBeat) retryPayloadPipeIn;
    interface PipeIn#(PacketDescriptor) orderedDescriptorPipeIn;
    interface PipeIn#(PacketPayloadBeat) orderedPayloadPipeIn;
    interface PipeIn#(PacketDescriptor) controlDescriptorPipeIn;
    interface PipeIn#(PacketPayloadBeat) controlPayloadPipeIn;

    interface PipeOut#(EthPacket) channel0PipeOut;
    interface PipeOut#(EthPacket) channel1PipeOut;
    interface PipeOut#(EthPacket) channel2PipeOut;
    interface PipeOut#(EthPacket) channel3PipeOut;
    interface PipeOut#(TxCommit) txCommitPipeOut;
    interface PipeOut#(TxEgressEvent) txEgressPipeOut;
    interface PipeIn#(MrcSourceProfileConfig) sourceRouteConfigPipeIn;
    interface PipeIn#(MrcEvEntryConfig) evEntryConfigPipeIn;
    interface PipeIn#(MrcPathTableEntry) pathTableConfigPipeIn;
    interface PipeIn#(MrcEvPolicyConfig) evPolicyConfigPipeIn;
    interface PipeIn#(MrcPortStatusUpdate) portStatusPipeIn;
    interface PipeIn#(MrcPathFeedback) pathFeedbackPipeIn;
    interface PipeOut#(MrcProbeRequest) probePipeOut;
    interface PipeOut#(MrcNoPathEvent) noPathPipeOut;
    interface PipeIn#(MrcTxCfgReq) configPipeIn;
    interface PipeOut#(CfgResp) configRespPipeOut;
endinterface

// Real depth-two FIFO boundaries retain backpressure and every interface bit.
(* synthesize *)
module mkMrcTxBenchmark(MrcTxBenchmarkIfc);
    let scheduler <- mkFourChannelTxScheduler;
    FIFOF#(PacketDescriptor) firstDescriptorPipeInQ <- mkFIFOF;
    FIFOF#(PacketPayloadBeat) firstPayloadPipeInQ <- mkFIFOF;
    FIFOF#(PacketDescriptor) retryDescriptorPipeInQ <- mkFIFOF;
    FIFOF#(PacketPayloadBeat) retryPayloadPipeInQ <- mkFIFOF;
    FIFOF#(PacketDescriptor) orderedDescriptorPipeInQ <- mkFIFOF;
    FIFOF#(PacketPayloadBeat) orderedPayloadPipeInQ <- mkFIFOF;
    FIFOF#(PacketDescriptor) controlDescriptorPipeInQ <- mkFIFOF;
    FIFOF#(PacketPayloadBeat) controlPayloadPipeInQ <- mkFIFOF;
    FIFOF#(EthPacket) channel0PipeOutQ <- mkFIFOF;
    FIFOF#(EthPacket) channel1PipeOutQ <- mkFIFOF;
    FIFOF#(EthPacket) channel2PipeOutQ <- mkFIFOF;
    FIFOF#(EthPacket) channel3PipeOutQ <- mkFIFOF;
    FIFOF#(TxCommit) txCommitPipeOutQ <- mkFIFOF;
    FIFOF#(TxEgressEvent) txEgressPipeOutQ <- mkFIFOF;
    FIFOF#(MrcSourceProfileConfig) sourceRouteConfigPipeInQ <- mkFIFOF;
    FIFOF#(MrcEvEntryConfig) evEntryConfigPipeInQ <- mkFIFOF;
    FIFOF#(MrcPathTableEntry) pathTableConfigPipeInQ <- mkFIFOF;
    FIFOF#(MrcEvPolicyConfig) evPolicyConfigPipeInQ <- mkFIFOF;
    FIFOF#(MrcPortStatusUpdate) portStatusPipeInQ <- mkFIFOF;
    FIFOF#(MrcPathFeedback) pathFeedbackPipeInQ <- mkFIFOF;
    FIFOF#(MrcProbeRequest) probePipeOutQ <- mkFIFOF;
    FIFOF#(MrcNoPathEvent) noPathPipeOutQ <- mkFIFOF;
    FIFOF#(MrcTxCfgReq) configPipeInQ <- mkFIFOF;
    FIFOF#(CfgResp) configRespPipeOutQ <- mkFIFOF;
    rule transfer_firstDescriptorPipeIn;
        scheduler.firstDescriptorIn.enq(firstDescriptorPipeInQ.first);
        firstDescriptorPipeInQ.deq;
    endrule
    rule transfer_firstPayloadPipeIn;
        scheduler.firstPayloadIn.enq(firstPayloadPipeInQ.first);
        firstPayloadPipeInQ.deq;
    endrule
    rule transfer_retryDescriptorPipeIn;
        scheduler.retryDescriptorIn.enq(retryDescriptorPipeInQ.first);
        retryDescriptorPipeInQ.deq;
    endrule
    rule transfer_retryPayloadPipeIn;
        scheduler.retryPayloadIn.enq(retryPayloadPipeInQ.first);
        retryPayloadPipeInQ.deq;
    endrule
    rule transfer_orderedDescriptorPipeIn;
        scheduler.orderedDescriptorIn.enq(orderedDescriptorPipeInQ.first);
        orderedDescriptorPipeInQ.deq;
    endrule
    rule transfer_orderedPayloadPipeIn;
        scheduler.orderedPayloadIn.enq(orderedPayloadPipeInQ.first);
        orderedPayloadPipeInQ.deq;
    endrule
    rule transfer_controlDescriptorPipeIn;
        scheduler.controlDescriptorIn.enq(controlDescriptorPipeInQ.first);
        controlDescriptorPipeInQ.deq;
    endrule
    rule transfer_controlPayloadPipeIn;
        scheduler.controlPayloadIn.enq(controlPayloadPipeInQ.first);
        controlPayloadPipeInQ.deq;
    endrule
    rule transfer_channel0PipeOut;
        channel0PipeOutQ.enq(scheduler.channel0Out.first);
        scheduler.channel0Out.deq;
    endrule
    rule transfer_channel1PipeOut;
        channel1PipeOutQ.enq(scheduler.channel1Out.first);
        scheduler.channel1Out.deq;
    endrule
    rule transfer_channel2PipeOut;
        channel2PipeOutQ.enq(scheduler.channel2Out.first);
        scheduler.channel2Out.deq;
    endrule
    rule transfer_channel3PipeOut;
        channel3PipeOutQ.enq(scheduler.channel3Out.first);
        scheduler.channel3Out.deq;
    endrule
    rule transfer_txCommitPipeOut;
        txCommitPipeOutQ.enq(scheduler.txCommitOut.first);
        scheduler.txCommitOut.deq;
    endrule
    rule transfer_txEgressPipeOut;
        txEgressPipeOutQ.enq(scheduler.txEgressOut.first);
        scheduler.txEgressOut.deq;
    endrule
    rule transfer_sourceRouteConfigPipeIn;
        scheduler.sourceRouteConfigIn.enq(sourceRouteConfigPipeInQ.first);
        sourceRouteConfigPipeInQ.deq;
    endrule
    rule transfer_evEntryConfigPipeIn;
        scheduler.evEntryConfigIn.enq(evEntryConfigPipeInQ.first);
        evEntryConfigPipeInQ.deq;
    endrule
    rule transfer_pathTableConfigPipeIn;
        scheduler.pathTableConfigIn.enq(pathTableConfigPipeInQ.first);
        pathTableConfigPipeInQ.deq;
    endrule
    rule transfer_evPolicyConfigPipeIn;
        scheduler.evPolicyConfigIn.enq(evPolicyConfigPipeInQ.first);
        evPolicyConfigPipeInQ.deq;
    endrule
    rule transfer_portStatusPipeIn;
        scheduler.portStatusIn.enq(portStatusPipeInQ.first);
        portStatusPipeInQ.deq;
    endrule
    rule transfer_pathFeedbackPipeIn;
        scheduler.pathFeedbackIn.enq(pathFeedbackPipeInQ.first);
        pathFeedbackPipeInQ.deq;
    endrule
    rule transfer_probePipeOut;
        probePipeOutQ.enq(scheduler.probeOut.first);
        scheduler.probeOut.deq;
    endrule
    rule transfer_noPathPipeOut;
        noPathPipeOutQ.enq(scheduler.noPathOut.first);
        scheduler.noPathOut.deq;
    endrule
    rule transfer_configPipeIn;
        scheduler.configServer.request.enq(configPipeInQ.first);
        configPipeInQ.deq;
    endrule
    rule transfer_configRespPipeOut;
        configRespPipeOutQ.enq(scheduler.configServer.response.first);
        scheduler.configServer.response.deq;
    endrule
    interface firstDescriptorPipeIn = toPipeIn(firstDescriptorPipeInQ);
    interface firstPayloadPipeIn = toPipeIn(firstPayloadPipeInQ);
    interface retryDescriptorPipeIn = toPipeIn(retryDescriptorPipeInQ);
    interface retryPayloadPipeIn = toPipeIn(retryPayloadPipeInQ);
    interface orderedDescriptorPipeIn = toPipeIn(orderedDescriptorPipeInQ);
    interface orderedPayloadPipeIn = toPipeIn(orderedPayloadPipeInQ);
    interface controlDescriptorPipeIn = toPipeIn(controlDescriptorPipeInQ);
    interface controlPayloadPipeIn = toPipeIn(controlPayloadPipeInQ);
    interface channel0PipeOut = toPipeOut(channel0PipeOutQ);
    interface channel1PipeOut = toPipeOut(channel1PipeOutQ);
    interface channel2PipeOut = toPipeOut(channel2PipeOutQ);
    interface channel3PipeOut = toPipeOut(channel3PipeOutQ);
    interface txCommitPipeOut = toPipeOut(txCommitPipeOutQ);
    interface txEgressPipeOut = toPipeOut(txEgressPipeOutQ);
    interface sourceRouteConfigPipeIn = toPipeIn(sourceRouteConfigPipeInQ);
    interface evEntryConfigPipeIn = toPipeIn(evEntryConfigPipeInQ);
    interface pathTableConfigPipeIn = toPipeIn(pathTableConfigPipeInQ);
    interface evPolicyConfigPipeIn = toPipeIn(evPolicyConfigPipeInQ);
    interface portStatusPipeIn = toPipeIn(portStatusPipeInQ);
    interface pathFeedbackPipeIn = toPipeIn(pathFeedbackPipeInQ);
    interface probePipeOut = toPipeOut(probePipeOutQ);
    interface noPathPipeOut = toPipeOut(noPathPipeOutQ);
    interface configPipeIn = toPipeIn(configPipeInQ);
    interface configRespPipeOut = toPipeOut(configRespPipeOutQ);
endmodule
endpackage
