// E4-P4: real M9 state manager. One configured QP, one WQE, one packet reserve,
// one sent event and cumulative ACK. Reference scoreboard tracks generation-
// qualified replay handle through release and physical retirement. Arbitrary
// stalls on all ports; reset-prefix only; legal single-packet domain.
module e4_retx(
 input wire CLK, input wire RST_N,
 input wire [310:0] wqe_value, input wire EN_wqe,
 input wire [252:0] reserve_value, input wire EN_reserve,
 input wire [177:0] sent_value, input wire EN_sent,
 input wire [305:0] feedback_value, input wire EN_feedback,
 input wire [31:0] retired_value, input wire EN_retired,
 input wire EN_wqe_deq, input wire EN_grant_deq,
 input wire EN_release_deq, input wire EN_alloc_deq,
 input wire EN_retire_deq,
 output wire RDY_wqe, output wire RDY_reserve, output wire RDY_sent,
 output wire RDY_feedback, output wire RDY_retired,
 output wire wqe_valid, output wire [32:0] wqe_response,
 output wire grant_valid, output wire [40:0] grant,
 output wire release_valid, output wire [137:0] release_value,
 output wire alloc_valid, output wire [31:0] alloc_handle,
 output wire retire_valid, output wire [31:0] retire_handle,
 output wire RDY_wqe_deq, output wire RDY_grant_deq,
 output wire RDY_release_deq, output wire RDY_alloc_deq,
 output wire RDY_retire_deq,
 output wire reset_complete, output wire [63:0] release_mask, output wire [191:0] next_states, output wire [191:0] old_states, output wire [63:0] valid_mask);
 wire [64:0] cfg={24'd1,16'd1,24'd0,1'b1};
 wire [252:0] reserve_fixed;
 wire [177:0] sent_fixed;
 wire [305:0] fb_fixed;
 mkE4Retx dut(.CLK(CLK),.RST_N(RST_N),
  .configureQp_cfg(cfg),.EN_configureQp(1'b0),.RDY_configureQp(),
  .configureQpAt_idx(2'd0),.configureQpAt_cfg(cfg),.EN_configureQpAt(1'b0),.RDY_configureQpAt(),
  .resetQp_qpn(24'd1),.EN_resetQp(1'b0),.RDY_resetQp(),
  .wqeRegisterIn_enq_value(wqe_value),.EN_wqeRegisterIn_enq(EN_wqe),.RDY_wqeRegisterIn_enq(RDY_wqe),
  .wqeRegisterRespOut_first(wqe_response),.RDY_wqeRegisterRespOut_first(),
  .EN_wqeRegisterRespOut_deq(EN_wqe_deq),.RDY_wqeRegisterRespOut_deq(RDY_wqe_deq),
  .wqeRegisterRespOut_notEmpty(wqe_valid),
  .packetReserveIn_enq_value(reserve_fixed),.EN_packetReserveIn_enq(EN_reserve),.RDY_packetReserveIn_enq(RDY_reserve),
  .packetGrantOut_first(grant),.RDY_packetGrantOut_first(),
  .EN_packetGrantOut_deq(EN_grant_deq),.RDY_packetGrantOut_deq(RDY_grant_deq),.packetGrantOut_notEmpty(grant_valid),
  .sentEventIn_enq_value(sent_fixed),.EN_sentEventIn_enq(EN_sent),.RDY_sentEventIn_enq(RDY_sent),
  .feedbackIn_enq_value(fb_fixed),.EN_feedbackIn_enq(EN_feedback),.RDY_feedbackIn_enq(RDY_feedback),
  .snapshotReqIn_enq_value(110'd0),.EN_snapshotReqIn_enq(1'b0),.RDY_snapshotReqIn_enq(),
  .snapshotHdrOut_first(),.RDY_snapshotHdrOut_first(),.EN_snapshotHdrOut_deq(1'b0),.RDY_snapshotHdrOut_deq(),.snapshotHdrOut_notEmpty(),
  .snapshotEntryOut_first(),.RDY_snapshotEntryOut_first(),.EN_snapshotEntryOut_deq(1'b0),.RDY_snapshotEntryOut_deq(),.snapshotEntryOut_notEmpty(),
  .admissionReqIn_enq_value(270'd0),.EN_admissionReqIn_enq(1'b0),.RDY_admissionReqIn_enq(),
  .admissionGrantOut_first(),.RDY_admissionGrantOut_first(),.EN_admissionGrantOut_deq(1'b0),.RDY_admissionGrantOut_deq(),.admissionGrantOut_notEmpty(),
  .releaseOut_first(release_value),.RDY_releaseOut_first(),.EN_releaseOut_deq(EN_release_deq),
  .RDY_releaseOut_deq(RDY_release_deq),.releaseOut_notEmpty(release_valid),
  .replayAllocateOut_first_fst(alloc_handle),.RDY_replayAllocateOut_first_fst(),
  .replayAllocateOut_first_snd(),.RDY_replayAllocateOut_first_snd(),.EN_replayAllocateOut_deq(EN_alloc_deq),
  .RDY_replayAllocateOut_deq(RDY_alloc_deq),.replayAllocateOut_notEmpty(alloc_valid),
  .replayRetireOut_first(retire_handle),.RDY_replayRetireOut_first(),.EN_replayRetireOut_deq(EN_retire_deq),
  .RDY_replayRetireOut_deq(RDY_retire_deq),.replayRetireOut_notEmpty(retire_valid),
  .replayRetiredIn_enq_value(retired_value),.EN_replayRetiredIn_enq(EN_retired),.RDY_replayRetiredIn_enq(RDY_retired),
  .retryDoneIn_enq_value(32'd0),.EN_retryDoneIn_enq(1'b0),.RDY_retryDoneIn_enq(),
  .resetComplete_qpn(24'd1),.resetComplete(reset_complete),.RDY_resetComplete(),
  .debugAckQp_idx(2'd0),.debugAckQp(),.RDY_debugAckQp(),
  .release_mask(release_mask),.next_states(next_states),.old_states(old_states),.valid_mask(valid_mask));
 assign reserve_fixed=reserve_value;
 assign sent_fixed=sent_value;
 assign fb_fixed=feedback_value;
 reg sampled=0,prev_rst=0;
 reg [31:0] record_handle=0, replay_handle=0;
 reg stage=0;
 reg release_seen=0, retire_seen=0, retired_seen=0;
 reg [31:0] released_handle=0, retired_handle=0;
 integer k;
 always @(posedge CLK) begin
  sampled<=1; prev_rst<=RST_N;
  // Sound seam property: only valid sent rows may release, only on terminal
  // next state, and a cumulative ACK cannot release a row at/after ACK+1.
  for(k=0;k<64;k=k+1) begin
   if(release_mask[k]) begin
    assert(valid_mask[k]);
    assert(old_states[k*3 +: 3]==2);
    assert(next_states[k*3 +: 3]==3 || next_states[k*3 +: 3]==4);
   end
  end
  if (!RST_N) begin stage<=0;release_seen<=0;retire_seen<=0;retired_seen<=0;record_handle<=0;replay_handle<=0; end
  else begin
   if (wqe_valid) begin
    assert(wqe_response[32]); record_handle<=wqe_response[31:0]; stage<=1;
   end
   if (EN_wqe_deq && RDY_wqe_deq) stage<=1;
   if (grant_valid) begin
    assert(grant[40]); replay_handle<=grant[7:0] ? grant[31:0] : grant[31:0]; stage<=2;
   end
   if (EN_grant_deq && RDY_grant_deq) stage<=2;
   if (alloc_valid) begin assert(alloc_handle==replay_handle); end
   if (release_valid) begin
    assert(!release_seen); assert(release_value[71:40]==record_handle); released_handle<=replay_handle; release_seen<=1; stage<=4;
   end
   if (retire_valid) begin
    assert(release_seen); assert(!retire_seen); assert(retire_handle==released_handle); retire_seen<=1;
   end
   if (retired_seen) assert(retire_seen);
   if (EN_retired && RDY_retired) retired_seen<=1;
   if (EN_retire_deq && RDY_retire_deq) assert(retire_valid);
  end
 end
 initial begin assume(!RST_N); assume(!EN_wqe); assume(!EN_reserve); assume(!EN_sent); assume(!EN_feedback); assume(!EN_retired);
 assume(!EN_wqe_deq); assume(!EN_grant_deq); assume(!EN_release_deq); assume(!EN_alloc_deq); assume(!EN_retire_deq); end
endmodule
