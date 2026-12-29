// Bounded RTL proof of freshly generated mkTestDoorbellDecoder using public
// valid/ready events. Four source entries cover the two depth-2 FIFO stages.
// Packed write: barOffset[143:80], token[79:16], storeBytes[15:8],
// byteEnable[7:0]. Packed output: qpn[87:64], token[63:0].
// Scope: legal QP0..3 writes only; no invalid-input, fairness, or full M0 claim.
module formal_decoder(
    input wire CLK, input wire RST_N,
    input wire [143:0] doorbellPipeIn_enq_value,
    input wire EN_doorbellPipeIn_enq, input wire EN_decodedPipeOut_deq,
    input wire [1:0] stimulus_qpn,
    output wire RDY_doorbellPipeIn_enq, output wire doorbellPipeIn_notFull,
    output wire [87:0] decodedPipeOut_first,
    output wire RDY_decodedPipeOut_deq, output wire decodedPipeOut_notEmpty
);
    mkTestDoorbellDecoder dut(
        .CLK(CLK), .RST_N(RST_N),
        .doorbellPipeIn_enq_value(doorbellPipeIn_enq_value),
        .EN_doorbellPipeIn_enq(EN_doorbellPipeIn_enq),
        .RDY_doorbellPipeIn_enq(RDY_doorbellPipeIn_enq),
        .doorbellPipeIn_notFull(doorbellPipeIn_notFull),
        .decodedPipeOut_first(decodedPipeOut_first),
        .EN_decodedPipeOut_deq(EN_decodedPipeOut_deq),
        .RDY_decodedPipeOut_deq(RDY_decodedPipeOut_deq),
        .decodedPipeOut_notEmpty(decodedPipeOut_notEmpty));

    reg sampled=0, prev_rst=0, prev_valid=0, prev_out_fire=0;
    reg [87:0] prev_first=0;
    always @(posedge CLK) begin
        sampled<=1; prev_rst<=RST_N;
        prev_valid<=decodedPipeOut_notEmpty;
        prev_out_fire<=EN_decodedPipeOut_deq && RDY_decodedPipeOut_deq;
        prev_first<=decodedPipeOut_first;
    end

    // Clocked assumptions are required for property import by Yosys 0.9.
    always @(posedge CLK) begin
        assume(!EN_doorbellPipeIn_enq || RDY_doorbellPipeIn_enq);
        assume(!EN_decodedPipeOut_deq || RDY_decodedPipeOut_deq);
        assume(doorbellPipeIn_enq_value[15:8]==8'd8);
        assume(doorbellPipeIn_enq_value[7:0]==8'hff);
        assume(doorbellPipeIn_enq_value[143:80]==
               64'h1000+{{59{1'b0}},stimulus_qpn,3'b000});
    end

    reg [2:0] pending=0, next_pending;
    reg [143:0] s0=0,s1=0,s2=0,s3=0;
    reg [143:0] n0,n1,n2,n3;
    wire in_fire=EN_doorbellPipeIn_enq && RDY_doorbellPipeIn_enq;
    wire out_fire=EN_decodedPipeOut_deq && RDY_decodedPipeOut_deq;
    wire [143:0] head=s0;
    wire [23:0] expected_qpn={22'd0,(head[143:80]-64'h1000)>>3};
    always @* begin
        n0=s0; n1=s1; n2=s2; n3=s3; next_pending=pending;
        case ({in_fire,out_fire})
            2'b10: begin
                case (pending)
                    0:n0=doorbellPipeIn_enq_value;
                    1:n1=doorbellPipeIn_enq_value;
                    2:n2=doorbellPipeIn_enq_value;
                    3:n3=doorbellPipeIn_enq_value;
                    default:begin end
                endcase
                next_pending=pending+1'b1;
            end
            2'b01: begin n0=s1;n1=s2;n2=s3;next_pending=pending-1'b1;end
            2'b11: begin
                n0=s1;n1=s2;n2=s3;
                case (pending)
                    1:n0=doorbellPipeIn_enq_value;
                    2:n1=doorbellPipeIn_enq_value;
                    3:n2=doorbellPipeIn_enq_value;
                    4:n3=doorbellPipeIn_enq_value;
                    default:begin end
                endcase
            end
            default:begin end
        endcase
    end
    always @(posedge CLK) begin
        if (!RST_N) begin
            pending<=0;s0<=0;s1<=0;s2<=0;s3<=0;
        end else begin
            pending<=next_pending;s0<=n0;s1<=n1;s2<=n2;s3<=n3;
        end
    end

    // Consumer may stall forever; no fairness/liveness is claimed.
    always @(posedge CLK) if (sampled && prev_rst) begin
        assert(pending<=4);
        assert(doorbellPipeIn_notFull==RDY_doorbellPipeIn_enq);
        // Every visible output must correspond to an independently queued input.
        assert(!decodedPipeOut_notEmpty || pending!=0);
        if (decodedPipeOut_notEmpty)
            assert(decodedPipeOut_first=={expected_qpn,head[79:16]});
        assert(!out_fire || pending!=0);
        assert(!out_fire || decodedPipeOut_first=={expected_qpn,head[79:16]});
        if (prev_valid && !prev_out_fire) begin
            assert(decodedPipeOut_notEmpty);
            assert(decodedPipeOut_first==prev_first);
        end
    end
    initial begin assume(!RST_N);assume(!EN_doorbellPipeIn_enq);
        assume(!EN_decodedPipeOut_deq);end
endmodule
