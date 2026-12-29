// E4-P2C: production mkQpState configured through its real cfg port during
// reset. Four overlapping symbolic reservation streams. The reference allocates
// each PSN at the production issue seam (handleReserve), independent of response
// stalls, and checks exact committed response intervals plus issued/committed
// conservation. Legal: four valid QPs, PMTU 0..4, MRC profile, len 0..4096.
module e4_qp_concurrent(
 input wire CLK, input wire RST_N,
 input wire [49:0] in_value, input wire EN_in, input wire EN_out,
 input wire [29:0] cfg_value, input wire EN_cfg, input wire EN_cfg_deq,
 output wire RDY_in, output wire out_valid, output wire [68:0] out_value,
 output wire RDY_out, output wire RDY_cfg, output wire cfg_valid,
 output wire RDY_cfg_deq, output wire issue_fire, output wire [49:0] issue_value);
 mkE4QpState dut(.CLK(CLK),.RST_N(RST_N),
  .reserve_request_enq_value(in_value),.EN_reserve_request_enq(EN_in),
  .RDY_reserve_request_enq(RDY_in),.reserve_response_first(out_value),
  .EN_reserve_response_deq(EN_out),.RDY_reserve_response_deq(RDY_out),
  .reserve_response_notEmpty(out_valid),
  .cfg_request_enq_value(cfg_value),.EN_cfg_request_enq(EN_cfg),
  .RDY_cfg_request_enq(RDY_cfg),.cfg_response_first(cfg_valid),
  .EN_cfg_response_deq(EN_cfg_deq),.RDY_cfg_response_deq(RDY_cfg_deq),
  .cfg_response_notEmpty(),.issue_fire(issue_fire),.issue_value(issue_value));
 wire [1:0] qpn=issue_value[1:0];
 wire mrc=issue_value[2];
 wire [2:0] pmtu=issue_value[5:3];
 wire [24:0] len=issue_value[30:6];
 reg [17:0] count_c;
 reg [24:0] n;
 integer j;
 always @* begin
  count_c=0;n=len;
  if(len!=0) begin
   if(mrc) begin
    for(j=0;j<13;j=j+1) if(n>=(25'd16<<{22'd0,pmtu})) n=n-(25'd16<<{22'd0,pmtu});
    count_c=18'd1+((len-1)>>(8+pmtu));
   end else case(pmtu)
    0:count_c=18'd1+((len+25'd15)/25'd244);
    1:count_c=18'd1+((len+25'd15)/25'd500);
    2:count_c=18'd1+((len+25'd15)/25'd1012);
    3:count_c=18'd1+((len+25'd15)/25'd2036);
    4:count_c=18'd1+((len+25'd15)/25'd4084);
    default:count_c=18'd1+((len+25'd15)/25'd8180);
   endcase
  end
 end
 reg sampled=0,prev_rst=0;
 reg [7:0] cfg_sent=0;
 reg [7:0] issued=0,committed=0;
 reg [23:0] next_psn[0:3];
 reg [4:0] req_count[0:3];
 reg [4:0] resp_count[0:3];
 reg [24:0] q_len[0:15]; reg [2:0] q_pmtu[0:15]; reg q_mrc[0:15];
 reg [1:0] q_qpn[0:15]; reg [17:0] q_count[0:15];
 reg [3:0] q_head[0:3],q_tail[0:3];
 reg [68:0] issued_resp[0:15];
 integer s,k;
 always @(posedge CLK) begin
  sampled<=1;prev_rst<=RST_N;
  if(!RST_N) begin
   cfg_sent<=0;issued<=0;committed<=0;
   for(s=0;s<4;s=s+1) begin
    next_psn[s]<=24'h1000*s;req_count[s]<=0;resp_count[s]<=0;q_head[s]<=0;q_tail[s]<=0;
   end
  end else begin
   // Four configuration writes are accepted during the first four active steps.
   if(cfg_sent<4) cfg_sent<=cfg_sent+1;
   if(EN_cfg_deq && RDY_cfg_deq) begin end
   if(EN_in && RDY_in) begin
    q_len[qpn*4+q_tail[qpn]]<=len;q_pmtu[qpn*4+q_tail[qpn]]<=pmtu;q_mrc[qpn*4+q_tail[qpn]]<=mrc;
    q_qpn[qpn*4+q_tail[qpn]]<=qpn;q_count[qpn*4+q_tail[qpn]]<=count_c;
    q_tail[qpn]<=q_tail[qpn]+1;req_count[qpn]<=req_count[qpn]+1;
   end
   // Production issue seam: request leaves ingress and issued increments.
   if(issue_fire) begin
    issued<=issued+1;
    issued_resp[issued[3:0]]<={26'd0,out_value[1:0],0}; // overwritten below by live request metadata
    issued_resp[issued[3:0]][68:43]<=0;
    issued_resp[issued[3:0]][42:19]<=next_psn[qpn];
    issued_resp[issued[3:0]][17:0]<=count_c;
    issued_resp[issued[3:0]][20:18]<=pmtu;
    issued_resp[issued[3:0]][1:0]<=qpn;
    next_psn[qpn]<=next_psn[qpn]+count_c;
   end
   if(sampled && prev_rst) begin
    assert(!out_valid || committed<issued);
    if(out_valid) begin
     assert(out_value==issued_resp[committed[3:0]]);
    end
   end
   if(out_valid) committed<=committed+1;
  end
 end
 initial begin assume(!RST_N);assume(!EN_in);assume(!EN_out);assume(!EN_cfg);assume(!EN_cfg_deq);end
always @* begin
 assume(in_value[0]==1);
 assume(in_value[1:0]<4);
 assume(pmtu<=4);
 assume(len<=25'd4096);
 assume(!EN_in || RDY_in);
 assume(!EN_out || RDY_out);
 assume(!EN_cfg || RDY_cfg);
 assume(!EN_cfg_deq || RDY_cfg_deq);
 if (sampled) assume(RST_N);
 if(cfg_sent<4) begin
  assume(EN_cfg); assume(cfg_value[29:28]==cfg_sent[1:0]);
  assume(cfg_value[27]==1); assume(cfg_value[26:24]==0);
  assume(cfg_value[23:0]==24'h1000*cfg_sent[1:0]);
 end else assume(!EN_cfg);
end
endmodule
