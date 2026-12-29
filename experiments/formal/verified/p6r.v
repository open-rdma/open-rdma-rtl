module top(input CLK, RST_N, input [5183:0] stim, output violation, reach);
  wire [32:0] result;
  mkRetxStateManager dut(.CLK(CLK), .RST_N(RST_N), .snapshot(stim), .observed(result));
  wire [5:0] cursor = stim[27:22];
  reg [71:0] row;
  reg [2:0] state;
  integer i;
  always @* begin
    row = 0; state = 0;
    for (i = 0; i < 64; i = i + 1) if (cursor == i) begin
      row = stim[576 + 72*i +: 72];
      state = stim[224 + 3*i +: 3];
    end
  end
  wire valid = stim[32 + cursor];
  wire leased = stim[96 + cursor];
  reg reset_owner;
  integer k;
  // Priority encoder: lowest numbered matching QPN, including disabled keys.
  always @* begin
    reset_owner = 0;
    for (k = 3; k >= 0; k = k-1)
      if (stim[432 + k*40 +: 24] == row[71:48])
        reset_owner = stim[28+k] && stim[416 + k*40 +: 16] == row[47:32];
  end
  wire eligible = valid && (state == 4 || reset_owner) && !leased;
  wire idle = stim[21:14] == 0 && (stim[13:10] == 0 || stim[13:10] == 8) &&
              stim[9:1] == 0 && stim[223:160] == 0;
  wire issue = result[32];
  assign violation = RST_N && (issue != (eligible && idle && stim[0]) ||
                     (issue && row[31:0] != result[31:0]));
  assign reach = RST_N && issue && state == 4 && !reset_owner && |row[31:6] && row[5:0] == cursor;
`ifdef E4_TRACE
  always @(posedge CLK)
    $display("cursor=%d valid=%b state=%d reset_owner=%b lease=%b idle=%b issue=%b handle=%h expected=%h",cursor,valid,state,reset_owner,leased,idle,issue,result[31:0],row[31:0]);
`endif
endmodule
