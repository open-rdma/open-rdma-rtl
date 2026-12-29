#!/usr/bin/env python3
"""Independently check saved V0 downstream WQE -> M0/M1/M2/M3 evidence."""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "experiments/submission"))
from model_wqe import RequestSpec, dma_chunks


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def workload():
    lengths = (1, 228, 229, 484, 485, 996, 997, 1012, 2048, 4068, 4096, 4097, 8192)
    specs = [RequestSpec(
        request_id=0x100 + i, qpn=i % 4, slot_id=i % 16, debug_seq=i % 16,
        payload_length=n, pmtu=i % 5, start_psn=(0xFFFFF0 + i) & 0xFFFFFF,
        remote_addr=0x200000000000 + i * 0x10000, remote_key=0x30000000 + i,
        local_addr=0x100000000000 + i * 0x10000 + (0x3C0 if i % 2 else 0),
    ) for i, n in enumerate(lengths)]
    requests = []
    for spec in specs:
        for chunk in dma_chunks(spec):
            requests.append({
                "wqeTag": spec.request_id, "chunkSeq": chunk["dma_seq"],
                "physAddr": chunk["physical_addr"], "len": chunk["length"],
                "isFirst": chunk["is_first"], "isLast": chunk["is_last"],
            })
    return specs, requests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    run = args.run_dir.resolve()
    errors = []
    specs, expected = workload()
    digest = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
    sim = run / "sim"
    semantic_path = sim / "v0-downstream-semantic.json"
    events_path = sim / "v0-downstream-events.jsonl"
    if not semantic_path.is_file():
        errors.append("missing downstream semantic evidence")
    else:
        semantic = json.loads(semantic_path.read_text())
        if semantic.get("status") != "PASS":
            errors.append("semantic status is not PASS")
        if semantic.get("wqe_count") != len(specs):
            errors.append("WQE count differs from frozen workload")
        if semantic.get("dma_request_count") != len(expected):
            errors.append("DMA request count differs from frozen workload")
        if semantic.get("dma_requests") != expected:
            errors.append("saved DMA requests differ from independently recomputed WQE model")
        if semantic.get("dma_request_sha256") != digest:
            errors.append("DMA request digest differs from independently recomputed digest")
        if semantic.get("expected_dma_request_sha256") != digest:
            errors.append("recorded expected digest differs from independently recomputed digest")
    if not events_path.is_file():
        errors.append("missing raw DMA event stream")
    else:
        events = [json.loads(line) for line in events_path.read_text().splitlines() if line.strip()]
        if [event.get("seq") for event in events] != list(range(len(expected))):
            errors.append("raw event sequence is not contiguous")
        if [event.get("index") for event in events] != list(range(len(expected))):
            errors.append("raw event occurrence indexes are not contiguous")
        if [event.get("fields") for event in events] != expected:
            errors.append("raw event fields differ from independently recomputed requests")
        if any(event.get("event") != "dma_request" for event in events):
            errors.append("unexpected raw event family")
        if any(not isinstance(event.get("time_ns"), (int, float)) or event["time_ns"] < 0 for event in events):
            errors.append("raw event simulation time is invalid")
    results = sim / "results.xml"
    xml_pass = False
    if results.is_file():
        suites = list(ET.parse(results).getroot().iter("testsuite"))
        xml_pass = bool(suites) and all(
            int(s.attrib.get("tests", "0")) == 1
            and int(s.attrib.get("failures", "0")) == 0
            and int(s.attrib.get("errors", "0")) == 0
            and int(s.attrib.get("skipped", "0")) == 0 for s in suites)
    if not xml_pass:
        errors.append("cocotb XML does not show exactly one clean PASS")
    terminal = (run / "simulation.log").read_text() if (run / "simulation.log").is_file() else ""
    if "TESTS=1 PASS=1 FAIL=0 SKIP=0" not in terminal:
        errors.append("terminal simulation log does not show one PASS")
    top_rtl = run / "rtl/mkE3V0Top.v"
    if not top_rtl.is_file():
        errors.append("missing generated integration-top RTL")
    else:
        rtl = top_rtl.read_text()
        for marker in ("mkE3V0 ", "mkDmaPhaseAIntegration "):
            if marker not in rtl:
                errors.append(f"integration-top RTL does not instantiate {marker.strip()}")
        # BSC inlines M0MessageAdapter into the integration top. The adapter's
        # assertion markers and archived source hash still prove its inclusion;
        # absence of a separate module instance is not itself a failure.
        for marker in ("M0CHAIN_ZERO_MESSAGE_LENGTH", "M0CHAIN_PSN_COUNT_MISMATCH"):
            if marker not in rtl:
                errors.append(f"integration-top RTL lacks inlined adapter marker {marker}")
        for marker in ("E3_V0_FETCH_ORDER", "E3_V0_BAD_MAGIC", "E3_V0_PSN_COUNT"):
            if marker not in (run / "rtl/mkE3V0.v").read_text():
                errors.append(f"assertion marker missing from generated frontend RTL: {marker}")
    manifest_path = run / "manifest.json"
    required_sources = {
        "experiments/implementation/E3/src/E3V0.bsv",
        "experiments/implementation/E3/src/E3V0Top.bsv",
        "experiments/implementation/E3/tests/test_v0_downstream.py",
        "experiments/implementation/E3/tests/test_v0.py",
        "experiments/implementation/E3/tools/run_v0_downstream_sim.py",
        "experiments/submission/model_wqe.py",
        "integrations/tx/src/M0MessageAdapter.bsv",
        "integrations/tx/src/DmaPhaseAIntegration.bsv",
        "integrations/tx/cocotb/m0_chain_bfm.py",
        "integrations/tx/cocotb/m0_chain_model.py",
        "shared/python/openrdma_flow_tb/tx/model/dma_phasea.py",
        "shared/python/openrdma_flow_tb/tx/model/m2.py",
        "shared/python/openrdma_flow_tb/tx/model/m3.py",
    }
    if not manifest_path.is_file():
        errors.append("missing manifest")
    else:
        manifest = json.loads(manifest_path.read_text())
        if manifest.get("status") != "PASS":
            errors.append("manifest status is not PASS")
        if manifest.get("classification") != "V0_DOWNSTREAM_M0_M3_DIFFERENTIAL_PASS_ONLY":
            errors.append("manifest classification is not downstream-only PASS")
        recorded = {item["path"] for item in manifest.get("source_files", [])}
        for source in sorted(required_sources - recorded):
            errors.append(f"source not recorded: {source}")
        for item in manifest.get("source_files", []):
            source = ROOT / item["path"]
            snapshot = run / item.get("snapshot", "")
            if not source.is_file() or sha(source) != item["sha256"]:
                errors.append(f"current source hash mismatch: {item['path']}")
            if not snapshot.is_file() or sha(snapshot) != item["sha256"]:
                errors.append(f"archived source hash mismatch: {item['path']}")
    result = {
        "status": "FAIL" if errors else "PASS",
        "scope": "V0 WQE frontend and unchanged M0MessageAdapter/M1/M2/M3 downstream differential evidence",
        "run_dir": str(run), "wqe_count": len(specs), "dma_request_count": len(expected),
        "dma_request_sha256": digest, "errors": errors,
        "not_claimed": ["cycle equivalence", "compact QP-reservation equivalence",
                        "control or payload SHA-256 verification", "formal proof",
                        "QPF/Fitter/timing", "board signoff"],
    }
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    print(text, end="")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
