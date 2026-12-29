module t(input CLK,RST_N,A, output wire q, output wire violation);
always @(posedge CLK) if(RST_N) q<=A;
assign violation=q && !A;
endmodule
