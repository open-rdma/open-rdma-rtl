#!/usr/bin/env python3
"""Run one E2 continuous/reliability case with immutable per-run evidence.

The cocotb module lives under this experiment directory and imports the
production E2E TB/CPU.  All generated build products stay in this experiment's
build directory.  No production RTL or shared Makefile is modified.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "shared" / "python"),
                str(ROOT / "shared" / "generated" / "retx" / "python"),
                str(ROOT / "retx_runtime"),
                str(ROOT / "integrations" / "e2e" / "cocotb"),
                str(ROOT / "integrations" / "e2e" / "cocotb" / "tests"),
                str(EXPERIMENT / "cocotb")]

from openrdma_flow_tb.evidence import artifact, sha256_file, utc_now, write_json
from openrdma_flow_tb.provenance import source_state

PYTHON = "/home/ziheng/.venvs/rdma-cocotb2/bin/python3"
BSC = "/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc"
VERILATOR_DIR = "/home/ziheng/.local/opt/rdma-sim/bin"


def tool_versions() -> dict:
    def run(argv):
        result = subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=60)
        return {"argv": argv, "exit_code": result.returncode,
                "output": result.stdout[-8000:]}
    return {
        "python": run([PYTHON, "-c", "import sys,cocotb; print(sys.version); print('cocotb', cocotb.__version__)"]),
        "bsc": run([BSC, "-help"]),
        "verilator": run([VERILATOR_DIR + "/verilator", "--version"]),
        "g++": run(["/usr/bin/g++", "--version"]),
    }


def harness_state() -> dict:
    names = [
        "integrations/e2e/tb/TestE2e.bsv", "integrations/e2e/src",
        "integrations/e2e/cocotb/e2e_cpu.py",
        "integrations/e2e/cocotb/e2e_layouts.py",
        "integrations/e2e/cocotb/tests/test_e2e.py",
        "retx_runtime/runtime.py", "shared/bsv", "shared/python/openrdma_flow_tb",
        "experiments/reliability/cocotb",
        "experiments/reliability/run_case.py",
        "experiments/reliability/checker.py", "experiments/reliability/check_diagnostic.py",
        "experiments/reliability/vpi", "experiments/reliability/build_m6_vpi.py",
    ]
    files = {}
    for name in names:
        path = ROOT / name
        candidates = sorted(p for p in path.rglob("*") if p.is_file()
                            and "__pycache__" not in p.parts) if path.is_dir() else [path]
        for item in candidates:
            files[str(item.relative_to(ROOT))] = sha256_file(item)
    import hashlib
    return {"sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
            "files": files}


def bsc_path() -> str:
    modules = {
        "m2_packet_assembly": "src", "m3_mrc_tx_scheduler": "src",
        "m4_rx_packet_buffer": "src", "m5_rx_packet_parser": "src",
        "m6_rx_rq_bitmap": "src", "m7_rx_dma_placement": "src",
        "m8_rx_ordered_queue": "src", "m9_retx_state_manager": "src",
        "m10_retx_report_engine": "src", "m11_retx_retry_engine": "src",
    }
    parts = [str(ROOT / "integrations/e2e/tb"), str(ROOT / "integrations/e2e/src"),
             str(ROOT / "integrations/rx/src"), str(ROOT / "integrations/retx/src")]
    parts += [str(ROOT / module / sub) for module, sub in modules.items()]
    parts += [str(ROOT / "shared/bsv/common"), str(ROOT / "shared/bsv/tx"),
              str(ROOT / "shared/bsv/rx"), str(ROOT / "shared/generated/retx/bsv")]
    return ":".join(parts) + ":+"


def compile_rtl(verilog_dir: Path, log_path: Path) -> None:
    verilog_dir.mkdir(parents=True, exist_ok=True)
    argv = [BSC, "-u", "-check-assert", "-warn-action-shadowing",
            "-warn-method-urgency", "-show-schedule", "-verilog", "-p", bsc_path(),
            "-bdir", str(verilog_dir), "-vdir", str(verilog_dir),
            "-info-dir", str(verilog_dir), "-g", "mkTestE2e",
            str(ROOT / "integrations/e2e/tb/TestE2e.bsv")]
    with log_path.open("w") as log:
        result = subprocess.run(argv, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"BSC failed ({result.returncode}); see {log_path}")


def manifest_status(oracle_status: str) -> str:
    """Map independent oracle status to the run-manifest schema enum."""
    return "FAILED" if oracle_status == "FAIL" else oracle_status


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--count", type=int, default=320)
    parser.add_argument("--seed", type=int, default=20261223)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--qp4", type=int, default=1,
                        help="legacy switch: 0 selects one QP, 1 selects two; prefer --qp-count")
    parser.add_argument("--qp-count", type=int, choices=(1, 2, 4), default=None)
    parser.add_argument("--all-sizes", action="store_true")
    parser.add_argument("--dma-delay", type=int, default=0)
    parser.add_argument("--report-delay", type=int, default=0)
    parser.add_argument("--response-delay", type=int, default=0)
    parser.add_argument("--runtime-delay-ns", type=int, default=0)
    parser.add_argument("--loss-interval", type=int, default=12)
    parser.add_argument("--initial-psn", type=lambda value: int(value, 0), default=0x100)
    parser.add_argument("--burst-size", type=int, default=3)
    parser.add_argument("--expected-incomplete", action="store_true")
    parser.add_argument("--notes", default="")
    parser.add_argument("--reuse-build", action="store_true",
                        help="reuse only the already compiled experiment-local C++ model")
    parser.add_argument("--fast-build", action="store_true",
                        help="set OPT_FAST=-O0 for experiment-local C++ model (simulation semantics unchanged)")
    parser.add_argument("--build-only", action="store_true",
                        help="compile experiment-local model but do not run a cocotb case")
    parser.add_argument("--m6-trace", action="store_true",
                        help="build/run experiment-local direct-root M6 trace shim (separate binary)")
    parser.add_argument("--trace-max-changes", type=int, default=20_000,
                        help="hard cap on changed M6 samples; opt-in trace only")
    parser.add_argument("--watchdog-seconds", type=int, default=120,
                        help="hard wall-clock watchdog for all --reuse-build simulations")
    args = parser.parse_args()
    if args.scenario == "negative_no_retry" and not args.expected_incomplete:
        parser.error("negative_no_retry requires --expected-incomplete")
    if args.m6_trace and (args.build_only or not args.reuse_build):
        parser.error("build normal model first, then build_m6_vpi.py; trace requires --reuse-build")
    if args.watchdog_seconds <= 0 or args.trace_max_changes <= 0:
        parser.error("watchdog and trace cap must be positive")

    run_dir = ROOT / "results/experiments/E2" / args.run_id
    if run_dir.exists():
        raise FileExistsError(run_dir)
    (run_dir / "logs").mkdir(parents=True)
    (run_dir / "source-snapshot").mkdir()
    started = time.monotonic()
    source = source_state(ROOT)
    harness = harness_state()
    tools = tool_versions()
    tools["verilator_helper"] = {
        "path": str(ROOT / "shared/tools/verilator_helpers/python3"),
        "sha256": sha256_file(ROOT / "shared/tools/verilator_helpers/python3"),
        "purpose": "isolated Python 3.13 for Verilator make helpers; cocotb remains Python 3.10",
    }
    write_json(run_dir / "source-manifest.json", source)
    write_json(run_dir / "tools.json", tools)
    write_json(run_dir / "harness-manifest.json", harness)
    for rel in harness["files"]:
        src = ROOT / rel
        dst = run_dir / "source-snapshot" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    trace_build = EXPERIMENT / ("build/m6-vpi" if args.m6_trace else "build/cocotb/verilator")
    qp_count = args.qp_count if args.qp_count is not None else (2 if args.qp4 else 1)
    cfg = {
        "count": args.count, "scenario": args.scenario, "seed": args.seed,
        "qps": [7, 11, 19, 23][:qp_count], "sizes": [64, 128, 1024, 5120] if args.all_sizes else [128],
        "initial_psn": args.initial_psn, "qp_slots": [3, 5, 9, 17, 33][:qp_count],
        "checkpoint_messages": 64, "pmtu": 0,
        "dma_latency_cycles": args.dma_delay,
        "report_delay_cycles": args.report_delay,
        "response_delay_cycles": args.response_delay,
        "runtime_delay_ns": args.runtime_delay_ns, "timeout_ns": 64000,
        "cpp_optimization": "not-rebuilt; compiled_model SHA is authoritative" if args.reuse_build else ("O0-system-gcc" if args.fast_build else "Os"),
        "cxx": "not-rebuilt" if args.reuse_build else ("/usr/bin/g++" if args.fast_build else "verilator-default"),
        "loss_interval": args.loss_interval, "burst_size": args.burst_size,
        "all_sizes": args.all_sizes,
        "timeout_ns_per_message": 2_000_000,
        "source_boundary": "M2 ingress to M3/M4-M11; not M0/M1 raw doorbell",
        "m6_internal_trace": args.m6_trace,
        "m6_trace_build_dir": str(trace_build.relative_to(ROOT)),
        "m6_trace_max_changes": args.trace_max_changes,
        "trace_watchdog_seconds": args.watchdog_seconds,
        "m6_trace_time_unit": "2 ns model cycles; sc_time_stamp ps / 2000",
    }
    trace_build = EXPERIMENT / ("build/m6-vpi" if args.m6_trace else "build/cocotb/verilator")
    status = "EXPECTED_INCOMPLETE" if args.expected_incomplete else "RUNNING"
    manifest = {
        "schema_version": 1, "run_id": args.run_id, "experiment_id": "E2",
        "case_id": args.scenario, "status": status, "created_utc": utc_now(),
        "evidence_level": "RTL-loopback",
        "source": {"git_commit": source["git_commit"],
                   "git_dirty": bool(source["git_status"]),
                   "git_status": source["git_status"],
                   "active_source_sha256": source["source_sha256"], "files": source["files"]},
        "harness": {**harness, "snapshot_dir": "source-snapshot",
                    "active_source_snapshot": "source-manifest.json"},
        "tools": tools, "top": {"name": "mkTestE2e", "language": "BSV/Verilator"},
        "wire_profile": "WIRE_LEGACY_PRIVATE",
        "parameters": cfg,
        "workload": {"messages": args.count, "payload_sizes": cfg["sizes"],
                     "qps": len(cfg["qps"]), "qp_ids": cfg["qps"],
                     "seeds": [args.seed], "random_samples": 1, "seed_role": "payload generation; deterministic scenario"},
        "model_clock_period_ns": 2.0,
        "network": {"mode": "test_wire_loopback", "ns3_attached": False,
                    "paths": 1, "loss_rules": cfg["scenario"], "seed": args.seed},
        "measurement": {"warmup_messages": 0, "measurement_messages": args.count,
                        "drain_policy": "all M3 commits and terminal CQEs; final reports for all QPs",
                        "checkpoint_messages": 64},
        "artifacts": [artifact(run_dir / "source-manifest.json", run_dir),
                      artifact(run_dir / "tools.json", run_dir),
                      artifact(run_dir / "harness-manifest.json", run_dir)],
        "checker": {"version": "e2-independent-2", "result": "NOT_RUN"},
        "limitations": [
            "M0/M1 are outside mkTestE2e; doorbell_accepted/request_accepted denote M2 ingress equivalents.",
            "This is real M2-M11 RTL loopback, not ns-3 live co-simulation or network-to-sender closure.",
            "M9 release alone is not physical retirement; opt-in edge trace requires separate check_diagnostic.py validation. Reset is not exported.",
            "MRC experimental profile is not used by this legacy local RX path.",
        ],
        "notes": [args.notes] if args.notes else [],
    }
    write_json(run_dir / "manifest.json", manifest)
    write_json(run_dir / "config.json", cfg)
    env = dict(os.environ)
    env.update(PYTHONPATH=":".join(sys.path[:7]), FLOW_ROOT=str(ROOT), BSC=BSC,
               PATH=str(ROOT / "shared/tools/verilator_helpers") + ":" + VERILATOR_DIR + ":" + env["PATH"],
               RETX_GENERATED_DIR=str(ROOT / "shared/generated/retx"), E2_RUN_DIR=str(run_dir),
               E2_SCENARIO=args.scenario, E2_COUNT=str(args.count), E2_SEED=str(args.seed),
               E2_INITIAL_PSN=str(args.initial_psn),
               E2_QP4=str(args.qp4), E2_QP_COUNT=str(qp_count),
               E2_ALL_SIZES="1" if args.all_sizes else "0",
               E2_DMA_DELAY=str(args.dma_delay), E2_REPORT_DELAY=str(args.report_delay),
               E2_RESPONSE_DELAY=str(args.response_delay),
               E2_RUNTIME_DELAY_NS=str(args.runtime_delay_ns),
               E2_LOSS_INTERVAL=str(args.loss_interval), E2_BURST_SIZE=str(args.burst_size),
               E2_M6_TRACE="1" if args.m6_trace else "0",
               E2_M6_TRACE_PATH=str(run_dir / "m6-internal.jsonl"),
               E2_M6_TRACE_MAX_CHANGES=str(args.trace_max_changes),
               E2_REPLAY_TRACE_PATH=str(run_dir / "replay-lifecycle.jsonl"),
               E2_SCAN_TRACE_PATH=str(run_dir / "m6-scan.jsonl"))
    if args.fast_build:
        env["CXX"] = "/usr/bin/g++"
        env["OPT_FAST"] = "-O0"
    sim_log = run_dir / "logs/cocotb.log"
    exit_code = None
    try:
        # Force rebuild into an experiment-local directory; the existing E2E
        # production build is never cleaned or overwritten.
        if args.build_only:
            trace = args.m6_trace
            compile_rtl(EXPERIMENT / "build/verilog", run_dir / "logs/bsc.log")
            from cocotb_tools.runner import get_runner
            library = Path(BSC).resolve().parent.parent / "lib/Verilog"
            primitives = [library / name for name in
                          ("FIFO1.v", "FIFO2.v", "SizedFIFO.v", "RevertReg.v", "RegFile.v", "BRAM1.v", "BRAM2.v")
                          if (library / name).is_file()]
            runner = get_runner("verilator")
            runner.build(sources=[*primitives, *sorted((EXPERIMENT / "build/verilog").glob("*.v"))],
                         hdl_toplevel="mkTestE2e", build_dir=trace_build,
                         build_args=["--Wno-fatal", "--timing", "--public-flat-rw"] +
                                     (["-CFLAGS", "-O0"] if args.fast_build else []), always=True,
                         timescale=("1ns", "1ps"), waves=False)
            if trace:
                subprocess.run([PYTHON, str(EXPERIMENT / "build_m6_vpi.py")], check=True)
            makefile = trace_build / "Vtop.mk"
            make_args = ["-f", "Vtop.mk", "-j8"]
            if args.fast_build:
                text = makefile.read_text().replace("$(OPT_FAST)  -c", "$(OPT_FAST) -O0 -c")
                makefile.write_text(text)
                (makefile.parent / "Vtop__pch.h").touch()
                make_args += ["CXX=/usr/bin/g++", "OPT_FAST=-O0",
                              "Vtop__pch.h.fast.gch", "Vtop__pch.h.slow.gch"]
            build_env = {**os.environ, "PATH": VERILATOR_DIR + ":" + os.environ["PATH"]}
            subprocess.run(["make", *make_args], cwd=makefile.parent, env=build_env, check=True)
            subprocess.run(["make", *make_args[:4]] +
                           (["CXX=/usr/bin/g++", "OPT_FAST=-O0"] if args.fast_build else []),
                           cwd=makefile.parent, env=build_env, check=True)
            print(f"built {trace_build / 'mkTestE2e'}")
            return 0
        if args.reuse_build:
            binary = trace_build / "mkTestE2e"
            if not binary.is_file():
                raise RuntimeError("missing experiment-local compiled model")
            (run_dir / "logs/bsc.log").write_text("SKIPPED: reuse experiment-local model\n")
            manifest["compiled_model"] = {"path": str(binary), "sha256": sha256_file(binary),
                                          "reused": True}
            write_json(run_dir / "manifest.json", manifest)
            from openrdma_flow_tb.sim.runner import validate_results
            watchdog = ["timeout", "--signal=TERM", "--kill-after=5s",
                        f"{args.watchdog_seconds}s"]
            code = ("from cocotb_tools.runner import get_runner; "
                    "r=get_runner('verilator'); r.verbose=True; "
                    "r.test(test_module='tests.test_continuous',hdl_toplevel='mkTestE2e',"
                    "hdl_toplevel_lang='verilog',"
                    f"test_dir={str(EXPERIMENT / 'cocotb')!r},build_dir={str(trace_build)!r},"
                    f"results_xml={str(run_dir / 'logs/results.xml')!r},"
                    "timescale=('1ns','1ps'),waves=False)")
            with sim_log.open("w") as log:
                result = subprocess.run([*watchdog, PYTHON, "-c", code], cwd=ROOT,
                                        env=env, stdout=log, stderr=subprocess.STDOUT)
            exit_code = result.returncode
            if exit_code:
                raise RuntimeError(f"watchdog/runner exited {exit_code}; see {sim_log}")
            validate_results(run_dir / "logs/results.xml", "short")
        else:
            compile_rtl(EXPERIMENT / "build/verilog", run_dir / "logs/bsc.log")
            argv = [PYTHON, "-m", "openrdma_flow_tb.sim.runner",
                    "--project-root", str(EXPERIMENT), "--config", str(EXPERIMENT / "cocotb/sim_config.py"),
                    "--target", "e2", "--suite", "short"]
            with sim_log.open("w") as log:
                result = subprocess.run(argv, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
            exit_code = result.returncode
    except Exception as exc:
        # Preserve exit code (including watchdog 124) and original output.
        # A separate exception artifact cannot erase simulation evidence.
        import traceback
        (run_dir / "logs/runner-exception.log").write_text(
            f"runner exception: {exc}\n" + traceback.format_exc())
        with sim_log.open("a") as log:
            log.write("\n=== DRIVER EXCEPTION (original simulation log preserved above) ===\n")
            log.write(f"{exc}\n")
    junit = EXPERIMENT / "build/cocotb/verilator/results-e2-short.xml"
    if (run_dir / "logs/results.xml").is_file():
        junit_ok = False  # already written directly by runner.test
    elif junit.is_file():
        shutil.copy2(junit, run_dir / "logs/results.xml")
    else:
        junit_ok = False
    if (run_dir / "logs/results.xml").is_file():
        import xml.etree.ElementTree as ET
        root = ET.parse(run_dir / "logs/results.xml").getroot()
        cases = root.findall(".//testcase")
        junit_ok = bool(cases) and not any(root.findall(".//" + tag) for tag in ("failure", "error", "skipped"))
    observed_path = run_dir / "observed.json"
    observed = json.loads(observed_path.read_text()) if observed_path.is_file() else {}
    # The independent checker is the only authority for final status.  This
    # driver records process/JUnit evidence but never promotes a run to PASS.
    manifest["status"] = "UNVALIDATED"
    manifest["completed_utc"] = utc_now()
    manifest["wall_seconds"] = time.monotonic() - started
    manifest["process_exit_code"] = exit_code
    manifest["junit_pass"] = junit_ok
    manifest["observed_completed_messages"] = observed.get("completed")
    manifest["checker"]["result"] = "NOT_RUN"
    write_json(run_dir / "manifest.json", manifest)
    # Run the independent checker as a separate process.  It consumes only
    # manifest/events and archived source/harness evidence, and is the sole
    # authority that can promote UNVALIDATED to PASS/EXPECTED_INCOMPLETE/FAIL.
    checker_argv = [PYTHON, str(EXPERIMENT / "checker.py"), str(run_dir)]
    checker_env = {**os.environ, "PYTHONPATH": str(ROOT / "shared/python")}
    with (run_dir / "logs/checker.log").open("w") as log:
        checked = subprocess.run(checker_argv, cwd=ROOT, env=checker_env,
                                 stdout=log, stderr=subprocess.STDOUT)
    try:
        oracle = json.loads((run_dir / "oracle.json").read_text())
    except Exception:
        oracle = {"status": "FAIL", "errors": ["checker produced no oracle.json"]}
    final_status = oracle.get("status", "FAIL") if checked.returncode == 0 else "FAIL"
    if final_status not in {"PASS", "EXPECTED_INCOMPLETE", "FAIL"}:
        final_status = "FAIL"
    # run_manifest.schema uses FAILED for a failed run; the independent
    # oracle's semantic status remains FAIL in oracle.json/validation.json.
    manifest["status"] = manifest_status(final_status)
    manifest["oracle_status"] = final_status
    manifest["checker"] = {"version": "e2-independent-2", "result": final_status,
                           "command": checker_argv, "exit_code": checked.returncode,
                           "errors": oracle.get("errors", [])}
    write_json(run_dir / "manifest.json", manifest)
    write_json(run_dir / "validation.json", {
        "checker_version": "e2-independent-2", "status": final_status,
        "errors": oracle.get("errors", []), "oracle": oracle,
        "process_exit_code": exit_code, "junit_pass": junit_ok,
        "independent_checker_exit_code": checked.returncode,
    })
    write_json(run_dir / "summary.json", {
        "run_id": args.run_id, "case_id": args.scenario, "status": final_status,
        "accepted_messages": oracle.get("accepted_messages"),
        "completed_messages": oracle.get("completed_messages"),
        "network_drops": oracle.get("network_drops"),
        "retry_commits": oracle.get("retry_commits"),
        "release_records": oracle.get("release_records"),
        "errors": oracle.get("errors", []), "limitations": oracle.get("limitations", []),
    })
    print(json.dumps({"run_dir": str(run_dir), "status": final_status,
                      "process_exit_code": exit_code, "junit_pass": junit_ok,
                      "checker_exit_code": checked.returncode,
                      "wall_seconds": manifest["wall_seconds"]}, indent=2))
    return 0 if final_status in {"PASS", "EXPECTED_INCOMPLETE"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
