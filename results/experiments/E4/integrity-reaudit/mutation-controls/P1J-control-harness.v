// E4 integrity mutation control P1J: tiny formal-only model with a deliberately
// corrupted first output token. This checks that the conservation assertion is
// non-vacuous and falsifiable; it is not RTL evidence.
module e4_doorbell(
 input wire CLK, input wire RST_N,
 input wire [143:0] in_value, input wire EN_in, input wire EN_out,
 output wire RDY_in, output wire out_valid, output wire [87:0] out_value,
 output wire RDY_out);
 wire [63:0] bar=64'h0000000010000000;
 wire legal=in_value[143:80]==bar && in_value[2:0]==0 &&
            in_value[71:64]==8 && in_value[79:72]==8'hff;
 reg sampled, prev_rst;
 reg [15:0] accepted, delivered;
 reg [87:0] scoreboard [0:15];
 assign RDY_in=(accepted-delivered<2);
 assign out_valid=(accepted>delivered);
 assign RDY_out=out_valid;
 assign out_value=(delivered==0) ? 88'd1 : scoreboard[delivered[3:0]];
 always @(posedge CLK) begin
  sampled<=1'b1; prev_rst<=RST_N;
  if (!RST_N) begin accepted<=0; delivered<=0; scoreboard[0]<=88'd0; end
  else begin
   if (EN_in && RDY_in) begin scoreboard[accepted[3:0]]<=88'd0; accepted<=accepted+1; end
   if (EN_out && RDY_out) delivered<=delivered+1;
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
 end
endmodule
