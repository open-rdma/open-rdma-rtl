#!/usr/bin/env python3
"""Fail-closed check for saved DMA scan evidence; never reruns simulation."""
from __future__ import annotations
import argparse, hashlib, json, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--output", type=Path)
    a = p.parse_args(); run = a.run_dir.resolve(); errors = []
    m = json.loads((run/"manifest.json").read_text())
    if m.get("status") != "PASS": errors.append("manifest not PASS")
    n = int(m["outstanding"])
    if n not in (1,2,4,8): errors.append("illegal outstanding")
    positive_suites = []
    for f in sorted((run/"sim").glob("results-*.xml")):
        if "negative-" not in f.name:
            positive_suites.extend(ET.parse(f).getroot().iter("testsuite"))
    if len(positive_suites) != 3: errors.append(f"expected 3 positive suites, found {len(positive_suites)}")
    for s in positive_suites:
        for k in ("failures","errors","skipped"):
            if int(s.attrib.get(k,"0")): errors.append(f"suite {k}={s.attrib[k]}")
        if int(s.attrib.get("tests","0")) < 1: errors.append("empty suite")
    negative_controls = {}
    for case in ("unknown_tag","zero_keep","late_completion"):
        suites = list(ET.parse(run/f"sim/results-negative-{case}.xml").getroot().iter("testsuite"))
        log_path = run/f"negative-{case}.log"
        marker = "DMA_ASSERT_ZERO_KEEP" if case == "zero_keep" else "DMA_ASSERT_UNKNOWN_TAG"
        negative_controls[case] = (bool(suites) and any(int(s.attrib.get("failures","0")) == 1 for s in suites)
                                   and log_path.is_file() and marker in log_path.read_text().splitlines())
        if not negative_controls[case]: errors.append(f"negative control did not fail with DMA assertion: {case}")
    if m.get("negative_controls") != negative_controls: errors.append("saved negative controls differ from raw evidence")
    cap_path = run/"sim/capacity-result.json"
    if not cap_path.is_file(): errors.append("missing capacity-result")
    else:
        cap = json.loads(cap_path.read_text())
        if cap.get("status") != "PASS" or cap.get("outstanding") != n: errors.append("capacity result mismatch")
        if len(cap.get("observed_live_tags",[])) != n or len(set(cap["observed_live_tags"])) != n:
            errors.append("capacity did not observe N distinct live tags")
    reset_path = run/"sim/reset-result.json"
    if not reset_path.is_file(): errors.append("missing reset-result")
    else:
        reset = json.loads(reset_path.read_text())
        if reset.get("status") != "PASS" or reset.get("outstanding") != n: errors.append("reset result mismatch")
    reuse = json.loads((run/"sim/reuse-result.json").read_text())
    tags = reuse.get("tags", [])
    if reuse.get("status") != "PASS" or len(tags) != 64 or any((t & 7) >= n for t in tags):
        errors.append("64-message reuse evidence invalid")
    if not tags or max(t >> 3 for t in tags) < 7:
        errors.append("generation reuse not exercised")
    from functional_evidence import check_integrity
    check_integrity(run, m, errors)
    prov_path = run/"source-variant-provenance.json"
    if not prov_path.is_file(): errors.append("missing frozen variant provenance")
    else:
        prov = json.loads(prov_path.read_text())
        current = json.loads((Path(__file__).resolve().parent/"dma/provenance.json").read_text())
        if prov != current: errors.append("variant provenance differs from current generated sources")
    result = {"run_dir":str(run),"outstanding":n,"status":"PASS" if not errors else "FAIL",
              "suite_count":len(positive_suites),"tests":sum(int(s.attrib.get("tests","0")) for s in positive_suites),"errors":errors,
              "negative_controls":negative_controls,
              "scope":"Saved bounded M1 differential and capacity/reuse evidence; not timing or cycle equivalence"}
    text = json.dumps(result,indent=2,sort_keys=True)+"\n"
    if a.output: a.output.write_text(text)
    print(text,end="")
    if errors: raise SystemExit(1)


if __name__ == "__main__": main()
