"""Small shared sealing and integrity checks for experiment-local functional scans."""
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seal(run, manifest):
    # Freeze every declared source, not just a fingerprint of a moving tree.
    for relative, expected in manifest["provenance"].items():
        source = ROOT/relative
        if digest(source) != expected:
            raise RuntimeError(f"source changed during experiment: {relative}")
        dest = run/"source"/relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
    files = [p for p in run.rglob("*") if p.is_file() and (
        p.suffix in (".bsv", ".v", ".py", ".xml", ".json", ".log")
        and p.name not in ("manifest.json", "independent-validation.json", "artifacts.json"))]
    manifest["artifacts"] = {str(p.relative_to(run)): digest(p) for p in sorted(files)}
    manifest["timing"] = "NOT_RUN"
    (run/"manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n")


def check_integrity(run, manifest, errors):
    if not manifest.get("artifacts"):
        errors.append("missing sealed artifact hashes")
    for relative, expected in manifest.get("artifacts", {}).items():
        path = run/relative
        if not path.is_file() or digest(path) != expected:
            errors.append(f"artifact fingerprint mismatch: {relative}")
    for relative, expected in manifest.get("provenance", {}).items():
        path = run/"source"/relative
        if not path.is_file() or digest(path) != expected:
            errors.append(f"source snapshot fingerprint mismatch: {relative}")
