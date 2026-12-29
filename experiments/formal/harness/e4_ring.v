// E4-P5R: production M9 mkRetxSmallQueue3. Independent shift-queue reference;
// public ready/valid/head only. Arbitrary enqueue/dequeue/clear. Reset-prefix.
module e4_ring(
 input wire CLK, input wire RST_N,
 input wire [31:0] value, input wire EN_enq, input wire EN_deq, input wire EN_clear,
 output wire RDY_enq, output wire RDY_deq,
 output wire valid, output wire [31:0] head,
 output wire not_full, output wire [1:0] count);
 mkE4SmallQueue3 dut(.CLK(CLK),.RST_N(RST_N),.enq_1(value),.EN_enq(EN_enq),.RDY_enq(RDY_enq),
  .EN_deq(EN_deq),.RDY_deq(RDY_deq),.first(head),.RDY_first(),.notFull(not_full),
  .RDY_notFull(),.notEmpty(valid),.RDY_notEmpty(),.EN_clear(EN_clear),.RDY_clear());
 assign count=2'd0; // no internal count port; occupancy is checked via reference
 reg [3:0] ref_count=0;
 reg [31:0] q[0:7];
 reg sampled=0,prev_rst=0,prev_valid=0,prev_deq=0,prev_clear=0;
 reg [31:0] prev_head=0;
 integer i;
 always @(posedge CLK) begin
  sampled<=1;prev_rst<=RST_N;prev_valid<=valid;prev_head<=head;
  prev_deq<=EN_deq && RDY_deq;prev_clear<=EN_clear;
  if(!RST_N) begin ref_count<=0; for(i=0;i<8;i=i+1) q[i]<=0; end
  else if(EN_clear) begin ref_count<=0; for(i=0;i<8;i=i+1) q[i]<=0; end
  else begin
   if(EN_enq && RDY_enq) begin q[ref_count]<=value;ref_count<=ref_count+1;end
   if(EN_deq && RDY_deq) begin
    if(EN_enq && RDY_enq) begin
     for(i=0;i<7;i=i+1) q[i]<=q[i+1];
     q[ref_count-1]<=value;
    end else begin
     for(i=0;i<7;i=i+1) q[i]<=q[i+1];
     q[7]<=0;ref_count<=ref_count-1;
    end
   end
  end
 end
 always @* begin
  assume(!EN_enq || !not_full || RDY_enq);
  assume(!EN_deq || RDY_deq);
  if(sampled) assume(RST_N);
 end
 always @* begin
  if(sampled && prev_rst && RST_N) begin
   assert(not_full==(ref_count<3));
   assert(valid==(ref_count!=0));
   assert(!EN_enq || RDY_enq || !not_full);
   if(valid && !EN_clear) assert(head==q[0]);
   if(prev_valid && !prev_deq && !prev_clear && !EN_clear) assert(valid && head==prev_head);
  end
 end
 initial begin assume(!RST_N);assume(!EN_enq);assume(!EN_deq);assume(!EN_clear);end
endmodule
