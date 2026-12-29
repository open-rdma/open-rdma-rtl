#!/usr/bin/env python3
"""Validate saved bounded live-GPU evidence without starting a simulator.

This checker reads only the result package and hashes named local provenance
artifacts. It does not execute ns-3, Verilator, cocotb, or any archived script.
Its domain is the archived six-message/four-QP legacy-private workload, not a
general M0-M11 or sustained-traffic correctness proof.
"""
import argparse
import hashlib
import json
import pathlib
import sys


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def load_json(path):
    return json.loads(path.read_text())


def validate(package):
    errors = []
    package = package.resolve()
    required = [
        "source-manifest.json", "validation.json", "results.xml",
        "harness-snapshot", "no_loss/result.json", "no_loss/network-online.json",
        "loss_without_retry/result.json", "loss_without_retry/network-online.json",
        "loss_recovered/result.json", "loss_recovered/network-online.json",
    ]
    for rel in required:
        if not (package / rel).exists():
            errors.append("missing required artifact: " + rel)
    if errors:
        return {"status": "FAIL", "errors": errors, "scope": "saved live-GPU evidence"}

    manifest = load_json(package / "source-manifest.json")
    expected_scope = "legacy_private_GPU_M0_M11_ns3_live_6_messages_4QP"
    if manifest.get("scope") != expected_scope:
        errors.append("unexpected or missing live evidence scope")
    source = manifest.get("source", {})
    source_files = source.get("files")
    if not isinstance(source_files, dict) or not source_files:
        errors.append("source.files is absent or empty")
        source_files = {}
    aggregate = hashlib.sha256(
        json.dumps(source_files, sort_keys=True).encode()
    ).hexdigest()
    if aggregate != source.get("source_sha256"):
        errors.append("source.files aggregate does not match source_sha256")

    # Prefer the archived post-run current-byte snapshot.  Its hashes are
    # checked against the run manifest, but it does not become a pre-run archive.
    source_snapshot = package / "current-source-snapshot"
    changed = []
    for rel, expected in sorted(source_files.items()):
        candidates = [source_snapshot / rel, package / rel]
        if pathlib.Path(rel).is_absolute():
            candidates.append(pathlib.Path(rel))
        path = next((candidate for candidate in candidates if candidate.is_file()), None)
        if path is None:
            errors.append("source file unavailable for byte check: " + rel)
        elif sha256(path) != expected:
            changed.append(rel)
    if changed:
        errors.append("current source bytes differ for: " + ", ".join(changed))

    harness_files = manifest.get("harness_files")
    if not isinstance(harness_files, dict) or not harness_files:
        errors.append("harness_files is absent or empty")
        harness_files = {}
    harness_aggregate = hashlib.sha256(
        json.dumps(harness_files, sort_keys=True).encode()
    ).hexdigest()
    if harness_aggregate != manifest.get("harness_sha256"):
        errors.append("harness_files aggregate does not match harness_sha256")
    for rel, expected in sorted(harness_files.items()):
        path = package / "harness-snapshot" / rel
        if not path.is_file():
            errors.append("archived harness file missing: " + rel)
        elif sha256(path) != expected:
            errors.append("archived harness hash mismatch: " + rel)

    network = manifest.get("network_binary", {})
    network_path = network.get("path")
    if not network_path or not pathlib.Path(network_path).is_file():
        errors.append("network binary missing")
    elif sha256(pathlib.Path(network_path)) != network.get("sha256"):
        errors.append("network binary hash mismatch")

    summary = load_json(package / "validation.json")
    if summary.get("status") != "PASS":
        errors.append("validation.json does not record PASS")
    case_expected = {
        "no_loss": {"submitted": 15, "delivered": 15, "dropped": 0,
                    "retry_frames": 0, "cqes": 6, "final_holes": 0},
        "loss_without_retry": {"submitted": 15, "delivered": 14, "dropped": 1,
                               "retry_frames": 0, "cqes": 4, "final_holes": 2},
        "loss_recovered": {"submitted": 16, "delivered": 15, "dropped": 1,
                           "retry_frames": 1, "cqes": 6, "final_holes": 0},
    }
    recomputed = {}
    for case, expected in case_expected.items():
        result = load_json(package / case / "result.json")
        online = load_json(package / case / "network-online.json")
        events = online.get("events", [])
        sent = len(online.get("tx", []))
        delivered = sum(1 for e in events if e.get("kind") == "delivered")
        dropped = sum(1 for e in events if e.get("kind") == "dropped")
        if online.get("delivered") != delivered or online.get("dropped") != dropped:
            errors.append(f"{case}: online counters differ from raw terminal events")
        observed = {
            "submitted": int(result.get("submitted", -1)),
            "delivered": int(result.get("delivered", -1)),
            "dropped": dropped,
            "retry_frames": int(result.get("retry_frames", -1)),
            "cqes": int(result.get("cqes", -1)),
            "final_holes": int(result.get("final_holes", -1)),
        }
        recomputed[case] = observed
        if observed != expected:
            errors.append(f"{case}: result counts differ from fixed workload oracle")
        if sent != expected["submitted"] or delivered != expected["delivered"]:
            errors.append(f"{case}: raw network event counts differ from result")
        if dropped != expected["dropped"] or sent != delivered + dropped:
            errors.append(f"{case}: sent != delivered + dropped")
        if result.get("workload_complete") != (case != "loss_without_retry"):
            errors.append(f"{case}: incorrect workload_complete")
        expected_outcome = ("EXPECTED_INCOMPLETE_NO_RETRY"
                            if case == "loss_without_retry" else "COMPLETE")
        if result.get("outcome") != expected_outcome:
            errors.append(f"{case}: incorrect outcome")
        if result.get("reports") is None or result.get("tx") is None:
            errors.append(f"{case}: missing saved report/tx detail")
        if case == "loss_recovered":
            if result.get("cpu_retry_issued") != 1 or result.get("m11_sent_results") != 1:
                errors.append("loss_recovered: missing CPU/M11 retry evidence")
        if case == "loss_without_retry":
            if result.get("cpu_retry_issued") != 0 or result.get("m11_sent_results") != 0:
                errors.append("loss_without_retry: unexpected retry activity")

    byte_level = bool(manifest.get("byte_level_source_archive"))
    gaps = []
    if not byte_level:
        gaps.append("full pre-run source bytes were not archived; per-file hashes and "
                    "current-byte comparison are available, but historical byte identity "
                    "is not independently provable from this package alone")
    result = {
        "status": "FAIL" if errors else "PASS",
        "scope": expected_scope,
        "errors": errors,
        "byte_level_source_archive": byte_level,
        "gaps": gaps,
        "recomputed_cases": recomputed,
        "source_sha256": aggregate,
        "harness_sha256": harness_aggregate,
        "network_binary_sha256": network.get("sha256"),
    }
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=pathlib.Path)
    parser.add_argument("--output", type=pathlib.Path)
    args = parser.parse_args()
    try:
        result = validate(args.package)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result = {"status": "FAIL", "scope": "saved live-GPU evidence",
                  "errors": [f"{type(exc).__name__}: {exc}"]}
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text)
    print(text, end="")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
