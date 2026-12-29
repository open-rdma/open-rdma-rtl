module top(input CLK, RST_N, input [447:0] stim, output violation, reach);
  wire [63:0] matched = stim[63:0];
  wire [63:0] cum = stim[127:64];
  wire [63:0] sack = stim[191:128];
  wire [63:0] pending = stim[255:192];
  wire [191:0] states = stim[447:256];
  wire [63:0] after_feedback, sent;
  mkRetxStateManager dut(.CLK(CLK), .RST_N(RST_N), .snapshot(stim), .observed(after_feedback));
  genvar i;
  generate for (i = 0; i < 64; i = i + 1) begin: row
    assign sent[i] = states[i*3 +: 3] == 2;
  end endgenerate
  wire [63:0] expected = pending | (matched & sent & (cum | sack));
  assign violation = RST_N && after_feedback != expected;
  assign reach = RST_N && pending[2:0] == 0 && after_feedback[2:0] == 3'b110 &&
                 matched[2:0] == 7 && sent[2:0] == 7 && cum[2:0] == 4 && sack[2:0] == 2;
`ifdef E4_TRACE
  always @(posedge CLK)
    $display("matched=%h cum=%h sack=%h sent=%h pending=%h got=%h expected=%h",matched,cum,sack,sent,pending,after_feedback,expected);
`endif
endmodule
