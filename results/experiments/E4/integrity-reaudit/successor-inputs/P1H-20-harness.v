// E4 integrity successor P1H: legal doorbells QPN0..3, arbitrary stalls.
// Safety only: accepted-delivered <=2 bounds the 16-entry scoreboard. No liveness,
// fairness, drain, wrap/reuse, or accepted+delivered reachability claim.
module e4_doorbell(
 input wire CLK, input wire RST_N,
 input wire [143:0] in_value, input wire EN_in, input wire EN_out,
 output wire RDY_in, output wire out_valid, output wire [87:0] out_value,
 output wire RDY_out);
 mkE4Decoder dut(.CLK(CLK),.RST_N(RST_N),.doorbellIn_enq_value(in_value),
  .EN_doorbellIn_enq(EN_in),.RDY_doorbellIn_enq(RDY_in),
  .decodedOut_first(out_value),.EN_decodedOut_deq(EN_out),
  .RDY_decodedOut_deq(RDY_out),.decodedOut_notEmpty(out_valid));
 wire [63:0] bar=64'h0000000010000000;
 wire legal=in_value[143:80]==bar && in_value[2:0]==0 &&
            in_value[71:64]==8 && in_value[79:72]==8'hff;
 reg sampled, prev_rst;
 reg [15:0] accepted, delivered;
 reg [87:0] scoreboard [0:15];
 // Exactly one sequential driver for every monitor register. Initial values are
 // not used; the reset prefix establishes state before any assertion is enabled.
 always @(posedge CLK) begin
  sampled<=1'b1; prev_rst<=RST_N;
  if (!RST_N) begin
   accepted<=16'd0; delivered<=16'd0;
  end else begin
   if (EN_in && RDY_in) begin
    scoreboard[accepted[3:0]] <= {8'd0,in_value[18:16],in_value[63:0]};
    accepted<=accepted+16'd1;
   end
   if (EN_out && RDY_out) delivered<=delivered+16'd1;
  end
 end
 initial begin assume(!RST_N); assume(!EN_in); assume(!EN_out); end
 always @* begin
  assume(legal);
  if (sampled) assume(RST_N);
  if (sampled && prev_rst && RST_N) begin
   assert(!(EN_out && RDY_out) || delivered<accepted);
   assert(!(EN_out && RDY_out) || out_value==scoreboard[delivered[3:0]]);
   assert(!out_valid || delivered<accepted);
  end
  assume(!EN_in || RDY_in);
  assume(!EN_out || RDY_out);
  if (accepted-delivered>16'd2) assume(!EN_in);
 end
endmodule
