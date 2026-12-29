#!/usr/bin/env python3
"""Fail-closed independent E3 V2/V3 semantic evidence checker.

Reads raw semantic/event artifacts and cocotb XML, recomputes request digests,
requires V2 == V3 for every request field, and verifies source/bundle hashes.
It does not accept a summary file as proof and does not compare cycle timing.
"""
from __future__ import annotations
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[2]
BASE = ROOT / "results/experiments/E3-variants"


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def check_xml(path: Path, expected_pass: bool) -> None:
    require(path.is_file(), f"missing {path}")
    root = ET.parse(path).getroot()
    cases = root.findall(".//testcase")
    require(bool(cases), f"no testcases in {path}")
    failures = root.findall(".//failure") + root.findall(".//error")
    require(bool(failures) != expected_pass, f"unexpected cocotb result in {path}")


def main() -> None:
    errors: list[str] = []
    runs: list[dict] = []
    provenance_path = HERE / "provenance.json"
    provenance = json.loads(provenance_path.read_text())
    try:
        require(provenance["generator_sha256"] == hashlib.sha256((HERE / "derive_sources.py").read_bytes()).hexdigest(), "generator fingerprint mismatch")
        for name, expected in provenance["production_sha256"].items():
            require(hashlib.sha256((ROOT / "m0_doorbell_analysis/src" / name).read_bytes()).hexdigest() == expected, f"production source changed: {name}")
        require(hashlib.sha256((ROOT / "integrations/tx/src/TxTop.bsv").read_bytes()).hexdigest() == provenance["production_TxTop_sha256"], "production TxTop changed")
        for variant in ["v2", "v3"]:
            for name, expected in provenance["variants"][variant]["source_sha256"].items():
                require(hashlib.sha256((HERE / variant / "src" / name).read_bytes()).hexdigest() == expected, f"variant source changed: {variant}/{name}")
            bundle = BASE / "bundles" / variant
            manifest = json.loads((bundle / "manifest.json").read_text())
            for name, expected in manifest["sha256"].items():
                require(hashlib.sha256((bundle / "rtl" / name).read_bytes()).hexdigest() == expected, f"bundle changed: {variant}/{name}")
        for seed in [1, 7]:
            semantic: dict[str, dict] = {}
            for variant in ["v2", "v3"]:
                directory = BASE / f"sim-{variant}-equivalence-seed{seed}"
                data = json.loads((directory / "semantic.json").read_text())
                require(data["seed"] == seed and data["suite"] == "equivalence", f"wrong case metadata: {directory}")
                require(data["request_count"] == len(data["requests"]) and data["request_count"] > 0, f"empty/count mismatch: {directory}")
                require(data["request_sha256"] == digest(data["requests"]), f"request digest mismatch: {directory}")
                events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines() if line.strip()]
                require(len(events) == data["request_count"], f"raw event count mismatch: {directory}")
                require([event["fields"] for event in events] == data["requests"], f"raw event/semantic mismatch: {directory}")
                check_xml(directory / f"results-{variant}-equivalence.xml", True)
                semantic[variant] = data
            require(semantic["v2"]["requests"] == semantic["v3"]["requests"], f"V2/V3 request mismatch at seed {seed}")
            require(semantic["v2"]["next_psn"] == semantic["v3"]["next_psn"], f"V2/V3 PSN mismatch at seed {seed}")
            require(semantic["v2"]["next_request_id"] == semantic["v3"]["next_request_id"], f"V2/V3 request-ID mismatch at seed {seed}")
            runs.append({"seed": seed, "status": "PASS", "requests": semantic["v2"]["request_count"], "sha256": semantic["v2"]["request_sha256"]})
        reset = []
        for variant in ["v2", "v3"]:
            directory = BASE / f"sim-{variant}-reset-seed1"
            data = json.loads((directory / "semantic.json").read_text())
            require(data["suite"] == "reset" and data["next_request_id"] == 8, f"reset did not restart identity: {variant}")
            check_xml(directory / f"results-{variant}-reset.xml", True)
            reset.append(data)
        require(reset[0]["next_psn"] == reset[1]["next_psn"] and reset[0]["next_request_id"] == reset[1]["next_request_id"], "reset state mismatch V2/V3")
        for variant in ["v2", "v3"]:
            log = (BASE / f"run-{variant}-malformed.log").read_text()
            require("M0_DOORBELL_INVALID_ADDRESS" in log, f"expected fatal assertion absent: {variant}")
            require("E3_ASSERTION_DID_NOT_FIRE" not in log, f"negative control did not fail: {variant}")
        runs.append({"suite": "reset", "status": "PASS"})
        runs.append({"suite": "malformed_bad_address", "status": "PASS_EXPECTED_FATAL", "assertion": "M0_DOORBELL_INVALID_ADDRESS"})
    except Exception as exc:
        errors.append(str(exc))
    result = {"checker": "e3-independent-1", "status": "FAIL" if errors else "PASS", "errors": errors, "runs": runs,
              "limitations": ["Semantic equivalence only; cycle timing intentionally excluded.", "Random simulation is not formal proof.", "M0-M3 only; not full-NIC."]}
    (BASE / "independent-check.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
