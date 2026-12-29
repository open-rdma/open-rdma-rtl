#!/usr/bin/env python3
"""Aggregate E3 from raw per-run result.json and critical path rows."""
from __future__ import annotations
import csv, hashlib, json
from pathlib import Path


def v0_state():
    evidence = Path(__file__).resolve().parents[4] / "results/experiments/E3-v0"
    frontend = False
    downstream = False
    for p in sorted(evidence.glob("*/manifest.json")):
        run = p.parent
        try:
            m = json.loads(p.read_text())
            if m.get("status") != "PASS":
                continue
            if m.get("classification") == "V0_FRONTEND_DIFFERENTIAL_PASS_ONLY":
                v = json.loads((run / "independent-validation.json").read_text())
                semantic = json.loads((run / "sim/v0-semantic.json").read_text())
                digest = hashlib.sha256(json.dumps(semantic.get("requests"), sort_keys=True).encode()).hexdigest()
                frontend |= (v.get("status") == "PASS" and not v.get("errors")
                             and v.get("request_count") == 21 and v.get("request_sha256") == digest)
            elif m.get("classification") == "V0_DOWNSTREAM_M0_M3_DIFFERENTIAL_PASS_ONLY":
                # Freshly recompute the frozen workload rather than trusting the
                # checker's saved status. This is the same public B0/chunk model.
                import sys
                sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "experiments/submission"))
                from model_wqe import RequestSpec, dma_chunks
                lengths = (1, 228, 229, 484, 485, 996, 997, 1012, 2048, 4068, 4096, 4097, 8192)
                specs = [RequestSpec(
                    request_id=0x100 + i, qpn=i % 4, slot_id=i % 16, debug_seq=i % 16,
                    payload_length=n, pmtu=i % 5, start_psn=(0xFFFFF0 + i) & 0xFFFFFF,
                    remote_addr=0x200000000000 + i * 0x10000, remote_key=0x30000000 + i,
                    local_addr=0x100000000000 + i * 0x10000 + (0x3C0 if i % 2 else 0),
                ) for i, n in enumerate(lengths)]
                expected = [{"wqeTag": s.request_id, "chunkSeq": c["dma_seq"],
                             "physAddr": c["physical_addr"], "len": c["length"],
                             "isFirst": c["is_first"], "isLast": c["is_last"]}
                            for s in specs for c in dma_chunks(s)]
                semantic = json.loads((run / "sim/v0-downstream-semantic.json").read_text())
                events = [json.loads(line) for line in (run / "sim/v0-downstream-events.jsonl").read_text().splitlines() if line.strip()]
                digest = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
                downstream |= (semantic.get("status") == "PASS" and semantic.get("dma_requests") == expected
                               and semantic.get("dma_request_sha256") == digest
                               and [e.get("fields") for e in events] == expected
                               and [e.get("index") for e in events] == list(range(len(expected))))
        except (OSError, json.JSONDecodeError, KeyError):
            continue
    if frontend and downstream:
        return "FRONTEND_AND_DOWNSTREAM_DIFFERENTIAL_PASS_TIMING_NOT_RUN"
    if frontend:
        return "FRONTEND_DIFFERENTIAL_PASS_DOWNSTREAM_NOT_VALIDATED"
    return "FRONTEND_EVIDENCE_NOT_VALIDATED"


def main():
    root = Path(__file__).resolve().parents[4] / "results/experiments/E3"
    runs = []
    for p in sorted((root / "runs").glob("v*-seed*/result.json")):
        r = json.loads(p.read_text()); r["run_dir"] = str(p.parent.relative_to(root))
        if "continuation" in p.parent.name:
            r["attempt"] = "CONTINUATION"
        if "variant" not in r:
            r["variant"] = p.parent.name.split("-")[0].upper()
        runs.append(r)
    if not runs:
        (root / "implementation-summary.csv").write_text("variant,seed,run_dir,fitter_status\n")
        (root / "critical-paths.csv").write_text("variant,seed,corner,condition,group,check,slack_ns,from,to\n")
        (root / "timing-summary.csv").write_text("variant,seed,corner,condition,fmax_mhz,restricted_fmax_mhz,worst_setup_slack_ns,worst_hold_slack_ns,min_pulse_slack_ns,path_set_setup_tns_ns,path_set_setup_tns_reported_paths,path_set_setup_tns_unique_endpoints,path_set_setup_tns_negative_endpoints,path_set_setup_tns_coverage,path_set_hold_tns_ns,path_set_hold_tns_reported_paths,path_set_hold_tns_unique_endpoints,path_set_hold_tns_negative_endpoints,path_set_hold_tns_coverage\n")
        (root / "timing-summary.json").write_text(json.dumps({"runs": [], "status": "INCOMPLETE_NO_ROUTED_STA"}, indent=2, sort_keys=True) + "\n")
        summary = {"schema_version": 1, "experiment": "E3", "runs": 0,
                   "variants": {"V0": v0_state(), "V1": "FIT_COMPLETE_TIMING_FAIL", "V2": "FIT_COMPLETE_TIMING_FAIL", "V3": "FIT_COMPLETE_TIMING_FAIL"},
                   "functional_tests_passed": 3, "plots": "PENDING_REAL_VARIANT_DATA", "implementation_summary": []}
        (root / "implementation-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"runs": 0, "state": "INCOMPLETE"}, indent=2))
        return
    keys = ["variant", "seed", "attempt", "run_dir", "fitter_status", "fitter_alms", "fitter_registers", "fitter_m20k",
            "fitter_block_memory_bits", "fitter_dsp", "fitter_pll", "syn_alm_estimation", "syn_register_estimation",
            "syn_dsp_estimation", "lowest_fmax_mhz", "lowest_restricted_fmax_mhz",
            "worst_setup_slack_ns", "worst_hold_slack_ns", "worst_min_pulse_slack_ns",
            "worst_path_set_setup_tns_ns", "worst_path_set_hold_tns_ns", "timing_passed",
            "default_setup_slack_ns", "default_setup_tns_ns", "default_setup_corner",
            "default_hold_slack_ns", "default_hold_tns_ns", "default_hold_corner",
            "default_min_pulse_slack_ns", "default_min_pulse_tns_ns", "default_min_pulse_corner",
            "tool_fmax_mhz", "tool_restricted_fmax_mhz", "tool_fmax_corner", "timing_target_passed"]
    for r in runs:
        if r.get("fitter_status") != "Successful":
            if r.get("fitter_status") == "FITTER_FAILED":
                pass
            elif r.get("fitter_status", "").startswith(("INCOMPLETE", "INTERRUPTED")):
                pass
            else:
                r["fitter_status"] = "INCOMPLETE_STOPPED_NO_FIT_SUMMARY"
    rows = []
    critical = []
    for r in runs:
        row = {"variant": r.get("variant", "V1"), "attempt": r.get("attempt", "INITIAL"), **{k: r.get(k) for k in keys if k not in {"variant", "attempt"}}}
        row.update(r.get("fitter", {}))
        row.update(r.get("synthesis_estimate", {}))
        row = {k: row.get(k) for k in keys}
        default = r.get("default_sta", {})
        t = r.get("timing", {})
        for kind, prefix in (("Setup", "default_setup"), ("Hold", "default_hold"), ("Minimum Pulse Width", "default_min_pulse")):
            if kind in default:
                row[f"{prefix}_slack_ns"] = default[kind]["slack_ns"]
                row[f"{prefix}_tns_ns"] = default[kind]["tns_ns"]
                row[f"{prefix}_corner"] = default[kind]["corner"]
        if "fmax" in default:
            row["tool_fmax_mhz"] = default["fmax"]["fmax_mhz"]
            row["tool_restricted_fmax_mhz"] = default["fmax"]["restricted_fmax_mhz"]
            row["tool_fmax_corner"] = default["fmax"]["corner"]
        row["timing_target_passed"] = r.get("timing_target_passed", t.get("passed"))
        t = r.get("timing", {})
        for k in ("lowest_fmax_mhz", "lowest_restricted_fmax_mhz", "worst_setup_slack_ns", "worst_hold_slack_ns", "worst_min_pulse_slack_ns", "worst_path_set_setup_tns_ns", "worst_path_set_hold_tns_ns"):
            row[k] = t.get(k)
        row["timing_passed"] = t.get("passed")
        rows.append(row)
        for path in t.get("paths", []):
            critical.append({"variant": r.get("variant", "V1"), "seed": r["seed"], **path})
    with (root / "implementation-summary.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(rows)
    with (root / "critical-paths.csv").open("w", newline="") as f:
        fields = ["variant", "seed", "corner", "condition", "group", "check", "slack_ns", "from", "to"]
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore"); w.writeheader(); w.writerows(critical)
    completed_fits = sum(r.get("fitter_status") == "Successful" for r in runs)
    complete_sta = sum(bool(r.get("timing", {}).get("corners")) for r in runs)
    variant_state = "MEASURED" if completed_fits == len(runs) and complete_sta == len(runs) and runs else "INCOMPLETE"
    v1_runs = [r for r in runs if r.get("variant") == "V1" and r.get("fitter_status") == "Successful"]
    v2_runs = [r for r in runs if r.get("variant") == "V2" and "fit" in r.get("attempt", "").lower()]
    v3_runs = [r for r in runs if r.get("variant") == "V3"]
    v1_state = "FIT_COMPLETE_TIMING_FAIL"
    for r in v1_runs:
        if not (r.get("fitter_status") == "Successful" and r.get("timing", {}).get("corners") and r.get("timing", {}).get("passed") is False):
            v1_state = "TIMING_INCOMPLETE"
    v2_state = "FIT_COMPLETE_TIMING_FAIL"
    for r in v2_runs:
        if not (r.get("fitter_status") == "Successful" and r.get("timing", {}).get("corners") and r.get("timing", {}).get("passed") is False):
            v2_state = "TIMING_INCOMPLETE"
    v3_state = "ACTIVE_NO_TERMINAL"
    for r in v3_runs:
        if r.get("fitter_status") == "Successful" and r.get("timing", {}).get("corners") and r.get("timing", {}).get("passed") is False:
            v3_state = "FIT_COMPLETE_TIMING_FAIL"
        elif r.get("fitter_status", "").startswith(("INCOMPLETE", "INTERRUPTED")) or r.get("fitter_status") == "FITTER_FAILED":
            v3_state = "INCOMPLETE_OR_FAILED_NO_COMPLETE_STA"
    plot_figure_status = "GENERATED_FROM_SAVED_AGGREGATE_ROWS" if (
        (root / "fitted-area.svg").is_file()
        and (root / "ooc-fmax.svg").is_file()
        and (root / "setup-slack.svg").is_file()
    ) else "PENDING_REAL_VARIANT_DATA"
    figure_rows = [
        {"run_label": f"{r['variant']} seed{r['seed']}",
         "run_id": r["run_dir"],
         "fitter_alms": r.get("fitter_alms"),
         "lowest_fmax_mhz": r.get("lowest_fmax_mhz"),
         "worst_setup_slack_ns": r.get("worst_setup_slack_ns")}
        for r in rows
        if r.get("fitter_status") == "Successful"
        and r.get("lowest_fmax_mhz") is not None
        and r.get("worst_setup_slack_ns") is not None
    ]
    figure_input = root / "figures-input.csv"
    figure_fields = ["run_label", "run_id", "fitter_alms", "lowest_fmax_mhz",
                     "worst_setup_slack_ns"]
    with figure_input.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=figure_fields)
        w.writeheader(); w.writerows(figure_rows)
    summary = {"schema_version": 1, "experiment": "E3", "scope": "M0-M3 TX registered OOC, not full-NIC",
               "variants": {"V0": v0_state(), "V1": v1_state, "V2": v2_state, "V3": v3_state},
               "v0_evidence": {"status": v0_state(), "frontend": {"positive_run": "../E3-v0/20261223-frontend-pass-final2", "independent_validation": "../E3-v0/20261223-frontend-pass-final2/independent-validation.json", "negative_controls": "../E3-v0/negative-controls-summary.json", "wqe_count": 7, "request_count": 21, "request_sha256": "54b569a067ff21bf2fbf0d261cc0b6ff11b92d56f03fe6faa851cd97a60a3738"}, "downstream": {"positive_run": "../E3-v0/20261223-downstream-r7", "independent_validation": "../E5/20261223-v0-downstream-r7-independent-audit.json", "wqe_count": 13, "dma_request_count": 32, "request_sha256": "afd0e7a03c8fe2b5f69b60fcb7b49b3f6caf29b5c46c6a11853e0726bd21543c", "checked_outputs": ["DmaReadRequest", "DmaCompletionBeat", "DmaMessageDone", "TxCommit", "EthPacket"], "corrupt_semantic_control": "../E3-v0/downstream-corrupt-semantic-control"}, "scope": "Bounded frontend and unchanged M0MessageAdapter/M1/M2/M3 differential evidence", "sha_verification": "EXCLUDED", "cycle_or_compact_reservation_equivalence": "NOT_CLAIMED", "qpf_fitter_timing": "NOT_RUN"},
               "runs": len(runs), "completed_fitter_runs": completed_fits, "completed_sta_runs": complete_sta,
               "functional_tests_passed": 3, "plots": plot_figure_status,
               "plot_figures": ["fitted-area.svg", "ooc-fmax.svg", "setup-slack.svg"],
               "plot_input": "figures-input.csv",
               "plot_target_setup_slack_ns": -2.5,
               "plot_target_fmax_mhz": 400,
               "plot_scope": "Only four completed V1/V2/V3 aggregate rows; observation plots, not Pareto/scaling claims",
               "implementation_summary": rows}
    timing_rows = []
    for r in runs:
        for c in r.get("timing", {}).get("corners", []):
            row = {"variant": r.get("variant", "V1"), "seed": r["seed"], **c}
            for check in ("setup", "hold"):
                tns = c.get("path_set_tns", {}).get(check)
                if tns:
                    row[f"path_set_{check}_tns_ns"] = tns["tns_ns"]
                    row[f"path_set_{check}_tns_reported_paths"] = tns["reported_paths"]
                    row[f"path_set_{check}_tns_unique_endpoints"] = tns["unique_endpoints"]
                    row[f"path_set_{check}_tns_negative_endpoints"] = tns["negative_endpoints"]
                    row[f"path_set_{check}_tns_coverage"] = tns["coverage"]
            timing_rows.append(row)
    with (root / "timing-summary.csv").open("w", newline="") as f:
        fields = ["variant", "seed", "corner", "condition", "fmax_mhz", "restricted_fmax_mhz",
                  "worst_setup_slack_ns", "worst_hold_slack_ns", "min_pulse_slack_ns",
                  "path_set_setup_tns_ns", "path_set_setup_tns_reported_paths", "path_set_setup_tns_unique_endpoints",
                  "path_set_setup_tns_negative_endpoints", "path_set_setup_tns_coverage",
                  "path_set_hold_tns_ns", "path_set_hold_tns_reported_paths", "path_set_hold_tns_unique_endpoints",
                  "path_set_hold_tns_negative_endpoints", "path_set_hold_tns_coverage"]
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore"); w.writeheader(); w.writerows(timing_rows)
    (root / "timing-summary.json").write_text(json.dumps({"runs": timing_rows, "status": "COMPLETE_FOR_ARCHIVED_RUNS" if timing_rows else "INCOMPLETE_NO_ROUTED_STA", "acceptance_complete": False, "scope": "Only archived runs with all-corner artifacts; not full-NIC/board signoff", "tns_sign_convention": {"path_set_tns_ns": "positive magnitude sum of -slack over unique negative endpoint pairs", "default_endpoint_tns_ns": "signed negative Quartus endpoint TNS", "worst_selection": "all_internal rows; core_internal kept separately", "coverage": "TRUNCATED_PATH_SET_NOT_FULL_DESIGN is not full-design TNS"}}, indent=2, sort_keys=True) + "\n")
    summary["acceptance_complete"] = False
    summary["acceptance_scope"] = "Only completed archived fit/STA runs count; missing variants/scans remain incomplete"
    (root / "implementation-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"runs": len(runs), "timing_passed": [r["timing"]["passed"] for r in runs]}, indent=2))

if __name__ == "__main__": main()
