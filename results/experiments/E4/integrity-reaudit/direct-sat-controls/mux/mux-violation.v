module t(input CLK,RST_N,EN,A, output wire violation);
reg q;
always @(posedge CLK) if(RST_N) q<=A;
assign violation=q && !A;
endmodule
