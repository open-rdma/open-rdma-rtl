module top(input CLK, RST_N, input [33:0] stim, output violation, reach);
  wire [1:0] op = stim[33:32];
  wire [31:0] data = stim[31:0];
  wire [31:0] head;
  wire can_push, can_pop, can_peek, can_clear, space, valid;
  wire [1:0] occupancy;
  // All three actions write count: one BSV grant, never simultaneous ENs.
  wire push = RST_N && op == 1 && can_push;
  wire pop = RST_N && op == 2 && can_pop;
  wire clear = RST_N && op == 3 && can_clear;
  mkE4SmallQueue3 dut(.CLK(CLK), .RST_N(RST_N), .enq_1(data),
    .EN_enq(push), .EN_deq(pop), .EN_clear(clear), .RDY_clear(can_clear),
    .RDY_enq(can_push), .RDY_deq(can_pop), .RDY_first(can_peek),
    .notFull(space), .notEmpty(valid), .first(head), .occupancy(occupancy));

  reg [2:0] n;
  reg [31:0] a, b, c;
  wire bad = n > 3 || occupancy != n || can_push != (n < 3) || space != can_push ||
             can_pop != (n != 0) || valid != can_pop || can_peek != valid ||
             !can_clear || (n != 0 && head != a);
  reg failed, blocked, reused;
  assign violation = RST_N && (failed || bad);
  // Full -> refused enqueue -> space -> new enqueue -> drain (no clear).
  assign reach = RST_N && reused && n == 0;
  always @(posedge CLK) begin
    if (!RST_N) failed <= 0;
    else failed <= failed || bad;
    if (!RST_N || clear) begin
      n <= 0; a <= 0; b <= 0; c <= 0; blocked <= 0; reused <= 0;
    end else begin
      if (op == 1 && !can_push && n == 3 && data != a) blocked <= 1;
      if (push) begin
        if (blocked && n == 2 && data != a && data != b) reused <= 1;
        if (n == 0) a <= data;
        if (n == 1) b <= data;
        if (n == 2) c <= data;
        n <= n + 1;
      end else if (pop) begin
        a <= b; b <= c; n <= n - 1;
      end
    end
  end
`ifdef E4_TRACE
  always @(posedge CLK) if (RST_N)
    $display("op=%d data=%h push=%b pop=%b clear=%b can_push=%b n=%d dut=%d head=%h ref=%h blocked=%b reused=%b bad=%b",op,data,push,pop,clear,can_push,n,occupancy,head,a,blocked,reused,bad);
`endif
endmodule
