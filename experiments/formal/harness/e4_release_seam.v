// E4-P6: exact one-row production M9 feedback/release seam extracted from
// BSC-generated mkRetxStateManager. Inputs are arbitrary but independently
// constrained to legal feedback classification. No full manager correctness.
module e4_release_seam_row63(
 input wire cum, input wire sack, input wire match,
 input wire [2:0] old_state, input wire [63:0] lower_matches,
 output wire [2:0] next_state, output wire release_bit);
 wire [63:0] feedbackCumulative=64'd0;
 wire [63:0] feedbackSacked=64'd0;
 wire [63:0] feedbackMatches=64'd0;
 wire [191:0] journalStates=192'd0;
 assign feedbackCumulative[63]=cum;
 assign feedbackSacked[63]=sack;
 assign feedbackMatches[63]=match;
 assign feedbackMatches[62:0]=lower_matches;
 assign journalStates[191:189]=old_state;
 wire [63:0] IF_feedbackMatches_865_BIT_62_877_THEN_IF_feed_ETC___d8245;
 assign IF_feedbackMatches_865_BIT_62_877_THEN_IF_feed_ETC___d8245=64'd0;
 wire [2:0] _theResult_____4__h189702;
 wire [63:0] _theResult_____4_snd__h189703;
 wire [63:0] y__h189206;
 assign _theResult_____4__h189702 =
	     feedbackCumulative[63] ?
	       3'd4 :
	       ((feedbackSacked[63] && journalStates[191:189] == 3'd2) ?
		  3'd3 :
		  journalStates[191:189]) ;
 assign _theResult_____4_snd__h189703 =
	     { journalStates[191:189] == 3'd2 &&
	       (_theResult_____4__h189702 == 3'd3 ||
		_theResult_____4__h189702 == 3'd4),
	       IF_feedbackMatches_865_BIT_62_877_THEN_IF_feed_ETC___d8245[62:0] } ;
 assign y__h189206 =
	     feedbackMatches[63] ?
	       _theResult_____4_snd__h189703 :
	       IF_feedbackMatches_865_BIT_62_877_THEN_IF_feed_ETC___d8245 ;
 assign next_state=_theResult_____4__h189702;
 assign release_bit=y__h189206[63];
 // Independent specification: terminal only by cumulative ACK or SACK of SENT;
 // release only a valid SENT row transitioning to terminal, and match required.
 reg [2:0] expected_state;
 always @* begin
  expected_state=old_state;
  if(cum) expected_state=4;
  else if(sack && old_state==2) expected_state=3;
 end
 always @* begin
  assert(next_state==expected_state);
  assert(release_bit==(match && old_state==2 && (expected_state==3 || expected_state==4)));
  assert(!release_bit || cum || sack);
 end
endmodule
