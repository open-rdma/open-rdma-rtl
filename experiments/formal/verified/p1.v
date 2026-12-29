module top(input CLK, RST_N, input [67:0] stim, output violation, reach);
  wire [1:0] qp = stim[65:64];
  wire [87:0] item = {22'd0, qp, stim[63:0]};
  wire [87:0] head;
  wire [143:0] doorbell = {59'h800000, qp, 3'd0, stim[63:0], 8'd8, 8'hff};
  wire ready, valid, peek, take;
  wire push = RST_N && stim[66] && ready;
  wire pop = RST_N && stim[67] && take;
  mkE4Decoder dut(.CLK(CLK), .RST_N(RST_N), .doorbellIn_enq_value(doorbell),
    .RDY_doorbellIn_enq(ready), .EN_doorbellIn_enq(push), .decodedOut_first(head),
    .RDY_decodedOut_first(peek), .decodedOut_notEmpty(valid),
    .RDY_decodedOut_deq(take), .EN_decodedOut_deq(pop));

  // Contract: two registered stages (capacity two each), no bypass. Payload
  // expectation instead uses a single end-to-end queue in acceptance order.
  reg [2:0] pending, visible;
  wire move = pending != 0 && visible < 2;
  wire [3:0] total = pending + visible;
  reg [87:0] a, b, c, d;
  reg [3:0] delivered;
  reg failed, stalled;
  wire bad = pending > 2 || visible > 2 || ready != (pending < 2) ||
             valid != (visible != 0) || peek != valid || take != valid ||
             (valid && head != a);
  assign violation = RST_N && (failed || bad);
  assign reach = RST_N && stalled && &delivered && total == 0;
  always @(posedge CLK) begin
    if (!RST_N) begin
      pending <= 0; visible <= 0; failed <= 0; delivered <= 0; stalled <= 0;
      a <= 0; b <= 0; c <= 0; d <= 0;
    end else begin
      failed <= failed || bad;
      pending <= pending + push - move;
      visible <= visible + move - pop;
      if (valid && !pop) stalled <= 1;
      if (pop) begin
        delivered <= delivered | (4'b1 << head[65:64]);
        a <= b; b <= c; c <= d;
      end
      if (push) case (total - pop)
        0: a <= item;
        1: b <= item;
        2: c <= item;
        3: d <= item;
      endcase
    end
  end
`ifdef E4_TRACE
  always @(posedge CLK) if (RST_N)
    $display("push=%b db=%h valid=%b pop=%b head=%h ref=%h pending=%d visible=%d delivered=%b bad=%b",push,doorbell,valid,pop,head,a,pending,visible,delivered,bad);
`endif
endmodule
