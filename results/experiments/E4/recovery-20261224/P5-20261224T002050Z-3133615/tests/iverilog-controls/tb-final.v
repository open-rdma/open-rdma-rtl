`timescale 1ns/1ps
module tb;
 reg CLK=0,RST_N=1,EN_enq=1,EN_deq=1,EN_clear=1;
 reg [31:0] value=32'h12345678;
 wire RDY_enq,RDY_deq,valid,not_full,match_count,match_ready,match_head,match_state;
 wire [31:0] head,count,ref_count_export,dbg_count,ref_head_export;
 e4_p5_ring dut(.*);
 initial begin
  #1; RST_N=0; EN_enq=0; EN_deq=0; EN_clear=0; #1; CLK=1; #1;
  $display("RESET count=%0d ref=%0d ready=%b/%b valid=%b nf=%b head=%h match=%b%b%b",count,ref_count_export,RDY_enq,RDY_deq,valid,not_full,head,match_count,match_ready,match_head);
  CLK=0; #1; RST_N=1; EN_enq=1; EN_deq=1; EN_clear=1; #1; CLK=1; #1;
  $display("ACTIVE count=%0d ref=%0d ready=%b/%b valid=%b nf=%b head=%h match=%b%b%b state=%b",count,ref_count_export,RDY_enq,RDY_deq,valid,not_full,head,match_count,match_ready,match_head,match_state);
  CLK=0; #1; EN_enq=0; EN_deq=0; EN_clear=0; #1; CLK=1; #1;
  $display("HOLD count=%0d ref=%0d ready=%b/%b valid=%b nf=%b head=%h match=%b%b%b state=%b",count,ref_count_export,RDY_enq,RDY_deq,valid,not_full,head,match_count,match_ready,match_head,match_state);
  $finish;
 end
endmodule
