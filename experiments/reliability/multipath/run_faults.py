#!/usr/bin/env python3
"""Run bounded E2-MP network-only single/burst loss and path-skew controls."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FLOW = ROOT
NS3 = Path("/home/ziheng/rdma-ji/ns-3-sim")
sys.path[:0] = [str(NS3 / "ns3/cocotb"), str(FLOW / "shared/python"), str(HERE)]
from checker import check_case  # noqa: E402
from offline_runner import build_network  # noqa: E402
from openrdma_flow_tb.evidence import (  # noqa: E402
    CHECKER_VERSION, artifact, read_json, sha256_file, utc_now, write_json, write_jsonl,
)
from openrdma_flow_tb.provenance import source_state  # noqa: E402
from scoped_provenance import (  # noqa: E402
    require_recorded_extension_match, require_recorded_successor_match,
)

BOUNDARIES = [
    "experiment-local deterministic source-injection network model; not production RTL",
    "fault drops are distinct from RED queue drops",
    "path skew changes scheduled send time only; exact route/TTL/payload are preserved",
    "network-only: no RTL RX, RX window, FCT, or recovery latency",
    "real routed M11/M3 retry remains BLOCKED; no network retry counter substituted",
    "not sustained RTL goodput",
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def canonical_events(run: Path) -> None:
    rows_by_case = []
    for path in sorted((run / "cases").glob("*-events.tsv")):
        rows_by_case.append((path.name.removesuffix("-events.tsv"),
                             list(csv.DictReader(path.open(), delimiter="\t"))))
    frames = list(csv.DictReader((run / "export/frames.tsv").open(), delimiter="\t"))
    raw = [row for _, rows in rows_by_case for row in rows]
    start, end = min(int(r["time_ps"]) for r in raw), max(int(r["time_ps"]) for r in raw)
    events = [{"seq": 0, "event": "measurement_begin", "time": start, "time_unit": "ns",
               "endpoint": "network", "attrs": {"scope": "aggregate_network_only_fault_controls"}}]
    seq = 1
    for case, rows in rows_by_case:
        for row in rows:
            if row["kind"] not in {"send", "receive", "drop", "fault_drop"}:
                continue
            key = int(row["id"])
            frame = bytes.fromhex(frames[key % len(frames)]["frame_hex"])
            kind = {"send": "network_inject", "receive": "network_arrival",
                    "drop": "network_drop", "fault_drop": "fault_injected"}[row["kind"]]
            attrs = {"case": case, "packet_id": key, "trace_copy": key // len(frames),
                     "path": int(frames[key % len(frames)]["expected_path"]),
                     "wire_bytes": len(frame) - 14, "payload_bytes": len(frame) - 34,
                     "dst": int(row["dst"]), "ecn": int(row["ecn"])}
            if row["kind"] == "fault_drop":
                attrs["fault_reason"] = row["detail"]
            if int(row["link"]) >= 0:
                attrs["link"] = int(row["link"])
            events.append({"seq": seq, "event": kind, "time": int(row["time_ps"]),
                           "time_unit": "ns", "endpoint": "network", "attrs": attrs})
            seq += 1
    events.append({"seq": seq, "event": "measurement_end", "time": end, "time_unit": "ns",
                   "endpoint": "network", "attrs": {"scope": "aggregate_network_only_fault_controls"}})
    write_jsonl(run / "events.jsonl", events)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--successor", action="store_true",
                        help="Use the successor-only recorded evidence-index allowance")
    args = parser.parse_args()
    run = args.output.resolve()
    require(not run.exists(), f"refusing to overwrite {run}")
    (run / "logs").mkdir(parents=True)
    (run / "cases").mkdir()
    (run / "export").mkdir()
    export_dir = args.export.resolve()
    export = read_json(export_dir / "evidence.json")
    gate_function = require_recorded_successor_match if args.successor else require_recorded_extension_match
    gate = gate_function(export["scoped_source"], FLOW)
    for name in ("frames.tsv", "routes.tsv", "evidence.json"):
        (run / "export" / name).write_bytes((export_dir / name).read_bytes())
        require(sha256_file(run / "export" / name) == sha256_file(export_dir / name), "export copy mismatch")
    frames, routes = run / "export/frames.tsv", run / "export/routes.tsv"
    binary = run / "routed64_faults"
    build_network(source=HERE / "routed64_faults.cc", output=binary)
    source_before = source_state()
    write_json(run / "source-manifest.json", source_before)
    controls = {
        "no_fault": {},
        "single_loss": {"lossPacket": 7},
        "burst_loss": {"lossBurstStart": 8, "lossBurstCount": 4},
        "path_skew": {"pathSkewNs": 200},
    }
    cases = {}
    for seed_run in (1, 2, 3):
        for control, params in controls.items():
            name = f"{control}-run{seed_run}"
            prefix = run / "cases" / name
            argv = [str(binary), f"--input={frames}", f"--routes={routes}", f"--output={prefix}",
                    "--copies=1", "--mode=uncongested", "--bottleneck=100Gbps",
                    "--periodPs=2000000", "--seed=1", f"--run={seed_run}"]
            argv.extend(f"--{key}={value}" for key, value in params.items())
            result = subprocess.run(argv, capture_output=True, text=True)
            (run / "logs" / f"{name}.log").write_text(
                "argv=" + json.dumps(argv) + "\nexit_code=" + str(result.returncode) + "\n" +
                result.stdout + result.stderr)
            require(result.returncode == 0, f"{name} failed; see log")
            contract = {"loss_packet": params.get("lossPacket", -1),
                        "loss_burst_start": params.get("lossBurstStart", -1),
                        "loss_burst_count": params.get("lossBurstCount", 0),
                        "path_skew_ns": params.get("pathSkewNs", 0), "period_ps": 2000000}
            metrics = check_case(prefix, frames, routes, copies=1, fault_contract=contract)
            report = read_json(prefix.with_suffix(".json"))
            expected_faults = 1 if control == "single_loss" else (4 if control == "burst_loss" else 0)
            require(metrics["totals"]["fault_dropped_packets"] == expected_faults,
                    f"{name}: fault count mismatch")
            require(metrics["totals"]["dropped_packets"] == 0, f"{name}: unexpected RED loss")
            if control == "path_skew":
                require(metrics["planned_send_order"]["send_time_inversion_pairs"] > 0 and
                        metrics["delivery_order"]["inversion_pairs"] > 0,
                        f"{name}: skew did not produce observed reordering")
            else:
                require(metrics["totals"]["delivered_packets"] == 64 - expected_faults,
                        f"{name}: terminal outcome mismatch")
            cases[name] = {"control": control, "seed_run": seed_run, "argv": argv,
                           "exit_code": result.returncode, "contract": contract,
                           "report": report, "independent_metrics": metrics}
            print(name, "PASS", metrics["totals"], flush=True)
    gate_function(export["scoped_source"], FLOW)
    canonical_events(run)
    harness_files = [HERE / "routed64_faults.cc", HERE / "run_faults.py", HERE / "checker.py",
                     HERE / "test_fault_checker.py", HERE / "scoped_provenance.py",
                     HERE / "validate_fault_package.py", HERE / "test_validate_fault_package.py"]
    artifacts = [artifact(run / "config.json", run)] if (run / "config.json").exists() else []
    config = {"experiment_id": "E2", "case_id": "E2-MP-faults-successor" if args.successor else "E2-MP-faults",
              "top": {"name": "routed64_faults",
              "wire_profile": "WIRE_MRC_IPV4_ECMP_NO_ICRC"}, "workload": {"messages": 64,
              "payload_sizes": [44, 51, 58], "qps": [0, 1, 2, 3], "seeds": [1]},
              "measurement": {"warmup_messages": 0, "measurement_messages": 64,
                              "drain_policy": "all scheduled packets reach receive, RED drop, or injected fault"},
              "parameters": controls, "network_scope": "network_only", "limitations": BOUNDARIES}
    write_json(run / "config.json", config)
    for path in [run / "config.json", run / "source-manifest.json", run / "events.jsonl",
                 frames, routes, run / "export/evidence.json", binary,
                 *sorted((run / "cases").glob("*")), *sorted((run / "logs").glob("*"))]:
        if path.is_file():
            artifacts.append(artifact(path, run))
    manifest = {"schema_version": 1, "run_id": run.name, "experiment_id": "E2",
        "case_id": "E2-MP-faults-successor" if args.successor else "E2-MP-faults",
        "status": "PASS", "created_utc": utc_now(),
        "evidence_level": "network-only", "source": {"git_commit": source_before["git_commit"],
        "git_dirty": bool(source_before["git_status"]), "active_source_sha256": source_before["source_sha256"]},
        "harness": {"sha256": hashlib.sha256(json.dumps({str(p): sha256_file(p) for p in harness_files},
                    sort_keys=True).encode()).hexdigest(), "files": {str(p): sha256_file(p) for p in harness_files}},
        "tools": {"python": sys.executable, "ns3": str(NS3 / "vendor/ns-3")},
        "top": config["top"], "parameters": config["parameters"], "workload": config["workload"],
        "measurement": config["measurement"], "artifacts": artifacts,
        "checker": {"version": CHECKER_VERSION, "result": "PASS"}, "limitations": BOUNDARIES,
        "scoped_provenance_gate": gate, "cases": list(cases),
        "sustained_rtl_goodput_claimed": False, "rtl_receiver_connected": False}
    write_json(run / "manifest.json", manifest)
    write_json(run / "validation.json", {"status": "PASS", "case_count": len(cases), "cases": cases,
        "scope": "experiment_local_network_only_fault_and_skew_controls", "limitations": BOUNDARIES})
    print(json.dumps({"status": "PASS", "cases": len(cases), "output": str(run)}, indent=2))


if __name__ == "__main__":
    main()
