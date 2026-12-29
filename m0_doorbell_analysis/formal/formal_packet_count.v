// Bounded MRC packet-count RTL proof. Scope is deliberately one outstanding
// request at a time (no back-to-back enqueue while a prior request is pending),
// nonzero legal TxLength, PMTU0..4, MRC profile=1. Proves exact count, QPN/PMTU
// conservation, no unsolicited response, and stalled response-head stability.
// Output order is enforced by matching the independently tracked request when
// a response is visible or dequeued; stalled output data must also stay stable.
// Does not cover legacy, invalid PMTU, multi-request ordering, fairness, or M0.
module formal_packet_count(
    input wire CLK, input wire RST_N,
    input wire [52:0] request_enq_value,
    input wire EN_request_enq, input wire EN_response_deq,
    input wire [1:0] stimulus_qpn, input wire [2:0] stimulus_pmtu,
    input wire [24:0] stimulus_len,
    output wire RDY_request_enq, output wire request_notFull,
    output wire [44:0] response_first,
    output wire RDY_response_deq, output wire response_notEmpty
);
    mkTestQpPacketCount dut(
        .CLK(CLK), .RST_N(RST_N), .request_enq_value(request_enq_value),
        .EN_request_enq(EN_request_enq), .RDY_request_enq(RDY_request_enq),
        .request_notFull(request_notFull), .response_first(response_first),
        .EN_response_deq(EN_response_deq), .RDY_response_deq(RDY_response_deq),
        .response_notEmpty(response_notEmpty));

    reg sampled=0, prev_rst=0, prev_valid=0, prev_fire=0;
    reg [44:0] prev_first=0;
    always @(posedge CLK) begin
        sampled<=1; prev_rst<=RST_N; prev_valid<=response_notEmpty;
        prev_fire<=EN_response_deq && RDY_response_deq;
        prev_first<=response_first;
    end

    wire [2:0] in_pmtu=stimulus_pmtu;
    wire [24:0] in_len=stimulus_len;
    wire [23:0] in_qpn={22'd0,stimulus_qpn};
    wire [17:0] in_count=18'd1 + ((in_len-18'd1) >> (8+in_pmtu));
    always @(posedge CLK) begin
        assume(request_enq_value[0]==1'b1); // MRC profile
        assume(request_enq_value[28:26]==in_pmtu);
        assume(request_enq_value[25:1]==in_len);
        assume(request_enq_value[52:29]==in_qpn[3:0]);
        assume(in_len!=0);
        assume(in_pmtu<=4);
        assume(!EN_request_enq || RDY_request_enq);
        assume(!EN_response_deq || RDY_response_deq);
    end

    reg pending=0;
    reg [23:0] qpn_q=0;
    reg [2:0] pmtu_q=0;
    reg [17:0] count_q=0;
    wire in_fire=EN_request_enq && RDY_request_enq;
    wire out_fire=EN_response_deq && RDY_response_deq;
    always @(posedge CLK) begin
        if (!RST_N) begin pending<=0;qpn_q<=0;pmtu_q<=0;count_q<=0;end
        else begin
            // Scope assumption: only one source item is outstanding.
            if (sampled && prev_rst) assume(!in_fire || !pending);
            if (in_fire) begin qpn_q<=in_qpn;pmtu_q<=in_pmtu;count_q<=in_count;pending<=1;end
            if (out_fire) pending<=0;
        end
    end

    always @(posedge CLK) if (sampled && prev_rst) begin
        assert(request_notFull==RDY_request_enq);
        assert(!out_fire || pending);
        assert(!response_notEmpty || pending);
        if (response_notEmpty) begin
            assert(response_first[44:21]==qpn_q);
            assert(response_first[20:18]==pmtu_q);
            assert(response_first[17:0]==count_q);
        end
        if (prev_valid && !prev_fire) begin
            assert(response_notEmpty);
            assert(response_first==prev_first);
        end
    end
    initial begin assume(!RST_N);assume(!EN_request_enq);assume(!EN_response_deq);end
endmodule
