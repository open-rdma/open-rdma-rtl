package TestRxOrderedPsnCompare;
import CommonTypes::*;
import TxTypes::*;
import RxTypes::*;
import RxOrderedQueueManager::*;

function TxPsn boundary(Bit#(5) index);
    case (index)
        0: return 24'h000000;
        1: return 24'h000001;
        2: return 24'h0000ff;
        3: return 24'h000100;
        4: return 24'h000101;
        5: return 24'h007fff;
        6: return 24'h008000;
        7: return 24'h00ffff;
        8: return 24'h010000;
        9: return 24'h010001;
        10: return 24'h7ffffe;
        11: return 24'h7fffff;
        12: return 24'h800000;
        13: return 24'h800001;
        14: return 24'hfffffe;
        15: return 24'hffffff;
        default: return {index, 19'h55555};
    endcase
endfunction

(* synthesize *)
module mkTestRxOrderedPsnCompare(Empty);
    Reg#(Bit#(24)) a <- mkReg(24'hace001);
    Reg#(Bit#(24)) b <- mkReg(24'h123457);
    Reg#(Bit#(21)) count <- mkReg(0);
    rule check;
        TxPsn watermark = count < 1024 ? boundary(count[9:5]) : a;
        TxPsn barrier = count < 1024 ? boundary(count[4:0]) : b;
        if (rxOrderedPsnAtOrAfter(watermark, barrier) != rxPsnAtOrAfter(watermark, barrier)) begin
            $display("FAIL: PSN comparison watermark=%h barrier=%h", watermark, barrier);
            $finish(1);
        end
        a <= {a[22:0], a[23] ^ a[22] ^ a[21] ^ a[16]};
        b <= {b[0] ^ b[1] ^ b[2] ^ b[7], b[23:1]};
        count <= count + 1;
        if (count == 1049599) begin
            $display("PASS: 1049600 PSN comparison pairs checked");
            $finish(0);
        end
    endrule
endmodule
endpackage
