// Formal/simulation seam for the actual EV Path Table resolver. This wrapper
// adds no routing policy; it only exposes configuration and resolution.
import EvPathManager :: *;
import CommonTypes :: *;
import MrcTxTypes :: *;
import TxTypes :: *;

interface TestEvPathTable;
    interface PipeIn#(MrcEvEntryConfig) evConfig;
    interface PipeIn#(MrcPathTableEntry) pathConfig;
    interface PipeIn#(MrcEvPolicyConfig) policyConfig;
    interface PipeIn#(MrcPathFeedback) feedback;
    method MrcPathResolution resolve(TxEvProfileId profile, Bit#(4) available, Bit#(4) allowed);
    method MrcPathId selectedPathId(TxEvProfileId profile, Bit#(4) available, Bit#(4) allowed);
    method Bit#(32) selectedDst(TxEvProfileId profile, Bit#(4) available, Bit#(4) allowed);
    method Bit#(1) selectedUsable(TxEvProfileId profile, Bit#(4) available, Bit#(4) allowed);
    method Action commit(MrcResolvedPath path);
endinterface

module mkTestEvPathTable(TestEvPathTable);
    EvPathManagerIfc dut <- mkEvPathManager;
    interface evConfig = dut.entryConfigIn;
    interface pathConfig = dut.pathConfigIn;
    interface policyConfig = dut.policyConfigIn;
    interface feedback = dut.feedbackIn;
    method resolve = dut.resolve;
    method selectedPathId(profile, available, allowed);
        let resolution = dut.resolve(profile, available, allowed);
        return resolution.selected.Valid.pathId;
    endmethod
    method selectedDst(profile, available, allowed);
        let resolution = dut.resolve(profile, available, allowed);
        return resolution.selected.Valid.outerDstIp;
    endmethod
    method selectedUsable(profile, available, allowed) =
        dut.resolve(profile, available, allowed).usable;
    method commit = dut.commitSelection;
endmodule
