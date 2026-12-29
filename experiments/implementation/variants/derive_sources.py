#!/usr/bin/env python3
"""Elaborate literal V2/V3 source trees from production M0 without editing it.

V2: one outstanding query at each Slot/MR/PGT lookup, shallow elastic FIFOs,
     production direct registered table read.
V3: four outstanding queries, deeper elastic FIFOs, and two additional
     registered full-response snapshot stages after each indexed table read.
The production decoder, packet-count divider, request/response fields, checks,
M0MessageAdapter and M1/M2/M3 remain unchanged.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PRODUCTION = ROOT / "m0_doorbell_analysis/src"
SOURCES = ["TxMvpTypes.bsv", "TxPacketCountPipeline.bsv", "DoorbellIngress.bsv", "TxMvp.bsv", "TxTables.bsv"]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def derive(variant: str) -> dict[str, str]:
    query, pipeline, stages = (1, 2, 0) if variant == "v2" else (4, 4, 2)
    result: dict[str, str] = {}
    for name in SOURCES:
        text = (PRODUCTION / name).read_text()
        if name == "TxMvp.bsv":
            # Only the three frontend modules; leave the physical DMA splitter intact.
            end = text.index("interface PhysicalDmaBurstSplitterIfc")
            front, back = text[:end], text[end:]
            for typename, queue, depth in [
                ("DecodedGdrpSubmission", "submissionQ", pipeline),
                ("DecodedGdrpSubmission", "pendingQ", query),
                ("TxWorkRequest", "workQ", pipeline),
                ("SlotQueryReq", "slotReqQ", query),
                ("SlotQueryResp", "slotRespQ", query),
                ("Bool", "profileQ", query),
                ("TxWorkRequest", "pendingMrQ", query),
                ("MrAdmittedRequest", "pendingQpQ", pipeline),
                ("ParsedTxRequest", "parsedQ", pipeline),
                ("MrQueryReq", "mrReqQ", query),
                ("MrQueryResp", "mrRespQ", query),
                ("QpReserveReq", "qpReqQ", query),
                ("QpReserveResp", "qpRespQ", query),
                ("PendingPgtFragment", "pendingQ", query),
                ("TranslatedPageFragment", "pageQ", pipeline),
                ("PgtQueryReq", "pgtReqQ", query),
                ("PgtQueryResp", "pgtRespQ", query),
            ]:
                import re
                escaped_type = re.escape(typename)
                front, count = re.subn(rf"FIFOF#\({escaped_type}\) {queue} <- mkSizedFIFOF\(\d+\);",
                                       rf"FIFOF#({typename}) {queue} <- mkSizedFIFOF({depth});", front)
                if not count:
                    raise RuntimeError(f"Expected {queue} in {name}")
            text = front + back
        elif name == "TxTables.bsv":
            for typ, req, resp in [("Slot", "SlotQueryReq", "SlotQueryResp"),
                                   ("Mr", "MrQueryReq", "MrQueryResp"),
                                   ("Pgt", "PgtQueryReq", "PgtQueryResp")]:
                text = text.replace(f"FIFOF#({req}) queryReqQ <- mkSizedFIFOF(2);", f"FIFOF#({req}) queryReqQ <- mkSizedFIFOF({query});")
                text = text.replace(f"FIFOF#({resp}) queryRespQ <- mkSizedFIFOF(2);", f"FIFOF#({resp}) queryRespQ <- mkSizedFIFOF({query});")
            text = text.replace("FIFOF#(QpReserveReq) reserveReqQ <- mkSizedFIFOF(2);", f"FIFOF#(QpReserveReq) reserveReqQ <- mkSizedFIFOF({query});")
            text = text.replace("FIFOF#(QpReserveResp) reserveRespQ <- mkSizedFIFOF(2);", f"FIFOF#(QpReserveResp) reserveRespQ <- mkSizedFIFOF({query});")
            if stages:
                for typ, marker, entry in [("Slot", "slotId", "entries[index]"),
                                           ("Mr", "localLkey", "entries[physicalIndex]"),
                                           ("Pgt", "pteIndex", "entries[index]")]:
                    resp = {"Slot": "SlotQueryResp", "Mr": "MrQueryResp", "Pgt": "PgtQueryResp"}[typ]
                    pending = f"ReadPending{resp}"
                    text = text.replace(f"interface {typ}TableIfc;", f"typedef struct {{\n    {resp} response;\n}} {pending} deriving(Bits, Eq, FShow);\n\ninterface {typ}TableIfc;")
                    old = (f"        queryRespQ.enq({resp} {{\n"
                           f"            {marker}: req.{marker},\n"
                           f"            entry: {entry}\n"
                           f"        }});")
                    new = (f"        snapshotQ.enq({pending} {{ response: {resp} {{\n"
                           f"            {marker}: req.{marker}, entry: {entry}\n"
                           f"        }} }});")
                    if old not in text:
                        raise RuntimeError(f"Expected {typ} lookup not found")
                    text = text.replace(old, new)
                    declaration = ("    // V3: two explicit registered full-response snapshots follow the\n"
                                   "    // production indexed read. They carry the complete response, not a tag.\n"
                                   f"    FIFOF#({pending}) snapshotQ <- mkSizedFIFOF({query});\n"
                                   f"    FIFOF#({pending}) snapshotStage1 <- mkSizedFIFOF({query});\n"
                                   f"    FIFOF#({pending}) snapshotStage2 <- mkSizedFIFOF({query});\n"
                                   "    rule registerSnapshot1;\n"
                                   "        snapshotStage1.enq(snapshotQ.first);\n"
                                   "        snapshotQ.deq;\n"
                                   "    endrule\n"
                                   "    rule registerSnapshot2;\n"
                                   "        snapshotStage2.enq(snapshotStage1.first);\n"
                                   "        snapshotStage1.deq;\n"
                                   "    endrule\n"
                                   "    rule emitRegisteredSnapshot;\n"
                                   "        queryRespQ.enq(snapshotStage2.first.response);\n"
                                   "        snapshotStage2.deq;\n"
                                   "    endrule\n\n")
                    marker = "    // Control-plane configuration service: request and commit response."
                    pos = text.index(marker, text.index(f"module mk{typ}Table"))
                    text = text[:pos] + declaration + text[pos:]
        text = text.replace("// Renamed from `package TxTypes`", f"// E3 {variant.upper()} experiment-local derivation; generated by derive_sources.py.\n// Renamed from `package TxTypes`")
        result[name] = text
    top = (ROOT / "integrations/tx/src/TxTop.bsv").read_text()
    top = top.replace("module mkTxTop(TxTop);", f"module mkE3{variant.upper()}Top(TxTop);")
    top = f"// E3 {variant.upper()}: production TxTop with only M0 source-tree substitution.\n" + top
    result[f"E3{variant.upper()}Top.bsv"] = top
    return result


def main() -> None:
    manifest = {"generator": Path(__file__).name, "generator_sha256": sha(Path(__file__)),
                "production_sha256": {n: sha(PRODUCTION / n) for n in SOURCES},
                "production_TxTop_sha256": sha(ROOT / "integrations/tx/src/TxTop.bsv"), "variants": {}}
    for variant in ["v2", "v3"]:
        directory = HERE / variant / "src"
        directory.mkdir(parents=True, exist_ok=True)
        files = derive(variant)
        for name, text in files.items():
            (directory / name).write_text(text)
        manifest["variants"][variant] = {
            "query_depth": 1 if variant == "v2" else 4,
            "pipeline_fifo_depth": 2 if variant == "v2" else 4,
            "registered_table_snapshot_stages": 0 if variant == "v2" else 2,
            "source_sha256": {n: sha(directory / n) for n in sorted(files)},
        }
    (HERE / "provenance.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
