// Bounded feedback-safety proof over the actual EV/Path Table manager.
// One current EV entry is configured on path 63. Current-generation ECN must
// suppress it, stale-generation ECN must not, and cooldown must restore it.
module formal_ev_feedback(
    input wire CLK, input wire RST_N,
    input wire EN_evConfig_enq, input wire [46:0] evConfig_enq_value,
    input wire RDY_evConfig_enq,
    input wire EN_pathConfig_enq, input wire [43:0] pathConfig_enq_value,
    input wire RDY_pathConfig_enq,
    input wire EN_policyConfig_enq, input wire [31:0] policyConfig_enq_value,
    input wire RDY_policyConfig_enq,
    input wire EN_feedback_enq, input wire [31:0] feedback_enq_value,
    input wire RDY_feedback_enq,
    input wire [1:0] profile,
    input wire [3:0] available, input wire [3:0] allowed,
    output wire [5:0] selectedPathId,
    output wire selectedUsable
);
    mkTestEvPathTable dut(
        .CLK(CLK), .RST_N(RST_N),
        .evConfig_enq_value(evConfig_enq_value), .EN_evConfig_enq(EN_evConfig_enq),
        .RDY_evConfig_enq(RDY_evConfig_enq),
        .pathConfig_enq_value(pathConfig_enq_value), .EN_pathConfig_enq(EN_pathConfig_enq),
        .RDY_pathConfig_enq(RDY_pathConfig_enq),
        .policyConfig_enq_value(policyConfig_enq_value),
        .EN_policyConfig_enq(EN_policyConfig_enq), .RDY_policyConfig_enq(RDY_policyConfig_enq),
        .feedback_enq_value(feedback_enq_value), .EN_feedback_enq(EN_feedback_enq),
        .RDY_feedback_enq(RDY_feedback_enq),
        .selectedPathId_profile(profile), .selectedPathId_available(available),
        .selectedPathId_allowed(allowed), .selectedPathId(selectedPathId),
        .selectedUsable_profile(profile), .selectedUsable_available(available),
        .selectedUsable_allowed(allowed), .selectedUsable(selectedUsable)
    );

    reg [5:0] cycle_count = 0;
    always @(posedge CLK) begin
        if (!RST_N) cycle_count <= 0;
        else if (cycle_count < 63) cycle_count <= cycle_count + 1;
    end

    // Legal configuration: path 63, current generation 1 after one config,
    // skip hold = 8 cycles, probe interval = 8. Feedback value layout is
    // {kind[2:0], probeId[15:0], generation[7:0], entryIndex[2:0], profile[1:0]}.
    always @(posedge CLK) begin
        assume(profile == 0 && available == 4'hf && allowed == 4'hf);
        if (cycle_count == 0) begin
            assume(!RST_N && !EN_evConfig_enq && !EN_pathConfig_enq &&
                   !EN_policyConfig_enq && !EN_feedback_enq);
        end else if (cycle_count == 1) begin
            assume(RST_N && !EN_evConfig_enq && EN_pathConfig_enq &&
                   !EN_policyConfig_enq && !EN_feedback_enq);
            assume(pathConfig_enq_value == {6'd63, 32'h0A80003F, 2'b11, 2'b11});
        end else if (cycle_count == 2) begin
            assume(RST_N && EN_evConfig_enq && !EN_pathConfig_enq &&
                   !EN_policyConfig_enq && !EN_feedback_enq);
            assume(evConfig_enq_value == {2'd0, 3'd0, 2'b11, 32'h6400 + 63, 2'd3, 6'd63});
        end else if (cycle_count == 3) begin
            assume(RST_N && !EN_evConfig_enq && !EN_pathConfig_enq &&
                   EN_policyConfig_enq && !EN_feedback_enq);
            assume(policyConfig_enq_value == {16'd8, 16'd8});
        end else if (cycle_count == 8) begin
            assume(RST_N && !EN_evConfig_enq && !EN_pathConfig_enq &&
                   !EN_policyConfig_enq && EN_feedback_enq);
            assume(feedback_enq_value == {3'd0, 16'd0, 8'd0, 3'd0, 2'd0});
        end else if (cycle_count == 12) begin
            assume(RST_N && !EN_evConfig_enq && !EN_pathConfig_enq &&
                   !EN_policyConfig_enq && EN_feedback_enq);
            assume(feedback_enq_value == {3'd0, 16'd0, 8'd1, 3'd0, 2'd0});
        end else begin
            assume(RST_N && !EN_evConfig_enq && !EN_pathConfig_enq &&
                   !EN_policyConfig_enq && !EN_feedback_enq);
        end
    end

    // Before ECN, the high-ID path is usable. Once feedback has been accepted,
    // the entry enters SKIP and no longer participates in selection. After the
    // 8-cycle hold it must become usable again.
    always @(posedge CLK) begin
        if (cycle_count >= 5 && cycle_count < 13)
            assert(selectedUsable == 1'b1);
        if (cycle_count >= 15 && cycle_count < 26)
            assert(selectedUsable == 1'b0);
        if (cycle_count >= 28)
            assert(selectedUsable == 1'b1 && selectedPathId == 6'd63);
    end
endmodule
