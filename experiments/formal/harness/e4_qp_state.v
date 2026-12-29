// E4-P2: real mkQpState with four QP streams and overlapping symbolic requests.
// The single shared pipeline is fed by an independent reference model of four
// 2-deep request FIFOs; legal reservations have configured QP and PMTU <=4.
// PSN intervals are allocated at response visibility and must exactly match a
// per-QP reference cursor. No assertions on liveness/fairness.
module e4_qp_state(
 input wire CLK, input wire RST_N,
 input wire [49:0] in_value, input wire EN_in, input wire EN_out,
 output wire RDY_in, output wire out_valid, output wire [68:0] out_value,
 output wire RDY_out);
 mkE4QpState dut(.CLK(CLK),.RST_N(RST_N),
  .reserve_request_enq_value(in_value),.EN_reserve_request_enq(EN_in),
  .RDY_reserve_request_enq(RDY_in),.reserve_response_first(out_value),
  .EN_reserve_response_deq(EN_out),.RDY_reserve_response_deq(RDY_out),
  .reserve_response_notEmpty(out_valid));
 wire mrc=in_value[2];
 wire [2:0] pmtu=in_value[5:3];
 wire [24:0] len=in_value[30:6];
 reg [17:0] count_c;
 reg [24:0] n;
 integer j;
 always @* begin
  count_c=0; n=len;
  if (len!=0) begin
   if (mrc) begin
    for (j=0;j<13;j=j+1)
     if (n >= (25'd16 << {22'd0,pmtu})) n=n-(25'd16 << {22'd0,pmtu});
    count_c=18'd1+((len-1)>>(8+pmtu));
   end else begin
    case (pmtu)
     0: count_c=18'd1+((len+25'd15)/25'd244);
     1: count_c=18'd1+((len+25'd15)/25'd500);
     2: count_c=18'd1+((len+25'd15)/25'd1012);
     3: count_c=18'd1+((len+25'd15)/25'd2036);
     4: count_c=18'd1+((len+25'd15)/25'd4084);
     default: count_c=18'd1+((len+25'd15)/25'd8180);
    endcase
   end
  end
 end
 reg sampled=0,prev_rst=0;
 reg [4:0] req_count[0:3];
 reg [4:0] resp_count[0:3];
 reg [23:0] next_psn[0:3];
 reg [24:0] q_len[0:15];
 reg [2:0] q_pmtu[0:15];
 reg q_mrc[0:15];
 reg [1:0] q_qpn[0:15];
 reg [17:0] q_count[0:15];
 reg [3:0] q_head[0:3];
 reg [3:0] q_tail[0:3];
 integer s,k;
 always @(posedge CLK) begin
  sampled<=1; prev_rst<=RST_N;
  if (!RST_N) begin
   for(s=0;s<4;s=s+1) begin
    req_count[s]<=0;resp_count[s]<=0;q_head[s]<=0;q_tail[s]<=0;
    next_psn[s]<=24'h000000+24'h1000*s;
   end
  end else begin
   if (EN_in && RDY_in) begin
    q_len[in_value[1:0]*4+q_tail[in_value[1:0]]]<=len;
    q_pmtu[in_value[1:0]*4+q_tail[in_value[1:0]]]<=pmtu;
    q_mrc[in_value[1:0]*4+q_tail[in_value[1:0]]]<=mrc;
    q_qpn[in_value[1:0]*4+q_tail[in_value[1:0]]]<=in_value[1:0];
    q_count[in_value[1:0]*4+q_tail[in_value[1:0]]]<=count_c;
    q_tail[in_value[1:0]]<=q_tail[in_value[1:0]]+1;
    req_count[in_value[1:0]]<=req_count[in_value[1:0]]+1;
   end
   if (sampled && prev_rst) begin
    assert(!out_valid || (req_count[out_value[1:0]]!=0));
    if (out_valid) begin
     assert(out_value[24:21]==q_qpn[out_value[1:0]*4+q_head[out_value[1:0]]]);
     assert(out_value[20:18]==q_pmtu[out_value[1:0]*4+q_head[out_value[1:0]]]);
     assert(out_value[17:0]==q_count[out_value[1:0]*4+q_head[out_value[1:0]]]);
     assert(out_value[42:19]==next_psn[out_value[1:0]]);
     assert(out_value[68:43]==0);
    end
   end
   if (out_valid) begin
    next_psn[out_value[1:0]]<=next_psn[out_value[1:0]]+q_count[out_value[1:0]*4+q_head[out_value[1:0]]];
    q_head[out_value[1:0]]<=q_head[out_value[1:0]]+1;
    resp_count[out_value[1:0]]<=resp_count[out_value[1:0]]+1;
   end
   if (EN_out && RDY_out) assert(out_valid);
  end
 end
 initial begin assume(!RST_N); assume(!EN_in); assume(!EN_out); end
always @* begin
 assume(in_value[0]==1);
 assume(in_value[1:0]<4);
 assume(pmtu<=4);
 assume(len<=25'd4096);
 assume(!EN_in || RDY_in);
 assume(!EN_out || RDY_out);
 if (sampled) assume(RST_N);
 if(EN_in && RDY_in) assume(req_count[in_value[1:0]]<2);
end
endmodule
