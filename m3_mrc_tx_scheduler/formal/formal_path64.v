// Bounded proof over the actual EV/Path Table resolver for every symbolic
// pathId in 0..63. One EV slot is configured at step 2 and one matching Path
// Table entry at step 3; after cache refresh the selected ID/DA must survive
// without truncation. This is not a proof of the full network or liveness.
module formal_path64(
    input wire CLK, input wire RST_N,
    input wire EN_evConfig_enq, input wire [46:0] evConfig_enq_value,
    input wire RDY_evConfig_enq,
    input wire EN_pathConfig_enq, input wire [43:0] pathConfig_enq_value,
    input wire RDY_pathConfig_enq,
    input wire [1:0] profile,
    input wire [3:0] available, input wire [3:0] allowed,
    input wire [5:0] symbolic_path,
    input wire [31:0] symbolic_dst,
    output wire [5:0] selectedPathId,
    output wire [31:0] selectedDst,
    output wire selectedUsable
);
    mkTestEvPathTable dut(
        .CLK(CLK), .RST_N(RST_N),
        .evConfig_enq_value(evConfig_enq_value), .EN_evConfig_enq(EN_evConfig_enq),
        .RDY_evConfig_enq(RDY_evConfig_enq),
        .pathConfig_enq_value(pathConfig_enq_value), .EN_pathConfig_enq(EN_pathConfig_enq),
        .RDY_pathConfig_enq(RDY_pathConfig_enq),
        .selectedPathId_profile(profile), .selectedPathId_available(available),
        .selectedPathId_allowed(allowed), .selectedPathId(selectedPathId),
        .selectedDst_profile(profile), .selectedDst_available(available),
        .selectedDst_allowed(allowed), .selectedDst(selectedDst),
        .selectedUsable_profile(profile), .selectedUsable_available(available),
        .selectedUsable_allowed(allowed), .selectedUsable(selectedUsable)
    );

    reg [4:0] cycle_count = 0;
    always @(posedge CLK) begin
        if (!RST_N) cycle_count <= 0;
        else if (cycle_count < 31) cycle_count <= cycle_count + 1;
    end

    // Fixed legal configuration waveform; pathId and DA remain symbolic for
    // all 64 values. No fairness or arbitrary reconfiguration is assumed.
    always @(posedge CLK) begin
        assume(profile == 0);
        assume(available == 4'hf && allowed == 4'hf);
        if (cycle_count == 0) begin
            assume(!RST_N && !EN_evConfig_enq && !EN_pathConfig_enq);
        end else if (cycle_count == 1) begin
            assume(RST_N && EN_pathConfig_enq && !EN_evConfig_enq);
            assume(pathConfig_enq_value[43:38] == symbolic_path);
            assume(pathConfig_enq_value[37:6] == symbolic_dst);
            assume(pathConfig_enq_value[5:4] == 2'b11);
            assume(pathConfig_enq_value[3:0] == 0);
        end else if (cycle_count == 2) begin
            assume(RST_N && EN_evConfig_enq && !EN_pathConfig_enq);
            assume(evConfig_enq_value[46:42] == 0);
            assume(evConfig_enq_value[41:40] == 2'b11);
            assume(evConfig_enq_value[5:0] == symbolic_path);
            assume(evConfig_enq_value[7:6] == 0);
        end else begin
            assume(RST_N && !EN_evConfig_enq && !EN_pathConfig_enq);
        end
    end

    // The resolver cache has refreshed by step 6. Check every later step in
    // the bounded run; IDs 32..63 exercise the newly added table address bit.
    always @(posedge CLK) begin
        if (cycle_count >= 6) begin
            assert(selectedPathId == symbolic_path);
            assert(selectedDst == symbolic_dst);
            assert(selectedUsable == 1'b1);
        end
    end
endmodule
