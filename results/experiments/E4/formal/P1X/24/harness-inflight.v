// E4-P1: exactly one decoded submission per accepted legal doorbell.
// Full legal legal input domain: aligned BAR base 0x100000000, 8-byte stores,
// byte enable ff, four aligned doorbell words, arbitrary 64-bit tokens, arbitrary
// input/output stalls. No assumption that a request is ever accepted.
module e4_doorbell(
 input wire CLK, input wire RST_N,
 input wire [143:0] in_value, input wire EN_in, input wire EN_out,
 output wire RDY_in, output wire out_valid, output wire [87:0] out_value,
 output wire RDY_out, input wire [1:0] db_count, input wire [1:0] dec_count);
 mkE4Decoder dut(.CLK(CLK),.RST_N(RST_N),.doorbellIn_enq_value(in_value),
  .EN_doorbellIn_enq(EN_in),.RDY_doorbellIn_enq(RDY_in),
  .decodedOut_first(out_value),.EN_decodedOut_deq(EN_out),
  .RDY_decodedOut_deq(RDY_out),.decodedOut_notEmpty(out_valid),.db_count(db_count),.dec_count(dec_count));
 wire [63:0] bar=64'h0000000010000000;
 wire legal=in_value[143:80]==bar && in_value[2:0]==0 &&
            in_value[71:64]==8 && in_value[79:72]==8'hff;
  reg sampled=0, prev_rst=0;
 reg [15:0] accepted=0, delivered=0;
 reg [87:0] scoreboard [0:15];
 integer k;
 always @(posedge CLK) begin
  sampled<=1; prev_rst<=RST_N;
  if (!RST_N) begin accepted<=0; delivered<=0; end
  else begin
   if (EN_in && RDY_in) begin
    scoreboard[accepted[3:0]] <= {8'd0,in_value[18:16],in_value[63:0]};
    accepted<=accepted+1;
   end
   if (EN_out && RDY_out) delivered<=delivered+1;
  end
 end
 initial begin assume(!RST_N); assume(!EN_in); assume(!EN_out); end
always @* begin
 assume(legal);
 if (sampled) assume(RST_N);

 if(sampled && prev_rst && RST_N) begin
  assert(accepted>=1);
  assert(db_count+dec_count>=1);
  assert(accepted==delivered+db_count+dec_count);
  if(EN_out && RDY_out) begin
   assert(delivered<accepted);
   assert(out_value==scoreboard[delivered[3:0]]);
  end
  assert(!out_valid || delivered<accepted);
 end
 assume(!EN_in || RDY_in);
 assume(!EN_out || RDY_out);
end

endmodule
