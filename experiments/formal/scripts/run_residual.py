#!/usr/bin/env python3
"""Immutable successor runners for E4 residual bounded evidence.

Only experiment-local harnesses or generated-Verilog copies are changed. The
runner refuses to overwrite any proof or artifact. Full M9 is never invoked.
"""
import argparse
import hashlib
import json
import pathlib
import re
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parents[3]
FORMAL = ROOT / "experiments/formal"
OUT = ROOT / "results/experiments/E4"
LIB = pathlib.Path("/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog")
YOSYS = "/usr/bin/yosys"


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def status_of(text):
    if "SAT proof finished - no model found: SUCCESS!" in text:
        return "SUCCESS"
    if "SAT proof finished - model found: FAIL!" in text or "proof did fail" in text:
        return "FAIL"
    if "ERROR:" in text:
        return "ERROR"
    return "UNKNOWN"


def relevant_fail(text):
    return status_of(text) == "FAIL" and bool(
        re.search(r"\$formal\$.*e4_[A-Za-z0-9_]+\.v:[0-9]+\$[0-9]+_CHECK", text)
    )


def run_yosys(directory, reads, top, seq, constraints, expect_fail=False):
    directory.mkdir(parents=True, exist_ok=True)
    command = "".join(f"read_verilog -sv -formal {p}\n" for p in reads)
    command += (
        f"prep -top {top}\n"
        "flatten\n"
        "async2sync\n"
        "opt\n"
        "memory_map\n"
        f"sat -{'verify ' if expect_fail else ''}-prove-asserts -set-assumes "
        f"-seq {seq} -set-init-zero {' '.join(constraints)} -show-inputs -show-regs\n"
    )
    (directory / "yosys-command.txt").write_text(command)
    (directory / "input-sha256.txt").write_text(
        "".join(f"{sha(p)}  {p}\n" for p in reads)
    )
    (directory / "tool-versions.txt").write_text("yosys=0.9\n")
    started = time.monotonic()
    process = subprocess.run(
        [YOSYS, "-Q", "-T", "-p", command],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=300,
        check=False,
    )
    (directory / "proof.log").write_text(process.stdout)
    status = status_of(process.stdout)
    (directory / "status.txt").write_text(status + "\n")
    (directory / "process-status.txt").write_text(
        f"exit_code={process.returncode}\nelapsed_seconds={time.monotonic()-started:.3f}\n"
    )
    return {
        "status": status,
        "exit_code": process.returncode,
        "log": str(directory / "proof.log"),
        "relevant_counterexample": relevant_fail(process.stdout),
    }


DECODER_INPUTS = [FORMAL / "build/mkE4Decoder.v", LIB / "FIFO2.v"]


def build_witness(spec, directory):
    directory.mkdir(parents=True, exist_ok=True)
    source = ROOT / spec["base_harness"]
    base = source.read_text()
    source_hash = sha(source)
    mutation = spec["mutation"]
    if mutation["kind"] == "replace":
        assert base.count(mutation["old"]) == 1, (spec["name"], "pattern count")
        text = base.replace(mutation["old"], mutation["new"], 1)
    elif mutation["kind"] == "append":
        text = base.replace("endmodule\n", mutation["text"] + "\nendmodule\n", 1)
    else:
        raise ValueError(mutation)
    harness = directory / "harness.v"
    harness.write_text(text)
    (directory / "mutation.diff").write_text(
        "--- a/" + str(source.relative_to(ROOT)) + "\n+++ b/harness.v\n" + mutation["text"]
        if mutation["kind"] == "append" else
        "--- a/" + str(source.relative_to(ROOT)) + "\n+++ b/harness.v\n@@\n-"
        + mutation["old"] + "\n+" + mutation["new"] + "\n"
    )
    (directory / "mutation-metadata.json").write_text(
        json.dumps(
            {
                "source_harness": str(source.relative_to(ROOT)),
                "source_sha256": source_hash,
                "mutated_sha256": sha(harness),
                "kind": mutation["kind"],
                "purpose": spec["purpose"],
            },
            indent=2,
        ) + "\n"
    )
    return harness


def decoder_specs():
    common = """always @* begin
 if(sampled && prev_rst && RST_N) begin
  assert(accepted>=1);
  assert(delivered>=1);
  assert(out_valid);
  if(delivered==0) begin
   assert(EN_out);
   assert(RDY_out);
   assert(out_value==scoreboard[0]);
  end
 end
end
"""
    pure = """always @* begin
 if(sampled && prev_rst && RST_N && delivered==0) begin
  assume(EN_out);
  assume(RDY_out);
  assume(out_valid);
  assert(out_value==scoreboard[0]);
 end
 if(sampled && prev_rst && RST_N && delivered>=1) assert(1'b1);
end
"""
    accepted = """always @* begin
 if(sampled && prev_rst && RST_N && accepted>=1 && delivered==0) begin
  assume(EN_out);
  assume(RDY_out);
  assume(out_valid);
  assert(out_value==scoreboard[0]);
 end
 if(sampled && prev_rst && RST_N && accepted>=1 && delivered>=1) assert(1'b1);
end
"""
    return [
        {
            "name": "P1Y",
            "depth": 20,
            "base_harness": "results/experiments/E4/formal/P1G/20/harness.v",
            "purpose": "Accepted+delivered reachability; combinational current-cycle input schedule asserts existing scoreboard checks, response visibility, and first accepted payload.",
            "mutation": {"kind": "append", "text": common},
        },
        {
            "name": "P1Z",
            "depth": 20,
            "base_harness": "results/experiments/E4/formal/P1G/20/harness.v",
            "purpose": "Accepted+delivered reachability with current-cycle assumptions: force ready/valid and EN_out only at the first delivery (delivered==0), not throughout the active run.",
            "mutation": {
                "kind": "replace",
                "old": "always @* begin\n assume(legal);",
                "new": "always @* begin\n assume(legal);\n if(sampled && prev_rst && RST_N && delivered==0) begin\n  assume(EN_out);\n  assume(RDY_out);\n  assume(out_valid);\n end",
            },
        },
        {
            "name": "P1AB",
            "depth": 20,
            "base_harness": "results/experiments/E4/formal/P1G/20/harness.v",
            "purpose": "Pure delivered reachability under current-cycle first-delivery assumptions; accepted is not constrained. Reachability is proven by counterexample absence under the conjunction with scoreboard checks, not by Yosys printing a witness.",
            "mutation": {"kind": "append", "text": pure},
        },
        {
            "name": "P1AC",
            "depth": 20,
            "base_harness": "results/experiments/E4/formal/P1G/20/harness.v",
            "purpose": "Accepted+delivered reachability under current-cycle first-delivery assumptions gated on accepted>=1. Accepted is reachable from the handshake scoreboard; first delivery is forced only after acceptance.",
            "mutation": {"kind": "append", "text": accepted},
        },
    ]


def run_decoder_witnesses():
    return [run_decoder_witness(spec) for spec in decoder_specs()]


def run_decoder_mutations():
    return [run_decoder_mutation(spec) for spec in decoder_mutation_specs()]


def decoder_mutation_specs():
    return [
        {
            "property": "P1F",
            "name": "duplicate-enqueue-fire",
            "base": "results/experiments/E4/formal/P1F/20/harness.v",
            "file": "mkE4Decoder.v",
            "old": "assign dut_doorbellQ$ENQ = EN_doorbellIn_enq ;",
            "new": "assign dut_doorbellQ$ENQ = EN_doorbellIn_enq || (dut_doorbellQ$EMPTY_N && dut_doorbellQ_first_BITS_15_TO_8_EQ_8_AND_dut__ETC___d33);",
        },
        {
            "property": "P1S",
            "name": "duplicate-enqueue-fire",
            "base": "results/experiments/E4/formal/P1S/20/harness.v",
            "file": "mkE4Decoder.v",
            "old": "assign dut_doorbellQ$ENQ = EN_doorbellIn_enq ;",
            "new": "assign dut_doorbellQ$ENQ = EN_doorbellIn_enq || (dut_doorbellQ$EMPTY_N && dut_doorbellQ_first_BITS_15_TO_8_EQ_8_AND_dut__ETC___d33);",
        },
        {
            "property": "P1G",
            "name": "payload-duplication-bitflip",
            "base": "results/experiments/E4/formal/P1G/20/harness.v",
            "file": "mkE4Decoder.v",
            "old": "assign decodedOut_first = dut_decodedQ$D_OUT ;",
            "new": "assign decodedOut_first = {dut_decodedQ$D_OUT[87:65], ~dut_decodedQ$D_OUT[64], dut_decodedQ$D_OUT[63:0]};",
        },
    ]


def run_decoder_mutations():
    results = []
    for spec in decoder_mutation_specs():
        property_id = spec["property"]
        directory = OUT / "mutations" / f"{property_id}-residual-{spec['name']}"
        directory.mkdir(parents=True, exist_ok=True)
        source = FORMAL / "build" / spec["file"]
        text = source.read_text()
        assert text.count(spec["old"]) == 1
        mutated = directory / "mutated.v"
        mutated.write_text(text.replace(spec["old"], spec["new"], 1))
        (directory / "mutation.diff").write_text(
            f"--- a/{spec['file']}\n+++ b/mutated.v\n@@\n-{spec['old']}\n+{spec['new']}\n"
        )
        (directory / "mutation-metadata.json").write_text(
            json.dumps(
                {
                    "property": property_id,
                    "mutation": spec["name"],
                    "original": str(source.relative_to(ROOT)),
                    "original_sha256": sha(source),
                    "mutated_sha256": sha(mutated),
                    "base_harness": spec["base"],
                    "old": spec["old"],
                    "new": spec["new"],
                },
                indent=2,
            ) + "\n"
        )
        base = (ROOT / spec["base"]).read_text()
        harness = directory / "harness.v"
        harness.write_text(base)
        result = run_yosys(
            directory,
            [mutated, harness, LIB / "FIFO2.v"],
            "e4_doorbell",
            20,
            [
                "-set-at", "1", "RST_N", "0", "-set-at", "20", "RST_N", "1",
                "-set-at", "1", "EN_in", "0", "-set-at", "20", "EN_in", "0",
                "-set-at", "1", "EN_out", "0", "-set-at", "20", "EN_out", "0",
            ],
            expect_fail=True,
        )
        result.update({k: spec[k] for k in ("property", "name")})
        result["depth"] = 20
        result["proof_log"] = str(directory / "proof.log")
        results.append(result)
        print(json.dumps(result), flush=True)
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["witnesses", "mutations", "witness", "mutation"])
    parser.add_argument("--only")
    args = parser.parse_args()
    if args.mode in ("witnesses", "witness"):
        specs = decoder_specs()
        if args.only:
            specs = [s for s in specs if s["name"] == args.only]
        results = [run_decoder_witness(spec) for spec in specs]
    elif args.mode in ("mutations", "mutation"):
        specs = decoder_mutation_specs()
        if args.only:
            specs = [s for s in specs if f"{s['property']}-residual-{s['name']}" == args.only]
        results = [run_decoder_mutation(spec) for spec in specs]
    print(json.dumps(results, indent=2))


def run_decoder_witness(spec):
    directory = OUT / "formal" / spec["name"] / str(spec["depth"])
    harness = build_witness(spec, directory)
    result = run_yosys(
        directory,
        [*DECODER_INPUTS, harness],
        "e4_doorbell",
        spec["depth"],
        [
            "-set-at", "1", "RST_N", "0", "-set-at", str(spec["depth"]), "RST_N", "1",
            "-set-at", "1", "EN_in", "0", "-set-at", str(spec["depth"]), "EN_in", "0",
            "-set-at", "1", "EN_out", "0", "-set-at", str(spec["depth"]), "EN_out", "0",
        ],
        expect_fail=True,
    )
    result.update(spec)
    result["proof_log"] = str(directory / "proof.log")
    print(json.dumps(result), flush=True)
    return result


def run_decoder_mutation(spec):
    directory = OUT / "mutations" / f"{spec['property']}-residual-{spec['name']}"
    directory.mkdir(parents=True, exist_ok=True)
    source = FORMAL / "build" / spec["file"]
    text = source.read_text()
    assert text.count(spec["old"]) == 1
    mutated = directory / "mutated.v"
    mutated.write_text(text.replace(spec["old"], spec["new"], 1))
    (directory / "mutation.diff").write_text(
        f"--- a/{spec['file']}\n+++ b/mutated.v\n@@\n-{spec['old']}\n+{spec['new']}\n"
    )
    (directory / "mutation-metadata.json").write_text(
        json.dumps(
            {
                "property": spec["property"],
                "mutation": spec["name"],
                "original": str(source.relative_to(ROOT)),
                "original_sha256": sha(source),
                "mutated_sha256": sha(mutated),
                "base_harness": spec["base"],
                "old": spec["old"],
                "new": spec["new"],
            },
            indent=2,
        ) + "\n"
    )
    base = (ROOT / spec["base"]).read_text()
    harness = directory / "harness.v"
    harness.write_text(base)
    result = run_yosys(
        directory,
        [mutated, harness, LIB / "FIFO2.v"],
        "e4_doorbell",
        20,
        [
            "-set-at", "1", "RST_N", "0", "-set-at", "20", "RST_N", "1",
            "-set-at", "1", "EN_in", "0", "-set-at", "20", "EN_in", "0",
            "-set-at", "1", "EN_out", "0", "-set-at", "20", "EN_out", "0",
        ],
        expect_fail=True,
    )
    result.update({k: spec[k] for k in ("property", "name")})
    result["depth"] = 20
    result["proof_log"] = str(directory / "proof.log")
    print(json.dumps(result), flush=True)
    return result


if __name__ == "__main__":
    main()
