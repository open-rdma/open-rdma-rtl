#!/usr/bin/env python3
"""Scoped provenance gate for E2-MP without weakening canonical source checks.

The canonical source_state intentionally hashes every tracked/untracked active
file, including unrelated experiment-local Python. E2-MP may proceed only when
all production/shared/integration/retx-runtime files are byte-identical to the
RTL export. Differences in the global fingerprint must be confined to unrelated
experiment-local paths; they are recorded, never hidden. The E2-MP network harness
is frozen separately before network execution.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from openrdma_flow_tb.provenance import source_state

PRODUCTION_ROOTS = ("shared", "integrations", "retx_runtime")


def scoped_source_state(root: Path) -> dict:
    state = source_state(root)
    files = {name: digest for name, digest in state["files"].items()
             if name.startswith(PRODUCTION_ROOTS) or name.startswith(tuple(f"m{i}_" for i in range(12)))}
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"production_source_sha256": digest, "files": files,
            "global_source_sha256": state["source_sha256"]}


def unrelated_experiment_path(name: str) -> bool:
    # All experiment-local evidence/harness files are outside the DUT dependency
    # closure. E2-MP's own network harness is fingerprinted independently by the
    # runner before any case executes; production/shared changes always fail.
    return name.startswith("experiments/")


EXTENSION_ALLOWED_DIFFERENCES = {
    "shared/tools/acceptance_inventory.py",
    "shared/tools/tests/test_acceptance_inventory.py",
}


def require_recorded_extension_match(expected: dict, root: Path) -> dict:
    """Recorded E2-MP fault-extension gate; never rewrites historical evidence.

    The baseline gate remains strict. This extension may differ only in the two
    coordinator-approved evidence-inventory tools, which are not imported by the
    RTL export, routed64/common network harness, fork, or checker. Every actual
    M0-M3/shared/integration/retx-runtime dependency must remain byte-identical.
    """
    actual = scoped_source_state(root)
    expected_files = expected.get("files", {})
    changed = sorted(name for name in set(expected_files) | set(actual["files"])
                     if expected_files.get(name) != actual["files"].get(name))
    disallowed = [name for name in changed if name not in EXTENSION_ALLOWED_DIFFERENCES]
    if disallowed:
        raise RuntimeError("E2-MP extension dependency changed outside recorded allowance: " +
                           ", ".join(disallowed[:20]))
    global_expected = expected.get("global_source_sha256")
    global_current = actual["global_source_sha256"]
    current_global = source_state(root)
    expected_global = expected.get("global_files", {})
    global_changes = sorted(name for name in set(expected_global) | set(current_global["files"])
                            if expected_global.get(name) != current_global["files"].get(name))
    non_experiment = [name for name in global_changes if not unrelated_experiment_path(name)]
    disallowed_global = [name for name in non_experiment if name not in EXTENSION_ALLOWED_DIFFERENCES]
    if disallowed_global:
        raise RuntimeError("E2-MP extension global fingerprint has unrecorded changes: " +
                           ", ".join(disallowed_global[:20]))
    return {
        "status": "PASS",
        "scope": "recorded_E2_MP_fault_extension_dependency_gate",
        "production_source_sha256_export": expected.get("production_source_sha256"),
        "production_source_sha256_current": actual["production_source_sha256"],
        "changed_production_dependencies": [
            {"path": name, "export_sha256": expected_files.get(name),
             "current_sha256": actual["files"].get(name)} for name in changed],
        "allowed_differences": sorted(EXTENSION_ALLOWED_DIFFERENCES),
        "global_source_sha256_export": global_expected,
        "global_source_sha256_current": global_current,
        "global_changes": global_changes,
        "rationale": "Only evidence inventory tooling may differ; actual M0-M3 TX RTL/export dependencies, shared runner/BFM/models, routed64/common harness, fork, and checker must be byte-identical. Historical baseline evidence is unchanged.",
    }


SUCCESSOR_ALLOWED_DIFFERENCES = EXTENSION_ALLOWED_DIFFERENCES | {
    "shared/tools/experiment.py",
    "shared/tools/tests/test_experiment_index.py",
}


def require_recorded_successor_match(expected: dict, root: Path) -> dict:
    """Successor-only gate for the two additional evidence-index tool changes.

    Historical extension gate and all historical evidence remain immutable.
    """
    actual = scoped_source_state(root)
    expected_files = expected.get("files", {})
    changed = sorted(name for name in set(expected_files) | set(actual["files"])
                     if expected_files.get(name) != actual["files"].get(name))
    disallowed = [name for name in changed if name not in SUCCESSOR_ALLOWED_DIFFERENCES]
    if disallowed:
        raise RuntimeError("E2-MP successor dependency changed outside recorded allowance: " +
                           ", ".join(disallowed[:20]))
    current_global = source_state(root)
    expected_global = expected.get("global_files", {})
    global_changes = sorted(name for name in set(expected_global) | set(current_global["files"])
                            if expected_global.get(name) != current_global["files"].get(name))
    disallowed_global = [name for name in global_changes
                         if not unrelated_experiment_path(name) and name not in SUCCESSOR_ALLOWED_DIFFERENCES]
    if disallowed_global:
        raise RuntimeError("E2-MP successor global fingerprint has unrecorded changes: " +
                           ", ".join(disallowed_global[:20]))
    return {
        "status": "PASS", "scope": "recorded_E2_MP_fault_successor_dependency_gate",
        "production_source_sha256_export": expected.get("production_source_sha256"),
        "production_source_sha256_current": actual["production_source_sha256"],
        "changed_production_dependencies": [
            {"path": name, "export_sha256": expected_files.get(name),
             "current_sha256": actual["files"].get(name)} for name in changed],
        "allowed_differences": sorted(SUCCESSOR_ALLOWED_DIFFERENCES),
        "global_source_sha256_export": expected.get("global_source_sha256"),
        "global_source_sha256_current": current_global["source_sha256"],
        "global_changes": global_changes,
        "rationale": "Successor-only recorded allowance: evidence inventory/index tooling does not affect RTL export, routed64/common harness, fork, or checker. Historical gate/evidence unchanged.",
    }


def require_scoped_match(expected: dict, root: Path) -> dict:
    actual = scoped_source_state(root)
    if expected.get("production_source_sha256") != actual["production_source_sha256"]:
        expected_files = expected.get("files", {})
        changed = sorted(name for name in set(expected_files) | set(actual["files"])
                         if expected_files.get(name) != actual["files"].get(name))
        raise RuntimeError("E2-MP production/shared/integration dependency changed since export: " +
                           ", ".join(changed[:20]))
    global_expected = expected.get("global_source_sha256")
    global_actual = actual["global_source_sha256"]
    differences = []
    if global_expected != global_actual:
        current_global = source_state(root)
        expected_files = expected.get("global_files", {})
        differences = sorted(name for name in set(expected_files) | set(current_global["files"])
                             if expected_files.get(name) != current_global["files"].get(name))
        if not differences or any(not unrelated_experiment_path(name) for name in differences):
            raise RuntimeError("E2-MP global fingerprint differs outside unrelated experiment-local paths: " +
                               ", ".join(differences[:20]))
    return {"status": "PASS", "scope": "production_shared_integrations_retx_runtime_byte_identical",
            "production_source_sha256": actual["production_source_sha256"],
            "export_global_source_sha256": global_expected,
            "current_global_source_sha256": global_actual,
            "allowed_global_differences": differences,
            "policy": "Unrelated experiment-local differences are recorded; any DUT/dependency difference fails closed"}
