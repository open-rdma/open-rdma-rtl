module top(input CLK, RST_N, input [11:0] stim, output violation, reach);
  wire cfg_ready, cfg_valid, cfg_ok, req_ready, valid, take, peek;
  wire [68:0] head;
  reg [1:0] configured, confirmed, issued, delivered;
  reg [23:0] next0, next1;
  reg [68:0] a, b, c;
  reg failed, wrapped, overlap;
  reg [1:0] qps;
  wire cfg_push = RST_N && configured < 2 && cfg_ready;
  wire cfg_pop = RST_N && cfg_valid;
  wire qp = stim[10];
  wire [24:0] len = {15'd0, stim[9:0]} + 25'd1;
  wire [17:0] count = {16'd0, stim[9:8]} + 18'd1;
  wire [23:0] start = qp ? next1 : next0;
  wire [24:0] finish = {1'b0, start} + count;
  wire [68:0] expected = {23'd0, qp, 3'd0, start, count};
  wire push = RST_N && confirmed == 2 && issued != 3 && req_ready;
  wire pop = RST_N && stim[11] && take;
  mkE4QpState dut(.CLK(CLK), .RST_N(RST_N),
    .cfg_request_enq_value({configured,1'b1,3'd0,configured[0] ? 24'd17 : 24'hfffffe}),
    .EN_cfg_request_enq(cfg_push), .RDY_cfg_request_enq(cfg_ready),
    .EN_cfg_response_deq(cfg_pop), .RDY_cfg_response_deq(cfg_valid), .cfg_response_first(cfg_ok),
    .reserve_request_enq_value({23'd0, qp, len, 1'b1}),
    .EN_reserve_request_enq(push), .RDY_reserve_request_enq(req_ready),
    .reserve_response_first(head), .RDY_reserve_response_first(peek),
    .reserve_response_notEmpty(valid), .EN_reserve_response_deq(pop), .RDY_reserve_response_deq(take));
  wire [68:0] ref_head = delivered == 0 ? a : delivered == 1 ? b : c;
  wire bad = (cfg_valid && (!cfg_ok || confirmed >= configured)) || valid != take || valid != peek ||
             (valid && (delivered >= issued || head != ref_head));
  assign violation = RST_N && (failed || bad);
  assign reach = RST_N && overlap && wrapped && &qps && delivered == 3 && c[45] == 0 && c[41:18] < 8;
  always @(posedge CLK) begin
    if (!RST_N) begin
      configured <= 0; confirmed <= 0; issued <= 0; delivered <= 0;
      next0 <= 24'hfffffe; next1 <= 17; a <= 0; b <= 0; c <= 0;
      failed <= 0; overlap <= 0; wrapped <= 0; qps <= 0;
    end else begin
      failed <= failed || bad;
      if (cfg_push) configured <= configured + 1;
      if (cfg_pop) confirmed <= confirmed + 1;
      if (pop) delivered <= delivered + 1;
      if (push) begin
        issued <= issued + 1;
        if (issued == 2 && delivered == 0) overlap <= 1;
        if (finish[24]) wrapped <= 1;
        if (qp) next1 <= finish[23:0]; else next0 <= finish[23:0];
        qps <= qps | (2'b1 << qp);
        case (issued)
          0: a <= expected;
          1: b <= expected;
          2: c <= expected;
        endcase
      end
    end
  end
`ifdef E4_TRACE
  always @(posedge CLK) if (RST_N)
    $display("configured=%d confirmed=%d push=%b qp=%d len=%d issued=%d valid=%b pop=%b delivered=%d head=%h ref=%h wrapped=%b bad=%b",configured,confirmed,push,qp,len,issued,valid,pop,delivered,head,ref_head,wrapped,bad);
`endif
endmodule
