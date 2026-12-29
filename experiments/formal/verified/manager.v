// Seeded M9 transition check. One cumulative-ACK row, otherwise idle. The
// retirement sink can stall and return a stale generation before the real one.
module top(input CLK, RST_N, input [28:0] stim, output violation, reach, held);
  localparam [31:0] handle = 32'h40;
  wire [31:0] head, pending_handle, retired_data;
  wire [63:0] live, leases;
  wire valid, ready, issued, pending, consumed, invariant_failed;
  reg first, leased, taken, waiting, matched, stale_seen, freed, failed;
  reg [31:0] returned;
  wire pop = RST_N && stim[0] && valid;
  wire push = RST_N && stim[1] && taken && !freed && !waiting && ready;
  wire [31:0] response = {stim[27:2], 6'd0};
  mkRetxStateManager dut(.CLK(CLK), .RST_N(RST_N), .lease_seed(stim[28]),
    .replayRetireOut_first(head), .RDY_replayRetireOut_deq(valid),
    .EN_replayRetireOut_deq(pop), .replayRetiredIn_enq_value(response),
    .EN_replayRetiredIn_enq(push), .RDY_replayRetiredIn_enq(ready),
    .m_issue(issued), .m_pending(pending), .m_handle(pending_handle),
    .m_live(live), .m_lease(leases), .m_consume(consumed), .m_data(retired_data),
    .m_changed(invariant_failed),
    // IDLE_PORTS
  );
  wire expected_pending = !first && !leased && !freed;
  wire bad = invariant_failed || issued != (first && !leased) || pending != expected_pending ||
             live != (freed ? 64'd0 : 64'd1) || leases != {63'd0,leased} ||
             (pending && pending_handle != handle) || valid != (expected_pending && !taken) ||
             (valid && head != handle) || consumed != waiting || (waiting && retired_data != returned);
  assign violation = RST_N && (failed || bad);
  assign reach = RST_N && stale_seen && freed && !pending && live == 0;
  assign held = RST_N && leased && !first && live == 1 && !valid && !pending;
  always @(posedge CLK) begin
    if (!RST_N) begin
      first <= 1; leased <= stim[28]; taken <= 0; waiting <= 0; returned <= 0;
      matched <= 0; stale_seen <= 0; freed <= 0; failed <= 0;
    end else begin
      first <= 0;
      failed <= failed || bad;
      if (pop) taken <= 1;
      waiting <= push;
      if (push) begin matched <= response == handle; returned <= response; end
      if (waiting && !matched) stale_seen <= 1;
      if (waiting && matched) freed <= 1;
    end
  end
`ifdef E4_TRACE
  always @(posedge CLK) if (RST_N)
    $display("lease=%b issue=%b valid=%b pop=%b pending=%b handle=%h push=%b resp=%h consumed=%b returned=%h live=%h stale=%b freed=%b invariant_failed=%b bad=%b",leased,issued,valid,pop,pending,pending_handle,push,response,consumed,retired_data,live,stale_seen,freed,invariant_failed,bad);
`endif
endmodule
