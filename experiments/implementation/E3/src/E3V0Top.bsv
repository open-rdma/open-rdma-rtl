// E3 V0 downstream integration experiment.
// The validated full-WQE frontend feeds unchanged production M0MessageAdapter,
// DmaPhaseAIntegration (M1/M2/M3). Compact doorbell decode and QP reservation are
// absent: request ID, start PSN, PMTU and addresses belong to the experiment-local
// WQE. No production/shared RTL is modified. SHA fingerprint checks are excluded.
import FIFOF :: *;
import CommonTypes :: *;
import Connectable :: *;
import DmaPhaseAIntegration :: *;
import DmaTypes :: *;
import E3V0 :: *;
import M0MessageAdapter :: *;
import MrcTxTypes :: *;
import TxTypes :: *;
import TxMvpTypes :: *;

interface E3V0Top;
    interface PipeIn#(Bit#(64)) wqeAddressIn;
    interface PipeOut#(Bit#(64)) wqeReadReqOut;
    interface PipeIn#(E3V0ReadResp) wqeReadRespIn;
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
endinterface

(* synthesize *)
module mkE3V0Top(E3V0Top);
    E3V0Ifc v0 <- mkE3V0;
    let glue <- mkM0MessageAdapter;
    let chain <- mkDmaPhaseAIntegration;
    FIFOF#(Bit#(64)) boundary_address <- mkSizedFIFOF(2);
    FIFOF#(Bit#(64)) boundary_readReq <- mkSizedFIFOF(2);
    FIFOF#(E3V0ReadResp) boundary_readResp <- mkSizedFIFOF(2);
    FIFOF#(DmaReadRequest) boundary_dmaReadReq <- mkSizedFIFOF(2);
    FIFOF#(DmaCompletionBeat) boundary_completion <- mkSizedFIFOF(2);
    FIFOF#(EthPacket) boundary_channel0 <- mkSizedFIFOF(2);
    FIFOF#(EthPacket) boundary_channel1 <- mkSizedFIFOF(2);
    FIFOF#(EthPacket) boundary_channel2 <- mkSizedFIFOF(2);
    FIFOF#(EthPacket) boundary_channel3 <- mkSizedFIFOF(2);
    FIFOF#(TxCommit) boundary_commit <- mkSizedFIFOF(2);
    FIFOF#(TxEgressEvent) boundary_egress <- mkSizedFIFOF(2);
    FIFOF#(DmaMessageDone) boundary_done <- mkSizedFIFOF(2);
    FIFOF#(MrcSourceProfileConfig) boundary_source <- mkSizedFIFOF(2);
    FIFOF#(MrcEvEntryConfig) boundary_evEntry <- mkSizedFIFOF(2);
    FIFOF#(MrcPathTableEntry) boundary_path <- mkSizedFIFOF(2);
    FIFOF#(MrcEvPolicyConfig) boundary_policy <- mkSizedFIFOF(2);
    FIFOF#(MrcPortStatusUpdate) boundary_port <- mkSizedFIFOF(2);
    FIFOF#(MrcPathFeedback) boundary_feedback <- mkSizedFIFOF(2);
    FIFOF#(MrcProbeRequest) boundary_probe <- mkSizedFIFOF(2);
    FIFOF#(MrcNoPathEvent) boundary_noPath <- mkSizedFIFOF(2);
    FIFOF#(MrcTxCfgReq) boundary_config <- mkSizedFIFOF(2);
    FIFOF#(CfgResp) boundary_configResp <- mkSizedFIFOF(2);

    mkConnection(toPipeOut(boundary_address), v0.wqeAddressIn);
    mkConnection(v0.wqeReadReqOut, toPipeIn(boundary_readReq));
    mkConnection(toPipeOut(boundary_readResp), v0.wqeReadRespIn);
    mkConnection(v0.requestOut, glue.requestIn);
    mkConnection(glue.chunkOut, chain.chunkIn);
    mkConnection(glue.contextOut, chain.contextIn);
    mkConnection(chain.dmaReadReqOut, toPipeIn(boundary_dmaReadReq));
    mkConnection(toPipeOut(boundary_completion), chain.dmaCompletionIn);
    mkConnection(chain.channel0Out, toPipeIn(boundary_channel0));
    mkConnection(chain.channel1Out, toPipeIn(boundary_channel1));
    mkConnection(chain.channel2Out, toPipeIn(boundary_channel2));
    mkConnection(chain.channel3Out, toPipeIn(boundary_channel3));
    mkConnection(chain.txCommitOut, toPipeIn(boundary_commit));
    mkConnection(chain.txEgressOut, toPipeIn(boundary_egress));
    mkConnection(chain.dmaMessageDoneOut, toPipeIn(boundary_done));
    mkConnection(toPipeOut(boundary_source), chain.sourceRouteConfigIn);
    mkConnection(toPipeOut(boundary_evEntry), chain.evEntryConfigIn);
    mkConnection(toPipeOut(boundary_path), chain.pathTableConfigIn);
    mkConnection(toPipeOut(boundary_policy), chain.evPolicyConfigIn);
    mkConnection(toPipeOut(boundary_port), chain.portStatusIn);
    mkConnection(toPipeOut(boundary_feedback), chain.pathFeedbackIn);
    mkConnection(chain.probeOut, toPipeIn(boundary_probe));
    mkConnection(chain.noPathOut, toPipeIn(boundary_noPath));
    mkConnection(toPipeOut(boundary_config), chain.configServer.request);
    mkConnection(chain.configServer.response, toPipeIn(boundary_configResp));

    interface wqeAddressIn = toPipeIn(boundary_address);
    interface wqeReadReqOut = toPipeOut(boundary_readReq);
    interface wqeReadRespIn = toPipeIn(boundary_readResp);
    interface dmaReadReqPipeOut = toPipeOut(boundary_dmaReadReq);
    interface dmaCompletionPipeIn = toPipeIn(boundary_completion);
    interface channel0PipeOut = toPipeOut(boundary_channel0);
    interface channel1PipeOut = toPipeOut(boundary_channel1);
    interface channel2PipeOut = toPipeOut(boundary_channel2);
    interface channel3PipeOut = toPipeOut(boundary_channel3);
    interface txCommitPipeOut = toPipeOut(boundary_commit);
    interface txEgressPipeOut = toPipeOut(boundary_egress);
    interface dmaMessageDonePipeOut = toPipeOut(boundary_done);
    interface sourceRouteConfigPipeIn = toPipeIn(boundary_source);
    interface evEntryConfigPipeIn = toPipeIn(boundary_evEntry);
    interface pathTableConfigPipeIn = toPipeIn(boundary_path);
    interface evPolicyConfigPipeIn = toPipeIn(boundary_policy);
    interface portStatusPipeIn = toPipeIn(boundary_port);
    interface pathFeedbackPipeIn = toPipeIn(boundary_feedback);
    interface probePipeOut = toPipeOut(boundary_probe);
    interface noPathPipeOut = toPipeOut(boundary_noPath);
    interface configPipeIn = toPipeIn(boundary_config);
    interface configRespPipeOut = toPipeOut(boundary_configResp);
endmodule
