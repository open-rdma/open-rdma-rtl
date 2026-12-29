module t(input CLK,RST_N,A, output wire q);
always @(posedge CLK) if(RST_N) q<=A;
endmodule
