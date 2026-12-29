#!/usr/bin/env python3
"""Independently check saved QP/M3 scan data, XML, controls and sealed artifacts."""
from __future__ import annotations
import argparse
import hashlib
import json
import random
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from functional_evidence import check_integrity

ROOT=Path(__file__).resolve().parents[4]


def check_positive(path, expected, errors):
    suites=list(ET.parse(path).getroot().iter("testsuite"))
    count=sum(int(s.attrib.get("tests", "0")) for s in suites)
    if count!=expected: errors.append(f"expected {expected} positive tests, found {count}")
    if any(int(s.attrib.get(k,"0")) for s in suites for k in ("failures","errors","skipped")):
        errors.append("positive suite contains failure/error/skip")
    return count


def check_qp(run, manifest, errors):
    n=manifest["qp_count"]; sem=json.loads((run/"sim/semantic.json").read_text())
    rng=random.Random(manifest["seed"])
    lengths=[1,31,96,228,244,484,500,511,512,1012,1500,2048,4095,4096,4097,8192]
    expected_workload=[{"qpn":rng.randrange(n),"slot_id":0,"length":length,"debug_seq":i&15} for i,length in enumerate(lengths)]
    expected_workload += [{"qpn":rng.randrange(n),"slot_id":0,"length":rng.randrange(1,8193),"debug_seq":(i+16)&15} for i in range(24)]
    if sem.get("workload")!=expected_workload: errors.append("QP workload differs from frozen seeded definition")
    if {s["qpn"] for s in expected_workload}!=set(range(n)): errors.append("legal QPN coverage incomplete")
    expected=[]
    for request_id,s in enumerate(expected_workload):
        for offset in range(0,s["length"],1024):
            length=min(1024,s["length"]-offset)
            expected.append({"wqeTag":request_id,"chunkSeq":offset//1024,"physAddr":0x8000000000+offset,
                             "len":length,"messageOffset":offset,"isFirst":int(offset==0),"isLast":int(offset+length==s["length"])})
    actual=[{k:v for k,v in r.items() if k!="tag"} for r in sem["requests"]]
    if actual!=expected: errors.append("saved DMA stream differs from independent workload reconstruction")
    digest=hashlib.sha256(json.dumps(sem["requests"],sort_keys=True).encode()).hexdigest()
    if sem.get("request_sha256")!=digest or manifest.get("request_sha256")!=digest:
        errors.append("semantic digest mismatch")
    events=[json.loads(line) for line in (run/"sim/events.jsonl").read_text().splitlines() if line.strip()]
    if [e["fields"] for e in events]!=sem["requests"]: errors.append("event stream differs from semantic DMA observations")
    return {"messages":len(expected_workload),"dma_requests":len(expected),"qpn_coverage":sorted({s["qpn"] for s in expected_workload})}


def check_m3(run, manifest, errors):
    for relative,expected_hash in manifest["provenance"].items():
        if relative.startswith("shared/python/openrdma_flow_tb/tx/"):
            path=ROOT/relative
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected_hash:
                errors.append(f"current independent model differs from frozen run input: {relative}")
    sys.path.insert(0,str(ROOT/"shared/python"))
    from openrdma_flow_tb.tx.model.m2 import PacketDescriptor
    from openrdma_flow_tb.tx.model.m3 import MacIpConfig, expected_frame
    obs=json.loads((run/"sim/m3-observations.json").read_text())
    cap=json.loads((run/"sim/m3-capacity.json").read_text()); depth=manifest["channel_depth"]
    if obs.get("status")!="PASS" or len(obs["packets"])!=48: errors.append("48-frame M3 workload missing")
    if cap.get("status")!="PASS" or cap.get("depth")!=depth or cap.get("committed_before_drain")!=depth or cap.get("blocked_cycles")!=100:
        errors.append("M3 capacity ledger does not match real channel depth")
    if len(cap.get("packets",[]))!=depth+1: errors.append("M3 capacity frame count mismatch")
    from openrdma_flow_tb.tx.bfm.m2 import payload_bytes
    rng=random.Random(manifest["seed"])
    lengths=[1,10,11,26,27,31,32,33,127,128,129,4068]+[rng.randrange(1,4069) for _ in range(28)]+[130+i for i in range(8)]
    expected_inputs=[(i,length) for i,length in enumerate(lengths)]+[(100+i,129+i) for i in range(depth+1)]
    cfg=MacIpConfig(**obs["config"])
    for row,(index,length) in zip(obs["packets"]+cap["packets"],expected_inputs):
        desc_fields=row["descriptor"]
        if (desc_fields["requestId"]!=0x100+index or desc_fields["psn"]!=(0xFFFFF0+index)&0xFFFFFF
                or desc_fields["qpn"]!=0x010203 or desc_fields["payloadLength"]!=length
                or row["payload_hex"]!=payload_bytes(length,seed=manifest["seed"]+index).hex()):
            errors.append("M3 input ledger differs from independently reconstructed seeded workload")
        desc=PacketDescriptor(**row["descriptor"]); payload=bytes.fromhex(row["payload_hex"])
        expected=expected_frame(desc,payload,cfg)
        if expected.data.hex()!=row["frame_hex"]: errors.append("M3 frame bytes differ from independent production model")
        if row["frame_identity"]!={"request_id":expected.request_id,"psn":expected.psn,"qpn":expected.qpn}:
            errors.append("M3 frame identity mismatch")
    expected_channels=[0]*40+[(i+1)%4 for i in range(8)]
    if [r["channel"] for r in obs["packets"]]!=expected_channels: errors.append("M3 channel assignment mismatch")
    return {"byte_exact_frames":48+depth+1,"capacity":depth,"blocked_cycles":100}


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("--run-dir",type=Path,required=True)
    p.add_argument("--kind",choices=("qp","m3depth"),required=True); p.add_argument("--output",type=Path); a=p.parse_args()
    run=a.run_dir.resolve(); m=json.loads((run/"manifest.json").read_text()); errors=[]
    value=m.get("qp_count" if a.kind=="qp" else "channel_depth")
    if value not in (1,2,4): errors.append("illegal variant value")
    if m.get("status")!="PASS": errors.append("manifest not PASS")
    count=check_positive(run/"sim/results.xml",1 if a.kind=="qp" else 2,errors)
    neg=list(ET.parse(run/"sim/results-negative.json").getroot().iter("testsuite"))
    marker="M0_DOORBELL_INVALID_ADDRESS" if a.kind=="qp" else "M3 first descriptor is malformed"
    log=(run/"negative-control.log").read_text()
    if len(neg)!=1 or int(neg[0].attrib.get("failures","0"))!=1 or marker not in log:
        errors.append("negative control did not fail with exact expected assertion")
    if a.kind=="qp":
        for case in ["lower_address"]+(["config"] if value<4 else []):
            negative=list(ET.parse(run/f"sim/results-negative-{case}.json").getroot().iter("testsuite"))
            marker="TX MVP QPN out of range" if case=="config" else "M0_DOORBELL_INVALID_ADDRESS"
            if len(negative)!=1 or int(negative[0].attrib.get("failures","0"))!=1 or marker not in (run/f"negative-{case}.log").read_text():
                errors.append(f"negative control did not fail as expected: {case}")
    check_integrity(run,m,errors)
    details=check_qp(run,m,errors) if a.kind=="qp" else check_m3(run,m,errors)
    result={"run_dir":str(run),"kind":a.kind,"value":value,"status":"PASS" if not errors else "FAIL",
            "positive_tests":count,"errors":errors,**details,
            "scope":"Bounded functional/capacity/negative evidence; timing NOT_RUN"}
    text=json.dumps(result,indent=2,sort_keys=True)+"\n"
    if a.output: a.output.write_text(text)
    print(text,end="")
    if errors: raise SystemExit(1)


if __name__=="__main__": main()
