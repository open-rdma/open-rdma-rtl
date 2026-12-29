module top(input CLK, RST_N, input [4:0] stim, output violation, reach);
  wire epoch_ready, cfg_ready, start_ready, ret_ready, flag_ready, take, valid, credit, fault;
  wire [223:0] head;
  wire [23:0] ack;
  wire [276:0] cfg = {1'b1,24'd1,24'd1,3'd0,32'h1234,64'd0,64'h10000000,64'd4096,1'b1};
  reg [1:0] phase;
  reg [4:0] age;
  reg [3:0] retired, ref_ack, barrier;
  reg accepted, delivered, waited, failed;
  wire epoch = RST_N && phase == 0 && epoch_ready;
  wire configure = RST_N && phase == 1 && cfg_ready;
  wire start = RST_N && phase == 2 && start_ready;
  wire [23:0] candidate = {21'd0, stim[2:0]} + 24'd1;
  wire [23:0] next_ack = {20'd0, retired} + 24'd1;
  wire push = RST_N && !accepted && flag_ready;
  wire retire = RST_N && stim[3] && ret_ready && retired < 8;
  wire pop = RST_N && stim[4] && take;
  mkE4Ordered dut(.CLK(CLK), .RST_N(RST_N), .configureEpoch_value(16'd1),
    .EN_configureEpoch(epoch), .RDY_configureEpoch(epoch_ready),
    .configure_index(2'd0), .configure_cfg(cfg), .EN_configure(configure), .RDY_configure(cfg_ready),
    .EN_start(start), .RDY_start(start_ready), .dmaAckPsn_index(2'd0), .dmaAckPsn(ack), .faulted(fault),
    .retireIn_enq_value({60'd0,retired,2'd0,24'd1,next_ack,1'b1,1'b1,next_ack,1'b0,24'd0,25'd0}),
    .EN_retireIn_enq(retire), .RDY_retireIn_enq(ret_ready),
    .orderedFlagIn_enq_value({24'd1,candidate,64'd4,32'h1234,32'hdeadbeef}),
    .EN_orderedFlagIn_enq(push), .RDY_orderedFlagIn_enq(flag_ready),
    .flagRequestOut_first(head), .flagRequestOut_notEmpty(valid),
    .RDY_flagRequestOut_deq(take), .EN_flagRequestOut_deq(pop),
    .flagResponseIn_enq_value(81'd0), .EN_flagResponseIn_enq(1'b0),
    .creditOut_notEmpty(credit), .EN_creditOut_deq(1'b0),
    .EN_completionOut_deq(1'b0), .EN_errorOut_deq(1'b0));
  // A successful non-completing retire advances the watermark one registered
  // FIFO stage after acceptance. Never use the current symbolic flag as reference.
  wire early = !accepted || ref_ack < barrier;
  wire bad = fault || ack != ref_ack || valid != take || (credit && (!delivered || early)) ||
             (valid && (delivered || early || head[119:96] != barrier));
  assign violation = RST_N && (failed || bad);
  assign reach = RST_N && waited && delivered && credit;
  always @(posedge CLK) begin
    if (!RST_N) begin
      phase <= 0; age <= 0; accepted <= 0; delivered <= 0; waited <= 0;
      barrier <= 0; retired <= 0; ref_ack <= 0; failed <= 0;
    end else begin
      failed <= failed || bad;
      if (epoch || configure || start) phase <= phase + 1;
      if (push) begin accepted <= 1; barrier <= candidate[3:0]; end
      if (accepted) age <= age + 1;
      if (accepted && age >= 13 && ref_ack > 0 && early && !valid) waited <= 1;
      if (retire) retired <= retired + 1;
      ref_ack <= retired;
      if (pop) delivered <= 1;
    end
  end
`ifdef E4_TRACE
  always @(posedge CLK) if (RST_N)
    $display("phase=%d push=%b barrier=%d retire=%b retired=%d ack=%d ref=%d valid=%b pop=%b credit=%b waited=%b fault=%b bad=%b",phase,push,barrier,retire,retired,ack,ref_ack,valid,pop,credit,waited,fault,bad);
`endif
endmodule
