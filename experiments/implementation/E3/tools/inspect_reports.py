"""E3 result inspector: parse Quartus text reports, never promote estimates to fitted values."""
from __future__ import annotations
import csv, json, re
from pathlib import Path


def parse_synthesis(summary: str) -> dict:
    """Parse the actual Quartus synthesis estimate format, never fitted values."""
    patterns = {
        "syn_alm_estimation": r"Logic utilization estimate \(in ALMs\)\s*:\s*([\d,]+)",
        "syn_register_estimation": r"Total dedicated logic registers\s*:\s*([\d,]+)",
        "syn_dsp_estimation": r"Estimated DSP Blocks Post-Merging\s*:\s*([\d,]+)",
    }
    result = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, summary)
        result[key] = int(match.group(1).replace(",", "")) if match else None
    return result


def parse_ram_inference(report: str) -> dict:
    """Extract inference messages and optimized-away RAM separately."""
    inferred = []
    optimized = []
    lines = report.splitlines()
    for index, line in enumerate(lines):
        if "Inferred altsyncram megafunction from the following design logic:" in line:
            inferred.append({"line": index + 1, "message": line.strip()})
        if "Synthesized away node" in line and "RAM" in line.upper():
            optimized.append({"line": index + 1, "message": line.strip()})
    return {"ram_inference_instances": len(inferred), "ram_inference_messages": inferred,
            "optimized_away_ram_messages": len(optimized), "optimized_away_ram_lines": optimized,
            "ram_inference_status": "INFERRED" if inferred else "NO_INFERENCE_MESSAGE_FOUND"}


def parse_fit(summary: str, report: str) -> dict:
    metrics = {}
    patterns = {
        "fitter_alms": r"Logic utilization \(in ALMs\)\s*:\s*([\d,]+)",
        "fitter_registers": r"Total dedicated logic registers\s*:\s*([\d,]+)",
        "fitter_block_memory_bits": r"Total block memory bits\s*:\s*([\d,]+)",
        "fitter_ram_blocks": r"Total RAM Blocks\s*:\s*([\d,]+)",
        "fitter_dsp": r"Total DSP Blocks\s*:\s*([\d,]+)",
        "fitter_pll": r"Total PLLs\s*:\s*([\d,]+)",
    }
    for key, pattern in patterns.items():
        match = re.search(pattern, summary)
        metrics[key] = int(match.group(1).replace(",", "")) if match else None
    # Quartus Agilex summary calls these RAM Blocks; identify M20K only from the
    # detailed Fitter RAM Summary, not by renaming an unverified total.
    m20k = bool(re.search(r"^;.*;\s*M20K\s*;", report, re.M))
    metrics["fitter_m20k"] = metrics["fitter_ram_blocks"] if m20k else None
    metrics["ram_block_type_verified"] = m20k
    metrics.update(parse_ram_inference(report))
    return metrics


def parse_corners(reports: Path, revision: str) -> dict:
    result = {"corners": [], "paths": [], "problems": []}
    summary = reports / "summary.tsv"
    if not summary.is_file():
        result.update(problems=["missing timing summary.tsv"], passed=False,
                      lowest_fmax_mhz=None, lowest_restricted_fmax_mhz=None,
                      worst_setup_slack_ns=None, worst_hold_slack_ns=None,
                      worst_min_pulse_slack_ns=None, path_set_tns=[],
                      worst_path_set_setup_tns_ns=None, worst_path_set_hold_tns_ns=None)
        return result
    with summary.open() as f: rows = list(csv.DictReader(f, delimiter="\t"))
    result["paths"] = rows
    result["path_set_tns"] = []
    result["tns_sign_convention"] = {
        "path_set_tns_ns": "positive magnitude sum of -slack over unique negative endpoint pairs; zero when no negative endpoints",
        "default_endpoint_tns_ns": "signed negative sum reported by Quartus sta.summary/sta.rpt",
        "selection": "corner worst setup/hold uses all_internal rows; core_internal remains separately reported in paths and path_set_tns.tsv",
        "coverage": "path-set TNS is not full-design TNS when coverage is TRUNCATED_PATH_SET_NOT_FULL_DESIGN"}
    tns_file = reports / "path_set_tns.tsv"
    if tns_file.is_file():
        with tns_file.open() as f:
            result["path_set_tns"] = list(csv.DictReader(f, delimiter="\t"))
    groups = sorted({r["corner"] for r in rows})
    for corner in groups:
        entry = {"corner": int(corner), "condition": next(r["condition"] for r in rows if r["corner"] == corner)}
        for kind in ("setup", "hold", "recovery", "removal"):
            vals = [float(r["slack_ns"]) for r in rows if r["corner"] == corner and r["check"] == kind and r["slack_ns"] != "N/A"]
            entry[f"worst_{kind}_slack_ns"] = min(vals) if vals else None
            if vals and min(vals) < 0: result["problems"].append(f"corner {corner} negative {kind} {min(vals)} ns")
        pulse = reports / f"corner_{corner}_min_pulse_width.rpt"
        if pulse.is_file():
            m = re.search(r"Found (\d+) results \((\d+) violated\)\.\s+Worst case slack is ([\d.-]+)", pulse.read_text())
            if m:
                entry["min_pulse_results"] = int(m.group(1)); entry["min_pulse_violations"] = int(m.group(2)); entry["min_pulse_slack_ns"] = float(m.group(3))
                if entry["min_pulse_violations"] or entry["min_pulse_slack_ns"] < 0: result["problems"].append(f"corner {corner} min pulse failure")
            else: result["problems"].append(f"corner {corner}: unparsed pulse report")
        fmax = reports / f"corner_{corner}_fmax.rpt"
        if fmax.is_file():
            m = re.search(r"^;\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*([^;]+);", fmax.read_text(), re.M)
            if m: entry["fmax_mhz"] = float(m.group(1)); entry["restricted_fmax_mhz"] = float(m.group(2)); entry["fmax_clock"] = m.group(3).strip()
            else: result["problems"].append(f"corner {corner}: unparsed Fmax report")
        corner_tns = [r for r in result["path_set_tns"] if r["corner"] == corner and r["check"] in {"setup", "hold"}]
        entry["path_set_tns"] = {}
        for check in ("setup", "hold"):
            matches = [r for r in corner_tns if r["check"] == check]
            if matches:
                row = matches[0]
                entry["path_set_tns"][check] = {
                    "tns_ns": float(row["tns_ns"]), "reported_paths": int(row["reported_paths"]),
                    "unique_endpoints": int(row["unique_endpoints"]), "negative_endpoints": int(row["negative_endpoints"]),
                    "requested_max_paths": int(row["requested_max_paths"]), "coverage": row["coverage"]}
            else:
                result["problems"].append(f"corner {corner}: missing {check} path-set TNS")
        result["corners"].append(entry)
    for c in result["corners"]:
        if c.get("fmax_mhz", 0) < 400 or c.get("restricted_fmax_mhz", 0) < 400:
            result["problems"].append(f"corner {c['corner']}: Fmax below 400 MHz")
    for name in ("check_timing.rpt", "unconstrained_paths.rpt"):
        p = reports / name
        if p.is_file():
            counts = {k: int(v) for k, v in re.findall(r"^;\s*(\w+)\s*;\s*(\d+)\s*;", p.read_text(), re.M)}
            result[name] = counts
            result["problems"].extend(f"{name}: {k}={v}" for k, v in counts.items() if v)
    fmaxes = [min(c.get("fmax_mhz", 0), c.get("restricted_fmax_mhz", 0)) for c in result["corners"] if c.get("fmax_mhz")]
    setups = [c["worst_setup_slack_ns"] for c in result["corners"] if c.get("worst_setup_slack_ns") is not None]
    holds = [c["worst_hold_slack_ns"] for c in result["corners"] if c.get("worst_hold_slack_ns") is not None]
    pulses = [c["min_pulse_slack_ns"] for c in result["corners"] if c.get("min_pulse_slack_ns") is not None]
    result["lowest_fmax_mhz"] = min(fmaxes) if fmaxes else None
    result["lowest_restricted_fmax_mhz"] = min([c.get("restricted_fmax_mhz", 0) for c in result["corners"] if c.get("restricted_fmax_mhz")] or [None])
    result["worst_setup_slack_ns"] = min(setups) if setups else None
    result["worst_hold_slack_ns"] = min(holds) if holds else None
    result["worst_min_pulse_slack_ns"] = min(pulses) if pulses else None
    for check in ("setup", "hold"):
        values = [c["path_set_tns"][check]["tns_ns"] for c in result["corners"] if check in c.get("path_set_tns", {})]
        result[f"worst_path_set_{check}_tns_ns"] = max(values) if values else None
    result["passed"] = not result["problems"] and len(result["corners"]) >= 5
    return result


def inspect(project: Path, revision: str) -> dict:
    output = project / "output_files"; reports = project / "timing_reports"
    result = {"revision": revision, "scope": "M0-M3 production TX registered OOC; not full-NIC/board signoff"}
    fit_summary = output / f"{revision}.fit.summary"; fit_report = output / f"{revision}.fit.rpt"
    syn_summary = output / f"{revision}.syn.summary"
    fit_successful = fit_summary.is_file() and "Fitter Status : Successful" in fit_summary.read_text()
    result["fitter"] = parse_fit(fit_summary.read_text(), fit_report.read_text()) if fit_successful and fit_report.is_file() else {}
    result["fitter_status"] = "Successful" if fit_successful else "MISSING_OR_FAILED"
    result["synthesis_estimate"] = parse_synthesis(syn_summary.read_text()) if syn_summary.is_file() else {}
    syn_report = output / f"{revision}.syn.rpt"
    result["ram_inference_synthesis"] = parse_ram_inference(syn_report.read_text()) if syn_report.is_file() else {}
    result["timing"] = parse_corners(reports, revision)
    sta_summary = output / f"{revision}.sta.summary"
    sta_report = output / f"{revision}.sta.rpt"
    result["default_sta"] = {}
    if sta_summary.is_file():
        text = sta_summary.read_text()
        for kind in ("Setup", "Hold", "Minimum Pulse Width"):
            match = re.search(rf"Type\s*:\s*{re.escape(kind)}[^\n]*\nSlack :\s*([\d.-]+)\s*\nTNS\s*:\s*([\d.-]+)\s*\nCorner:\s*([^\n]+)", text)
            if match:
                result["default_sta"][kind] = {"slack_ns": float(match.group(1)), "tns_ns": float(match.group(2)), "corner": match.group(3).strip()}
    if sta_report.is_file():
        text = sta_report.read_text()
        match = re.search(r"^;\s*([\d.]+) MHz\s*;\s*([\d.]+) MHz\s*;\s*(e3_clk)\s*;([^;]*);([^;]+);", text, re.M)
        if match:
            result["default_sta"]["fmax"] = {"fmax_mhz": float(match.group(1)), "restricted_fmax_mhz": float(match.group(2)), "clock": match.group(3), "note": match.group(4).strip(), "corner": match.group(5).strip()}
    result["synthesis_reports"] = sorted(p.name for p in output.glob(f"{revision}.syn*")) if output.is_dir() else []
    result["fitter_reports"] = sorted(p.name for p in output.glob(f"{revision}.fit*")) if output.is_dir() else []
    return result

if __name__ == "__main__":
    import sys
    print(json.dumps(inspect(Path(sys.argv[1]), sys.argv[2]), indent=2))
