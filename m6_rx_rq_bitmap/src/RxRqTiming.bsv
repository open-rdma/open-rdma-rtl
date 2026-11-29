package RxRqTiming;
import TxTypes::*;

// 两拍宽地址运算：第一拍并行计算低字与高字，第二拍只传播一次 carry/borrow。
typedef struct {
    Bit#(33) low;
    Bit#(34) high;
} RxRqWideParts deriving(Bits, Eq, FShow);

function RxRqWideParts rxRqAddParts(Bit#(66) a, Bit#(66) b);
    return RxRqWideParts {
        low: zeroExtend(a[31:0]) + zeroExtend(b[31:0]),
        high: a[65:32] + b[65:32]
    };
endfunction

function Bit#(66) rxRqFinishAdd(RxRqWideParts parts);
    Bit#(34) high = parts.high + zeroExtend(parts.low[32]);
    return {high, parts.low[31:0]};
endfunction

function RxRqWideParts rxRqSubParts(Bit#(66) a, Bit#(66) b);
    return RxRqWideParts {
        low: zeroExtend(a[31:0]) - zeroExtend(b[31:0]),
        high: a[65:32] - b[65:32]
    };
endfunction

function Bit#(66) rxRqFinishSub(RxRqWideParts parts);
    Bit#(34) high = parts.high - zeroExtend(parts.low[32]);
    return {high, parts.low[31:0]};
endfunction

function Bit#(3) rxRqRun4(Bit#(4) bits);
    if (bits[0] == 0) return 0;
    else if (bits[1] == 0) return 1;
    else if (bits[2] == 0) return 2;
    else if (bits[3] == 0) return 3;
    else return 4;
endfunction

// 先并行编码四个 nibble，结果保留 5 bit，以表示全 1 时的 16。
function Bit#(5) rxRqRunLength(Bit#(16) bits);
    let a = rxRqRun4(bits[3:0]);
    let b = rxRqRun4(bits[7:4]);
    let c = rxRqRun4(bits[11:8]);
    let d = rxRqRun4(bits[15:12]);
    if (a != 4) return zeroExtend(a);
    else if (b != 4) return 4 + zeroExtend(b);
    else if (c != 4) return 8 + zeroExtend(c);
    else return 12 + zeroExtend(d);
endfunction

function Bit#(5) rxRqPopcount(Bit#(16) bits);
    Bit#(2) a0 = zeroExtend(bits[0]) + zeroExtend(bits[1]);
    Bit#(2) a1 = zeroExtend(bits[2]) + zeroExtend(bits[3]);
    Bit#(2) a2 = zeroExtend(bits[4]) + zeroExtend(bits[5]);
    Bit#(2) a3 = zeroExtend(bits[6]) + zeroExtend(bits[7]);
    Bit#(2) a4 = zeroExtend(bits[8]) + zeroExtend(bits[9]);
    Bit#(2) a5 = zeroExtend(bits[10]) + zeroExtend(bits[11]);
    Bit#(2) a6 = zeroExtend(bits[12]) + zeroExtend(bits[13]);
    Bit#(2) a7 = zeroExtend(bits[14]) + zeroExtend(bits[15]);
    Bit#(3) b0 = zeroExtend(a0) + zeroExtend(a1);
    Bit#(3) b1 = zeroExtend(a2) + zeroExtend(a3);
    Bit#(3) b2 = zeroExtend(a4) + zeroExtend(a5);
    Bit#(3) b3 = zeroExtend(a6) + zeroExtend(a7);
    Bit#(4) c0 = zeroExtend(b0) + zeroExtend(b1);
    Bit#(4) c1 = zeroExtend(b2) + zeroExtend(b3);
    return zeroExtend(c0) + zeroExtend(c1);
endfunction

function Bit#(38) rxRqScaledIndex(TxPsn index, TxPmtuCode pmtu);
    Bit#(38) wide = zeroExtend(index);
    case (pmtu)
        0: return wide << 8;
        1: return wide << 9;
        2: return wide << 10;
        3: return wide << 11;
        4: return wide << 12;
        // 保留原 13-bit payload helper 对非法 code 的模运算，最终仍由 access 拒绝。
        default: return wide << 13;
    endcase
endfunction
endpackage
