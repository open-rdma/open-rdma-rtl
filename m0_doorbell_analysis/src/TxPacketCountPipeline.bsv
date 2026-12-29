package TxPacketCountPipeline;
import Assert::*;
import CommonTypes::*;
import FIFOF::*;
import Vector::*;
import TxMvpTypes::*;

typedef struct {
    TxQpn qpn;
    Bit#(3) pmtu;
    TxLength len;
    Bool mrcProfile;
} QpCountReq deriving(Bits, Eq, FShow);

typedef struct {
    TxQpn qpn;
    Bit#(3) pmtu;
    TxPsnCount count;
} QpCountResp deriving(Bits, Eq, FShow);

typedef struct {
    TxQpn qpn;
    Bit#(3) pmtu;
    Bool zeroLength;
    Bool mrcProfile;
    Bit#(11) divisor;
    Bit#(24) dividend;
    Bit#(24) quotient;
    Bit#(11) remainder;
} CountStage deriving(Bits, Eq, FShow);

function CountStage divideBit(CountStage s);
    Bit#(12) candidate = {s.remainder, s.dividend[23]};
    Bit#(13) difference = zeroExtend(candidate) - zeroExtend(s.divisor);
    Bool fits = difference[12] == 0;
    s.remainder = fits ? truncate(difference) : truncate(candidate);
    s.quotient = {s.quotient[22:0], pack(fits)};
    s.dividend = s.dividend << 1;
    return s;
endfunction

// All continuation budgets are 4*d. floor((len+15)/(4*d)) equals
// floor(((len+15)>>2)/d). One restoring-division bit per registered stage
// removes the long combinational divider without reducing steady-state rate.
module mkQpPacketCountPipeline(ServerP#(QpCountReq, QpCountResp));
    FIFOF#(QpCountReq) requests <- mkFIFOF;
    Vector#(25, FIFOF#(CountStage)) stages <- replicateM(mkFIFOF);
    FIFOF#(QpCountResp) responses <- mkFIFOF;
    rule start;
        let req = requests.first;
        Bit#(26) numerator = req.mrcProfile ?
            (req.len == 0 ? 0 : zeroExtend(req.len - 1)) :
            (zeroExtend(req.len) + 15);
        Bit#(11) divisor = req.mrcProfile ? 64 : 2045;
        case (req.pmtu)
            0: divisor = req.mrcProfile ? 64 : 61;
            1: divisor = req.mrcProfile ? 128 : 125;
            2: divisor = req.mrcProfile ? 256 : 253;
            3: divisor = req.mrcProfile ? 512 : 509;
            4: divisor = req.mrcProfile ? 1024 : 1021;
        endcase
        stages[0].enq(CountStage {
            qpn: req.qpn, pmtu: req.pmtu, zeroLength: req.len == 0,
            mrcProfile: req.mrcProfile,
            divisor: divisor, dividend: truncate(numerator >> 2),
            quotient: 0, remainder: 0
        });
        requests.deq;
    endrule
    for (Integer i = 0; i < 24; i = i + 1) begin
        rule divide;
            stages[i + 1].enq(divideBit(stages[i].first));
            stages[i].deq;
        endrule
    end
    rule finish;
        let s = stages[24].first;
        TxPsnCount count = s.zeroLength ? 0 : 18'd1 + truncate(s.quotient);
        responses.enq(QpCountResp { qpn: s.qpn, pmtu: s.pmtu, count: count });
        stages[24].deq;
    endrule
    interface request = toPipeIn(requests);
    interface response = toPipeOut(responses);
endmodule
endpackage
