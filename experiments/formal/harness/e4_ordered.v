// E4-P3: real M8 ordered queue, one configured QP, one symbolic legal flag and
// arbitrary stalls. DMA retire is the only progress event. A flag request may
// become visible only after a successful retire with globalSeq 0 and ACK >=
// barrier. No wrap/epoch change, invalid input or fairness claims.
module e4_ordered(
 input wire CLK, input wire RST_N,
 input wire [175:0] flag_value, input wire EN_flag,
 input wire [189:0] retire_value, input wire EN_retire,
 input wire EN_req_deq, input wire EN_credit_deq,
 output wire RDY_flag, output wire RDY_retire,
 output wire req_valid, output wire [223:0] req_value, output wire RDY_req_deq,
 output wire credit_valid, output wire faulted,
 output wire [23:0] ack_psn);
 wire [276:0] cfg;
 wire [63:0] vb=64'h0000000000000000;
 wire [63:0] pb=64'h0000000010000000;
 wire [63:0] region=64'h0000000000001000;
 assign cfg={2'd0,2'd0,region,pb,vb,32'h1234,24'd1,3'd0,1'b1,24'd1,24'd1};
 wire [23:0] barrier=flag_value[167:144];
 wire [63:0] addr=flag_value[143:80];
 reg [23:0] ref_ack=24'd0;
 wire watermark_ok=ref_ack>=barrier;
 mkE4Ordered dut(.CLK(CLK),.RST_N(RST_N),
  .configureEpoch_value(16'd1),.EN_configureEpoch(1'b0),.RDY_configureEpoch(),
  .configure_index(2'd0),.configure_cfg(cfg),.EN_configure(1'b0),.RDY_configure(),
  .EN_start(1'b0),.RDY_start(),.dmaAckPsn_index(2'd0),.dmaAckPsn(dut_dmaAckPsn),
  .RDY_dmaAckPsn(),.faulted(faulted),.RDY_faulted(),
  .retireIn_enq_value(retire_value),.EN_retireIn_enq(EN_retire),.RDY_retireIn_enq(RDY_retire),
  .orderedFlagIn_enq_value(flag_value),.EN_orderedFlagIn_enq(EN_flag),.RDY_orderedFlagIn_enq(RDY_flag),
  .flagRequestOut_first(req_value),.RDY_flagRequestOut_first(),.EN_flagRequestOut_deq(EN_req_deq),
  .RDY_flagRequestOut_deq(RDY_req_deq),.flagRequestOut_notEmpty(req_valid),
  .flagResponseIn_enq_value(81'd0),.EN_flagResponseIn_enq(1'b0),.RDY_flagResponseIn_enq(),
  .creditOut_first(),.RDY_creditOut_first(),.EN_creditOut_deq(EN_credit_deq),.RDY_creditOut_deq(),
  .creditOut_notEmpty(credit_valid),.completionOut_first(),.RDY_completionOut_first(),
  .EN_completionOut_deq(1'b0),.RDY_completionOut_deq(),.completionOut_notEmpty(),
  .errorOut_first(),.RDY_errorOut_first(),.EN_errorOut_deq(1'b0),.RDY_errorOut_deq(),
  .errorOut_notEmpty());
 assign ack_psn=dut_dmaAckPsn;
 reg sampled=0,prev_rst=0;
 reg [7:0] next_seq=0;
 reg [7:0] expected_seq=0;
 always @(posedge CLK) begin
  sampled<=1; prev_rst<=RST_N;
  if (!RST_N) begin ref_ack<=24'd0; next_seq<=0; expected_seq<=0; end
  else begin
   if (sampled && prev_rst) begin
    assert(!req_valid || watermark_ok);
    assert(!credit_valid || watermark_ok);
   end
   if (EN_retire && RDY_retire) ref_ack<=retire_value[73:50];
   if (req_valid) expected_seq<=req_value[63:0];
   if (EN_req_deq && RDY_req_deq) next_seq<=next_seq+1;
  end
 end
 initial begin assume(!RST_N); assume(!EN_flag); assume(!EN_retire); assume(!EN_req_deq); end
always @* begin
 assume(flag_value[175:144]==24'd1);
 assume(flag_value[139:136]==4'h0);
 assume(flag_value[143:80]<region && ({1'b0,flag_value[143:80]}+65'd4)<=region);
 assume(flag_value[81]==0 && flag_value[80]==0);
 assume(barrier<24'h800000 && barrier>=24'd1 && barrier<=24'd63);
 assume(retire_value[125:124]==2'd0);
 assume(retire_value[142:120]==24'd1);
 assume(retire_value[95:95]==1);
 assume(retire_value[94:94]==1);
 assume(retire_value[119:96]==next_seq);
 assume(retire_value[73:50]<=24'd63 && retire_value[73:50]>=ref_ack);
 assume(retire_value[93:93]==0);
 assume(!EN_flag || RDY_flag);
 assume(!EN_retire || RDY_retire);
 assume(!EN_req_deq || RDY_req_deq);
 if (sampled) assume(RST_N);
end
endmodule
