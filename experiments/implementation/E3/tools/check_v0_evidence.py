#!/usr/bin/env python3
"""Independently check saved V0 frontend differential evidence.

Recomputes the frozen WQE model's expected request sequence and compares it to
saved RTL observations. Does not rerun simulation or claim downstream M0-M3
equivalence, payload-SHA verification, QPF, Fitter, timing, or board signoff.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "experiments/submission"))
from model_wqe import RequestSpec, dma_chunks  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected_requests() -> list[dict]:
    specs = [
        RequestSpec(
            request_id=0x100 + i, qpn=i % 4, slot_id=i % 16, debug_seq=i % 16,
            payload_length=n, pmtu=2, start_psn=(0xFFFFF0 + i) & 0xFFFFFF,
            remote_addr=0x200000000000 + i * 0x10000,
            remote_key=0x30000000 + i,
            local_addr=0x100000000000 + i * 0x10000 + (0x3C0 if i % 2 else 0),
        )
        for i, n in enumerate((1, 511, 996, 997, 4096, 4097, 8192))
    ]
    return [{
        "requestId": spec.request_id, "qpn": spec.qpn,
        "slotId": spec.slot_id, "debugSeq": spec.debug_seq,
        "pmtu": spec.pmtu, "startPsn": spec.start_psn,
        "psnCount": spec.psn_count, "messageLength": spec.payload_length,
        "mrcProfile": 0, "dmaSeq": chunk["dma_seq"],
        "physicalAddr": chunk["physical_addr"], "remoteAddr": chunk["remote_addr"],
        "len": chunk["length"], "remoteKey": spec.remote_key,
        "isFirst": chunk["is_first"], "isLast": chunk["is_last"],
    } for spec in specs for chunk in dma_chunks(spec)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    run = args.run_dir.resolve()
    sim = run / "sim"
    errors: list[str] = []
    required = [
        sim / "results.xml", sim / "v0-semantic.json", run / "rtl/mkE3V0.v",
        run / "rtl/mkE3V0Harness.v", sim / "test_v0.py", run / "manifest.json",
        run / "bsc-mkE3V0.log", run / "bsc-mkE3V0Harness.log",
        run / "verilator-elaborate.log", run / "simulation.log",
    ]
    for path in required:
        if not path.is_file():
            errors.append(f"missing {path.relative_to(run)}")
    expected = expected_requests()
    semantic_path = sim / "v0-semantic.json"
    if semantic_path.is_file():
        semantic = json.loads(semantic_path.read_text())
        if semantic.get("status") != "PASS":
            errors.append("semantic status is not PASS")
        if semantic.get("requests") != expected:
            errors.append("saved requests differ from independently recomputed WQE model")
        digest = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
        if semantic.get("request_count") != len(expected):
            errors.append("request count differs from expected 21")
        if semantic.get("request_sha256") != digest:
            errors.append("request digest differs from independently recomputed digest")
    results_path = sim / "results.xml"
    if results_path.is_file():
        suites = list(ET.parse(results_path).getroot().iter("testsuite"))
        if not suites:
            errors.append("no testsuite in results.xml")
        for suite in suites:
            if int(suite.attrib.get("failures", "0")) or int(suite.attrib.get("errors", "0")):
                errors.append("cocotb XML records failure/error")
            if int(suite.attrib.get("skipped", "0")):
                errors.append("cocotb XML records a skipped test")
            if int(suite.attrib.get("tests", "0")) != 1:
                errors.append("cocotb XML does not record exactly one test")
    log_path = run / "simulation.log"
    if log_path.is_file():
        log = log_path.read_text()
        if "TESTS=1 PASS=1 FAIL=0 SKIP=0" not in log:
            errors.append("simulation log lacks terminal 1/1 PASS marker")
        if "Dynamic assertion failed" in log:
            errors.append("simulation log contains a dynamic assertion failure")
    rtl_path = run / "rtl/mkE3V0.v"
    if rtl_path.is_file():
        rtl = rtl_path.read_text()
        for marker in ("E3_V0_FETCH_ORDER", "E3_V0_BAD_MAGIC", "E3_V0_PSN_COUNT"):
            if marker not in rtl:
                errors.append(f"assertion marker missing from RTL: {marker}")
    manifest_path = run / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
        if manifest.get("status") != "PASS":
            errors.append("manifest status is not PASS")
        for item in manifest.get("artifacts", []):
            path = run / item["path"]
            if not path.is_file():
                errors.append(f"manifest artifact missing: {item['path']}")
            elif sha256(path) != item["sha256"]:
                errors.append(f"manifest artifact hash mismatch: {item['path']}")
        expected_sources = {
            "experiments/implementation/E3/src/E3V0.bsv",
            "experiments/implementation/E3/src/E3V0Harness.bsv",
            "experiments/implementation/E3/tests/test_v0.py",
            "experiments/implementation/E3/tools/run_v0_sim.py",
            "experiments/implementation/E3/tools/check_v0_evidence.py",
            "experiments/submission/model_wqe.py",
        }
        recorded = {item["path"] for item in manifest.get("source_files", [])}
        for source in sorted(expected_sources - recorded):
            errors.append(f"source not recorded: {source}")
        for item in manifest.get("source_files", []):
            path = ROOT / item["path"]
            snapshot = run / item.get("snapshot", "")
            if not path.is_file():
                errors.append(f"source missing: {item['path']}")
            elif sha256(path) != item["sha256"]:
                errors.append(f"source hash mismatch: {item['path']}")
            if item.get("snapshot") and (not snapshot.is_file() or sha256(snapshot) != item["sha256"]):
                errors.append(f"source snapshot hash mismatch: {item['path']}")
    result = {
        "status": "FAIL" if errors else "PASS",
        "scope": "V0 WQE fetch/decode/split frontend differential evidence only",
        "run_dir": str(run), "request_count": len(expected),
        "request_sha256": hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest(),
        "errors": errors,
        "not_claimed": ["downstream M0-M3 integration equivalence",
                        "control or payload SHA-256 verification", "cycle equivalence",
                        "QPF/Fitter/timing", "board signoff"],
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
