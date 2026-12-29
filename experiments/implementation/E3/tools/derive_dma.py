#!/usr/bin/env python3
"""Derive real M1 transaction-capacity variants, preserving the production tag ABI.

Only transaction capacity changes: N scheduler generations/free slots, N reorder
contexts/buffers, issue-order FIFO and rule bounds. The independent eight-message
CAM/tracker and M2 stay fixed. Tags retain 3 slot bits + 13 generation bits, so
small N cannot reinterpret generation bits as slot bits. Cursors wrap modulo N.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
PRODUCTION = ROOT / "m1_dma_engine/src"
OUT = Path(__file__).resolve().parent / "dma"


def replace(text, old, new, count=1):
    if text.count(old) != count:
        raise RuntimeError(f"Expected {count} occurrences: {old!r}; found {text.count(old)}")
    return text.replace(old, new)


def derive(n):
    if n not in (1, 2, 4, 8):
        raise ValueError(n)
    # DmaSlot is also used by the independent eight-message normalizer CAM.
    # Keep that ABI/helper unchanged and define a transaction-only allocator.
    types = (PRODUCTION / "DmaTypes.bsv").read_text()
    engine = (PRODUCTION / "DmaEngine.bsv").read_text()
    allocator = f"""
function Maybe#(DmaSlot) e3FindTransactionSlot(Bit#({n}) mask, DmaSlot cursor);
    Maybe#(DmaSlot) result = tagged Invalid;
    for (Integer offset = 0; offset < {n}; offset = offset + 1) begin
        DmaSlot index = (cursor + fromInteger(offset)) & 3'd{n-1};
        if (!isValid(result) && mask[index] == 1)
            result = tagged Valid index;
    end
    return result;
endfunction

"""
    engine = replace(engine, "interface DmaOrderedSchedulerIfc;", allocator + "interface DmaOrderedSchedulerIfc;")
    engine = replace(engine, "Reg#(Bit#(8)) freeMask", f"Reg#(Bit#({n})) freeMask")
    engine = replace(engine, "Vector#(8, Reg#(DmaGeneration)) generation", f"Vector#({n}, Reg#(DmaGeneration)) generation")
    engine = replace(engine, "dmaFindFreeSlot(freeMask, allocCursor)", "e3FindTransactionSlot(freeMask, allocCursor)")
    engine = replace(engine, "Bit#(8) nextFreeMask = freeMask;", f"Bit#({n}) nextFreeMask = freeMask;", 2)
    engine = replace(engine, "allocCursor <= slot + 1;", f"allocCursor <= (slot + 1) & 3'd{n-1};")
    engine = replace(engine, 'dynamicAssert(freeMask[slot] == 0, "DMA_ASSERT_RETIRE_FREE_SLOT");',
                     f'dynamicAssert(slot < 4\'d{n}, "DMA_ASSERT_SLOT_RANGE");\n        dynamicAssert(freeMask[slot] == 0, "DMA_ASSERT_RETIRE_FREE_SLOT");')
    engine = replace(engine, "FIFOF#(DmaTag) issueOrderQ <- mkSizedFIFOF(8);", f"FIFOF#(DmaTag) issueOrderQ <- mkSizedFIFOF({n});")
    declarations = [("Bool", "ctxValid"), ("DmaTag", "ctxTag"), ("DmaBurstDescriptor", "ctxBurst"),
                    ("DmaBurstLength", "recvBytes"), ("Bit#(4)", "recvBeatCount"), ("Bool", "recvComplete"),
                    ("DmaBurstLength", "drainBytes"), ("Bit#(4)", "drainBeatCount")]
    for typ, name in declarations:
        engine = replace(engine, f"Vector#(8, Reg#({typ})) {name}", f"Vector#({n}, Reg#({typ})) {name}")
    engine = replace(engine, "Vector#(8, FIFOF#(BufferedCompletion)) beatQ", f"Vector#({n}, FIFOF#(BufferedCompletion)) beatQ")
    for rule in ("installScheduledBurst", "receiveCompletion", "drainMiddleBeat"):
        engine = replace(engine, f"for (Integer i = 0; i < 8; i = i + 1) begin\n        rule {rule}",
                         f"for (Integer i = 0; i < {n}; i = i + 1) begin\n        rule {rule}")
    engine = replace(engine, "Bit#(8) targetMask = 0;\n        for (Integer i = 0; i < 8; i = i + 1)",
                     f"Bit#(8) targetMask = 0;\n        for (Integer i = 0; i < {n}; i = i + 1)")
    engine = replace(engine, 'dynamicAssert(ctxValid[slot], "DMA_ASSERT_UNKNOWN_TAG");',
                     f'dynamicAssert(slot < 4\'d{n}, "DMA_ASSERT_SLOT_RANGE");\n        dynamicAssert(ctxValid[slot], "DMA_ASSERT_UNKNOWN_TAG");')
    # Compare differently sized range constants using zeroExtend, not truncation.
    engine = engine.replace(f"slot < 4'd{n}", f"zeroExtend(slot) < 4'd{n}")
    return {"DmaTypes.bsv": types, "DmaEngine.bsv": f"// E3 transaction capacity {n}; production tag layout preserved.\n" + engine}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outstanding", type=int, nargs="+", choices=(1, 2, 4, 8), required=True)
    a = p.parse_args()
    manifest = {"generator": Path(__file__).name, "generator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "production_sha256": {name: hashlib.sha256((PRODUCTION/name).read_bytes()).hexdigest()
                                      for name in ("DmaTypes.bsv", "DmaEngine.bsv")},
                "held_fixed": ["8-message normalizer CAM/tracker", "M2 message contexts", "3-bit slot/13-bit generation external tag ABI"],
                "variants": {}}
    for n in a.outstanding:
        out = OUT/f"n{n}"/"src"; out.mkdir(parents=True, exist_ok=True)
        files = derive(n)
        for name, text in files.items(): (out/name).write_text(text)
        manifest["variants"][str(n)] = {"outstanding": n, "slot_bits": 3, "generation_bits": 13,
            "source_sha256": {name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()}}
    (OUT/"provenance.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n")
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__": main()
