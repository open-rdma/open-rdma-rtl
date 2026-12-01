package TestRxErrorArbiter;
import RxTop::*;

(* synthesize *)
module mkTestRxErrorArbiter(Empty);
    Reg#(Bit#(11)) ready <- mkReg(0);
    Reg#(Bit#(4)) cursor <- mkReg(0);
    Reg#(Bit#(16)) checked <- mkReg(0);

    rule checkGrant;
        Bit#(11) priorityMask = cursor == 0 ? '1 : ('1 << cursor);
        let actual = rxErrorGrant(ready, priorityMask);
        Bit#(11) expected = 0;
        Bool found = False;
        for (Integer offset = 0; offset < 11; offset = offset + 1) begin
            Bit#(5) wide = zeroExtend(cursor) + fromInteger(offset);
            if (wide >= 11) wide = wide - 11;
            Bit#(4) index = truncate(wide);
            if (!found && ready[index] == 1) begin
                expected[index] = 1;
                found = True;
            end
        end
        if (actual != expected) begin
            $display("FAIL: ready=%h cursor=%d expected=%h actual=%h", ready, cursor, expected, actual);
            $finish(1);
        end
        checked <= checked + 1;
        if (cursor == 10) begin
            cursor <= 0;
            ready <= ready + 1;
            if (ready == '1) begin
                if (checked != 22527) begin
                    $display("FAIL: incomplete exhaustive arbitration test");
                    $finish(1);
                end
                $display("PASS: 22528 error arbitration combinations checked");
                $finish(0);
            end
        end
        else cursor <= cursor + 1;
    endrule
endmodule
endpackage
