// E4-P4: production M9 generation-qualified replayHandleHits function.
// The full manager SAT exceeded 140M variables; this isolates the actual lookup
// over arbitrary valid/invalid journal rows and arbitrary 32-bit handles.
// Claim: a row matches iff valid AND its complete replay handle equals the
// probe handle; stale-generation handles must not alias a reused slot.
module e4_replay_lookup(
 input wire [26815:0] rows,
 input wire [31:0] handle,
 output wire [63:0] hits,
 output wire [31:0] slot,
 output wire slot_valid,
 output wire [31:0] generation);
 wire [31:0] probe=handle;
 mkE4ReplayLookup dut(.CLK(1'b0),.RST_N(1'b1),.probe_rows(rows),.probe_handle(probe),.probe(hits),.RDY_probe());
 genvar k;
 generate for(k=0;k<64;k=k+1) begin: check
  always @* assert(hits[k] == (rows[k*419+418] && rows[k*419+276:k*419+245]==handle));
 end endgenerate
 assign slot=probe[5:0];
 assign slot_valid=|hits;
 assign generation=probe[31:6];
endmodule
