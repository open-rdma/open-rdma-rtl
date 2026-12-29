module top(input CLK, RST_N, input [2143:0] stim, output violation, reach);
  wire [31:0] probe = stim[31:0];
  wire [63:0] valid = stim[95:32];
  wire [26815:0] rows;
  wire [63:0] hits, expected;
  genvar i;
  generate for (i = 0; i < 64; i = i + 1) begin: row
    wire [31:0] handle = stim[96 + i*32 +: 32];
    assign rows[i*419 +: 419] = {valid[i],141'd0,handle,245'd0};
    assign expected[i] = valid[i] && handle[5:0] == probe[5:0] && handle[31:6] == probe[31:6];
  end endgenerate
  mkE4ReplayLookup dut(.CLK(CLK), .RST_N(RST_N), .probe_rows(rows), .probe_handle(probe), .probe(hits));
  assign violation = RST_N && hits != expected;
  assign reach = RST_N && hits[1] && valid[0] && !hits[0] && stim[101:96] == probe[5:0];
`ifdef E4_TRACE
  always @(posedge CLK)
    $display("probe=%h valid=%h row0=%h row1=%h hits=%h expected=%h", probe,valid,stim[127:96],stim[159:128],hits,expected);
`endif
endmodule
