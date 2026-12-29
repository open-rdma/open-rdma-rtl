#!/usr/bin/env python3
"""Collect 64-path RTL rows under E2-MP's explicit scoped dependency gate."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

from scoped_provenance import require_scoped_match


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def checksum_ok(frame: bytes) -> bool:
    total = sum(int.from_bytes(frame[i:i + 2], "big") for i in range(14, 34, 2))
    while total >> 16:
        total = (total & 0xffff) + (total >> 16)
    return total == 0xffff


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows_dir = args.rows.resolve()
    evidence_paths = [rows_dir / f"level0-{i}" / "evidence.json" for i in range(8)]
    require(all(path.is_file() for path in evidence_paths), "missing row evidence")
    evidence = [json.loads(path.read_text()) for path in evidence_paths]
    source = evidence[0]["source_state"]
    scoped = {"production_source_sha256": hashlib.sha256(json.dumps({
        name: digest for name, digest in source["files"].items()
        if name.startswith(("shared", "integrations", "retx_runtime")) or
           name.startswith(tuple(f"m{i}_" for i in range(12)))}, sort_keys=True).encode()).hexdigest(),
        "global_source_sha256": source["source_sha256"], "global_files": source["files"]}
    scoped["files"] = {name: digest for name, digest in source["files"].items()
                       if name.startswith(("shared", "integrations", "retx_runtime")) or
                          name.startswith(tuple(f"m{i}_" for i in range(12)))}
    gate = require_scoped_match(scoped, Path(source["flow_root"]))
    combined = []
    for level0, item in enumerate(evidence):
        require(item["source_state"] == source, "row source snapshots differ")
        require(item["level0"] == level0 and item["path_ids"] == list(range(8 * level0, 8 * level0 + 8)),
                "row path coverage mismatch")
        require(item["scope"] == "TX_only_raw_doorbell_M0_M1_M2_M3_two_level_path_row",
                "unexpected row scope")
        frames_path = rows_dir / f"level0-{level0}" / "frames.tsv"
        require(hashlib.sha256(frames_path.read_bytes()).hexdigest() == item["frames_sha256"],
                "row frames hash mismatch")
        with frames_path.open() as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        require(len(rows) == item["frame_count"], "row frame count mismatch")
        for index, row in enumerate(rows):
            frame = bytes.fromhex(row["frame_hex"])
            path_id = int(row["expected_path"])
            require(path_id // 8 == level0 and 0 <= path_id % 8 < 8, "bad two-level path ID")
            require(int.from_bytes(frame[30:34], "big") == 0x0A800000 + path_id,
                    "frame destination does not match path ID")
            require(int(row["channel"]) == path_id % 4, "frame channel mismatch")
            require(checksum_ok(frame), "bad frame IPv4 checksum")
            require(hashlib.sha256(frame).hexdigest() == item["packets"][index]["frame_sha256"],
                    "packet hash mismatch")
            combined.append((len(combined), row))
    require({int(row["expected_path"]) for _, row in combined} == set(range(64)),
            "combined export does not cover all 64 paths")
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "frames.tsv").open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("id", "time_ps", "channel", "expected_path", "frame_hex"))
        for index, row in combined:
            writer.writerow((index, row["time_ps"], row["channel"], row["expected_path"], row["frame_hex"]))
    with (args.output / "routes.tsv").open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("destination_ipv4_uint", "path_index"))
        for path_id in range(64):
            writer.writerow((0x0A800000 + path_id, path_id))
    summary = {"scope": "TX_only_raw_doorbell_M0_M1_M2_M3_64_two_level_paths",
               "source_state": source, "scoped_source": scoped, "scoped_gate": gate,
               "path_id_encoding": "pathId = 8 * level0 + level1", "frame_count": len(combined),
               "level0_frame_counts": [item["frame_count"] for item in evidence],
               "checks": ["eight_independent_raw_doorbell_row_exports", "all_64_path_ids",
                          "per_frame_independent_oracle", "destination_channel_checksum_hash_recheck"],
               "limitations": ["no experimental-wire RX", "eight explicit EV rows across resets",
                               "not 64 simultaneous EV candidates", "no congestion closed loop or performance claim"],
               "artifacts_sha256": {name: hashlib.sha256((args.output / name).read_bytes()).hexdigest()
                                    for name in ("frames.tsv", "routes.tsv")}}
    (args.output / "evidence.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"status": "PASS", "frame_count": 64, "scoped_gate": gate}, indent=2))


if __name__ == "__main__":
    main()
