// E4 P5 bounded safety harness: independent raw-enable reference constrained
// to start empty by the reset-prefix environment. No initial assumptions and
// no forced predicate. Data remains arbitrary, exactly as production mkRegU.
module e4_p5_ring(
  input wire CLK, input wire RST_N,
  input wire [31:0] value,
  input wire EN_enq, input wire EN_deq, input wire EN_clear,
  output wire RDY_enq, output wire RDY_deq,
  output wire valid, output wire [31:0] head,
  output wire not_full, output wire [1:0] count, output wire [1:0] ref_count_export, output wire [1:0] dbg_count, output wire [31:0] ref_head_export,
  output wire match_count, output wire match_ready,
  output wire match_head, output wire match_state);
  mkE4SmallQueue3 dut(
    .CLK(CLK), .RST_N(RST_N), .enq_1(value),
    .EN_enq(EN_enq), .RDY_enq(RDY_enq),
    .EN_deq(EN_deq), .RDY_deq(RDY_deq),
    .first(head), .RDY_first(), .notFull(not_full), .RDY_notFull(),
    .notEmpty(valid), .RDY_notEmpty(), .EN_clear(EN_clear), .RDY_clear(), .dbg_count(dbg_count));

  reg [1:0] ref_count;
  reg [1:0] ref_read_ptr, ref_write_ptr;
  reg [31:0] ref_data0, ref_data1, ref_data2;
  wire enq_fire = EN_enq; // RAW enable, deliberately not ready-qualified.
  wire deq_fire = EN_deq;
  wire ref_valid = ref_count != 0;
  wire ref_not_full = ref_count < 3;
  wire [31:0] ref_head = ref_read_ptr == 0 ? ref_data0 :
                         ref_read_ptr == 1 ? ref_data1 : ref_data2;
  assign count = ref_count;
  assign ref_count_export = dbg_count;

  // Every monitor has exactly one continuous driver.
  assign match_count = ref_count_export == ref_count;
  assign match_ready = (RDY_enq == ref_not_full) &&
                       (RDY_deq == ref_valid) &&
                       (not_full == ref_not_full) && (valid == ref_valid);
  assign match_head = !ref_valid || (head == ref_head);
  assign ref_head_export = ref_head;
  assign match_state = match_count && match_ready && match_head;

  always @(posedge CLK) begin
    if (!RST_N) begin
      // Reset-only reference state; data is intentionally NOT reset.
      ref_count <= 0;
      ref_read_ptr <= 0;
      ref_write_ptr <= 0;
    end else begin
      // Production raw-enable count priority: clear > deq > enq.
      if (EN_clear) ref_count <= 0;
      else if (EN_deq) ref_count <= ref_count - 1'b1;
      else if (EN_enq) ref_count <= ref_count + 1'b1;
      if (EN_clear) ref_read_ptr <= 0;
      else if (EN_deq) ref_read_ptr <= ref_read_ptr == 2 ? 0 : ref_read_ptr + 1'b1;
      if (EN_clear) ref_write_ptr <= 0;
      else if (EN_enq) ref_write_ptr <= ref_write_ptr == 2 ? 0 : ref_write_ptr + 1'b1;
      // Data writes are independent, including during reset, and not qualified.
      if (enq_fire && ref_write_ptr == 0) ref_data0 <= value;
      if (enq_fire && ref_write_ptr == 1) ref_data1 <= value;
      if (enq_fire && ref_write_ptr == 2) ref_data2 <= value;
    end
  end
endmodule
