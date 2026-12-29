// E3 V2: production TxTop with only M0 source-tree substitution.
// Full M0-M3 TX with backpressure-preserving registered OOC boundaries.

import FIFOF :: *;
import CommonTypes :: *;
import Connectable :: *;
import DmaPhaseAIntegration :: *;
import DmaTypes :: *;
import DoorbellIngress :: *;
import M0MessageAdapter :: *;
import MrcTxTypes :: *;
import TxTypes :: *;
import TxMvpTypes :: *;

interface TxTop;
    interface PipeIn#(GdrpDoorbellWrite) submissionPipeIn;

    interface PipeIn#(SlotCfgReq) slotCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) slotCfgRespPipeOut;
    interface PipeIn#(QpCfgReq) qpCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) qpCfgRespPipeOut;
    interface PipeIn#(MrCfgReq) mrCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) mrCfgRespPipeOut;
    interface PipeIn#(PgtCfgReq) pgtCfgReqPipeIn;
    interface PipeOut#(TxCfgResp) pgtCfgRespPipeOut;

    interface PipeOut#(DmaReadRequest) dmaReadReqPipeOut;
    interface PipeIn#(DmaCompletionBeat) dmaCompletionPipeIn;

    interface PipeOut#(EthPacket) channel0PipeOut;
    interface PipeOut#(EthPacket) channel1PipeOut;
    interface PipeOut#(EthPacket) channel2PipeOut;
    interface PipeOut#(EthPacket) channel3PipeOut;
    interface PipeOut#(TxCommit) txCommitPipeOut;
    interface PipeOut#(TxEgressEvent) txEgressPipeOut;
    interface PipeOut#(DmaMessageDone) dmaMessageDonePipeOut;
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
    method Action configureProfile(Bool value);
    method Action configureMrMetadata(TxEvProfileId evProfile,
                                     Bit#(16) msnBase, Bit#(16) step);
endinterface

(* synthesize *)
module mkE3V2Top(TxTop);
    DoorbellTxMvpIfc m0 <- mkDoorbellTxMvp(64'h0000_0000_0000_1000);
    let glue <- mkM0MessageAdapter;
    let chain <- mkDmaPhaseAIntegration;

    FIFOF#(GdrpDoorbellWrite) boundary_submissionPipeIn <- mkSizedFIFOF(2);
    FIFOF#(SlotCfgReq) boundary_slotCfgReqPipeIn <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) boundary_slotCfgRespPipeOut <- mkSizedFIFOF(2);
    FIFOF#(QpCfgReq) boundary_qpCfgReqPipeIn <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) boundary_qpCfgRespPipeOut <- mkSizedFIFOF(2);
    FIFOF#(MrCfgReq) boundary_mrCfgReqPipeIn <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) boundary_mrCfgRespPipeOut <- mkSizedFIFOF(2);
    FIFOF#(PgtCfgReq) boundary_pgtCfgReqPipeIn <- mkSizedFIFOF(2);
    FIFOF#(TxCfgResp) boundary_pgtCfgRespPipeOut <- mkSizedFIFOF(2);
    FIFOF#(DmaReadRequest) boundary_dmaReadReqPipeOut <- mkSizedFIFOF(2);
    FIFOF#(DmaCompletionBeat) boundary_dmaCompletionPipeIn <- mkSizedFIFOF(2);
    FIFOF#(EthPacket) boundary_channel0PipeOut <- mkSizedFIFOF(2);
    FIFOF#(EthPacket) boundary_channel1PipeOut <- mkSizedFIFOF(2);
    FIFOF#(EthPacket) boundary_channel2PipeOut <- mkSizedFIFOF(2);
    FIFOF#(EthPacket) boundary_channel3PipeOut <- mkSizedFIFOF(2);
    FIFOF#(TxCommit) boundary_txCommitPipeOut <- mkSizedFIFOF(2);
    FIFOF#(TxEgressEvent) boundary_txEgressPipeOut <- mkSizedFIFOF(2);
    FIFOF#(DmaMessageDone) boundary_dmaMessageDonePipeOut <- mkSizedFIFOF(2);
    FIFOF#(MrcSourceProfileConfig) boundary_sourceRouteConfigPipeIn <- mkSizedFIFOF(2);
    FIFOF#(MrcEvEntryConfig) boundary_evEntryConfigPipeIn <- mkSizedFIFOF(2);
    FIFOF#(MrcPathTableEntry) boundary_pathTableConfigPipeIn <- mkSizedFIFOF(2);
    FIFOF#(MrcEvPolicyConfig) boundary_evPolicyConfigPipeIn <- mkSizedFIFOF(2);
    FIFOF#(MrcPortStatusUpdate) boundary_portStatusPipeIn <- mkSizedFIFOF(2);
    FIFOF#(MrcPathFeedback) boundary_pathFeedbackPipeIn <- mkSizedFIFOF(2);
    FIFOF#(MrcProbeRequest) boundary_probePipeOut <- mkSizedFIFOF(2);
    FIFOF#(MrcNoPathEvent) boundary_noPathPipeOut <- mkSizedFIFOF(2);
    FIFOF#(MrcTxCfgReq) boundary_configPipeIn <- mkSizedFIFOF(2);
    FIFOF#(CfgResp) boundary_configRespPipeOut <- mkSizedFIFOF(2);
    mkConnection(toPipeOut(boundary_submissionPipeIn), m0.doorbellIn);
    mkConnection(toPipeOut(boundary_slotCfgReqPipeIn), m0.slotConfig.request);
    mkConnection(m0.slotConfig.response, toPipeIn(boundary_slotCfgRespPipeOut));
    mkConnection(toPipeOut(boundary_qpCfgReqPipeIn), m0.qpConfig.request);
    mkConnection(m0.qpConfig.response, toPipeIn(boundary_qpCfgRespPipeOut));
    mkConnection(toPipeOut(boundary_mrCfgReqPipeIn), m0.mrConfig.request);
    mkConnection(m0.mrConfig.response, toPipeIn(boundary_mrCfgRespPipeOut));
    mkConnection(toPipeOut(boundary_pgtCfgReqPipeIn), m0.pgtConfig.request);
    mkConnection(m0.pgtConfig.response, toPipeIn(boundary_pgtCfgRespPipeOut));
    mkConnection(chain.dmaReadReqOut, toPipeIn(boundary_dmaReadReqPipeOut));
    mkConnection(toPipeOut(boundary_dmaCompletionPipeIn), chain.dmaCompletionIn);
    mkConnection(chain.channel0Out, toPipeIn(boundary_channel0PipeOut));
    mkConnection(chain.channel1Out, toPipeIn(boundary_channel1PipeOut));
    mkConnection(chain.channel2Out, toPipeIn(boundary_channel2PipeOut));
    mkConnection(chain.channel3Out, toPipeIn(boundary_channel3PipeOut));
    mkConnection(chain.txCommitOut, toPipeIn(boundary_txCommitPipeOut));
    mkConnection(chain.txEgressOut, toPipeIn(boundary_txEgressPipeOut));
    mkConnection(chain.dmaMessageDoneOut, toPipeIn(boundary_dmaMessageDonePipeOut));
    mkConnection(toPipeOut(boundary_sourceRouteConfigPipeIn), chain.sourceRouteConfigIn);
    mkConnection(toPipeOut(boundary_evEntryConfigPipeIn), chain.evEntryConfigIn);
    mkConnection(toPipeOut(boundary_pathTableConfigPipeIn), chain.pathTableConfigIn);
    mkConnection(toPipeOut(boundary_evPolicyConfigPipeIn), chain.evPolicyConfigIn);
    mkConnection(toPipeOut(boundary_portStatusPipeIn), chain.portStatusIn);
    mkConnection(toPipeOut(boundary_pathFeedbackPipeIn), chain.pathFeedbackIn);
    mkConnection(chain.probeOut, toPipeIn(boundary_probePipeOut));
    mkConnection(chain.noPathOut, toPipeIn(boundary_noPathPipeOut));
    mkConnection(toPipeOut(boundary_configPipeIn), chain.configServer.request);
    mkConnection(chain.configServer.response, toPipeIn(boundary_configRespPipeOut));

    mkConnection(m0.dmaReadReqOut, glue.requestIn);
    mkConnection(glue.chunkOut, chain.chunkIn);
    mkConnection(glue.contextOut, chain.contextIn);

    method Action configureProfile(Bool value);
        m0.configureProfile(value);
    endmethod

    method Action configureMrMetadata(TxEvProfileId evProfile,
                                     Bit#(16) msnBase, Bit#(16) step);
        glue.configureMrMetadata(evProfile, msnBase, step);
    endmethod

    interface submissionPipeIn = toPipeIn(boundary_submissionPipeIn);

    interface slotCfgReqPipeIn = toPipeIn(boundary_slotCfgReqPipeIn);
    interface slotCfgRespPipeOut = toPipeOut(boundary_slotCfgRespPipeOut);
    interface qpCfgReqPipeIn = toPipeIn(boundary_qpCfgReqPipeIn);
    interface qpCfgRespPipeOut = toPipeOut(boundary_qpCfgRespPipeOut);
    interface mrCfgReqPipeIn = toPipeIn(boundary_mrCfgReqPipeIn);
    interface mrCfgRespPipeOut = toPipeOut(boundary_mrCfgRespPipeOut);
    interface pgtCfgReqPipeIn = toPipeIn(boundary_pgtCfgReqPipeIn);
    interface pgtCfgRespPipeOut = toPipeOut(boundary_pgtCfgRespPipeOut);

    interface dmaReadReqPipeOut = toPipeOut(boundary_dmaReadReqPipeOut);
    interface dmaCompletionPipeIn = toPipeIn(boundary_dmaCompletionPipeIn);

    interface channel0PipeOut = toPipeOut(boundary_channel0PipeOut);
    interface channel1PipeOut = toPipeOut(boundary_channel1PipeOut);
    interface channel2PipeOut = toPipeOut(boundary_channel2PipeOut);
    interface channel3PipeOut = toPipeOut(boundary_channel3PipeOut);
    interface txCommitPipeOut = toPipeOut(boundary_txCommitPipeOut);
    interface txEgressPipeOut = toPipeOut(boundary_txEgressPipeOut);
    interface dmaMessageDonePipeOut = toPipeOut(boundary_dmaMessageDonePipeOut);
    interface sourceRouteConfigPipeIn = toPipeIn(boundary_sourceRouteConfigPipeIn);
    interface evEntryConfigPipeIn = toPipeIn(boundary_evEntryConfigPipeIn);
    interface pathTableConfigPipeIn = toPipeIn(boundary_pathTableConfigPipeIn);
    interface evPolicyConfigPipeIn = toPipeIn(boundary_evPolicyConfigPipeIn);
    interface portStatusPipeIn = toPipeIn(boundary_portStatusPipeIn);
    interface pathFeedbackPipeIn = toPipeIn(boundary_pathFeedbackPipeIn);
    interface probePipeOut = toPipeOut(boundary_probePipeOut);
    interface noPathPipeOut = toPipeOut(boundary_noPathPipeOut);

    interface configPipeIn = toPipeIn(boundary_configPipeIn);
    interface configRespPipeOut = toPipeOut(boundary_configRespPipeOut);
endmodule
