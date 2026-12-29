// E4 P5 final independent raw-enable reference for mkRetxSmallQueue3.
// No initial assumptions/asserted stimuli. Count/pointers reset only; data does
// not reset and has independent arbitrary initial state, matching mkRegU.
module e4_p5_ring_final(
  input wire CLK, input wire RST_N,
  input wire [31:0] value,
  input wire EN_enq, input wire EN_deq, input wire EN_clear,
  output wire RDY_enq, output wire RDY_deq,
  output wire valid, output wire [31:0] head, output wire not_full,
  output wire [1:0] ref_count, output wire [1:0] dut_count,
  output wire [31:0] ref_head,
  output wire enq_handshake, output wire deq_handshake,
  output wire match_count, output wire match_ready,
  output wire match_head, output wire match_shape, output wire match_state);
  mkE4SmallQueue3 dut(
    .CLK(CLK), .RST_N(RST_N), .enq_1(value),
    .EN_enq(EN_enq), .RDY_enq(RDY_enq),
    .EN_deq(EN_deq), .RDY_deq(RDY_deq),
    .first(head), .RDY_first(), .notFull(not_full), .RDY_notFull(),
    .notEmpty(valid), .RDY_notEmpty(), .EN_clear(EN_clear), .RDY_clear(),
    .dbg_count(dut_count));

  reg [1:0] rc, rr, wr;
  reg [31:0] rd0, rd1, rd2;
  wire ref_valid = rc != 0;
  wire ref_not_full = rc < 3;
  wire [31:0] rh = rr == 0 ? rd0 : rr == 1 ? rd1 : rd2;
  assign ref_count = rc;
  assign ref_head = rh;
  assign enq_handshake = EN_enq && RDY_enq;
  assign deq_handshake = EN_deq && RDY_deq;

  // Exactly one continuous driver per monitor.
  assign match_count = dut_count == rc;
  assign match_ready = (RDY_enq == ref_not_full) &&
                       (RDY_deq == ref_valid) &&
                       (not_full == ref_not_full) && (valid == ref_valid);
  assign match_head = !ref_valid || (head == rh);
  assign match_shape = match_count && match_ready;
  assign match_state = match_shape && match_head;

  always @(posedge CLK) begin
    if (!RST_N) begin
      // Data deliberately NOT reset: production data registers have no reset.
      rc <= 0; rr <= 0; wr <= 0;
    end else begin
      // Raw-enable count priority: clear > deq > enq.
      if (EN_clear) rc <= 0;
      else if (EN_deq) rc <= rc - 1'b1;
      else if (EN_enq) rc <= rc + 1'b1;
      // Independent raw pointer updates, not ready-qualified.
      if (EN_clear) rr <= 0;
      else if (EN_deq) rr <= rr == 2 ? 0 : rr + 1'b1;
      if (EN_clear) wr <= 0;
      else if (EN_enq) wr <= wr == 2 ? 0 : wr + 1'b1;
    end
    // Production data writes are independent of reset/clear/dequeue.
    if (EN_enq && wr == 0) rd0 <= value;
    if (EN_enq && wr == 1) rd1 <= value;
    if (EN_enq && wr == 2) rd2 <= value;
  end
endmodule
