"""Canonical active-source fingerprint shared by RTL and co-simulation runners."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path


def flow_root() -> Path:
    override = os.environ.get("FLOW_ROOT")
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parents[3]


def source_state(root: Path | None = None) -> dict:
    root = Path(root).resolve() if root is not None else flow_root()
    paths = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    ).decode().split("\0")
    files = {}
    for name in sorted(set(paths) - {""}):
        relative = Path(name)
        if any(part.startswith("build") for part in relative.parts):
            continue
        active = relative.parts[0] in {"shared", "integrations", "retx_runtime", "experiments", "experiment-design"} or relative.parts[0].startswith(tuple(f"m{i}_" for i in range(12)))
        if not active or not (relative.suffix in {".bsv", ".py", ".mk", ".json", ".sha256", ".v", ".sv", ".sh", ".ys", ".sby", ".tcl"} or relative.name == "Makefile"):
            continue
        path = root / relative
        if path.is_file():
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not files:
        raise RuntimeError(f"No active local RTL/model sources found: {root}")
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {
        "flow_root": str(root),
        "git_commit": subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip(),
        "git_status": subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"], text=True).splitlines(),
        "source_sha256": digest,
        "files": files,
    }


def require_source_match(expected: dict, actual: dict) -> None:
    if expected["flow_root"] != actual["flow_root"] or expected["source_sha256"] != actual["source_sha256"]:
        changed = sorted(name for name in set(expected["files"]) | set(actual["files"]) if expected["files"].get(name) != actual["files"].get(name))
        raise RuntimeError("Local RTL/models changed since TX export; rerun tx: " + ", ".join(changed[:10]))
