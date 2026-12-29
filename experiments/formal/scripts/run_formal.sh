#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
BSC="${BSC:-/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc}"
LIB=/home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog
YOSYS="${YOSYS:-/usr/bin/yosys}"
mkdir -p experiments/formal/build results/experiments/E4
FORMAL_OUTPUT_ROOT="${FORMAL_OUTPUT_ROOT:-results/experiments/E4}"
bsc() { "$BSC" -u -check-assert -warn-action-shadowing -warn-method-urgency -show-schedule -verilog -p "$1" -bdir experiments/formal/build -vdir experiments/formal/build -info-dir experiments/formal/build -g "$2" "$3"; }
bsc experiments/formal/src:m0_doorbell_analysis/src:shared/bsv/common:+ mkE4Decoder experiments/formal/src/E4M0Wrappers.bsv > experiments/formal/build/p1-bsc.log 2>&1
bsc experiments/formal/src:m0_doorbell_analysis/src:shared/bsv/common:+ mkE4QpState experiments/formal/src/E4M0Wrappers.bsv > experiments/formal/build/p2-bsc.log 2>&1
bsc experiments/formal/src:m8_rx_ordered_queue/src:shared/bsv/common:shared/bsv/rx:shared/bsv/tx:+ mkE4Ordered experiments/formal/src/E4M8Wrapper.bsv > experiments/formal/build/p3-bsc.log 2>&1
bsc experiments/formal/src:m9_retx_state_manager/src:shared/bsv/common:shared/generated/retx/bsv:+ mkE4ReplayLookup experiments/formal/src/E4M9Wrapper.bsv > experiments/formal/build/p4-lookup-bsc.log 2>&1
bsc experiments/formal/src:m9_retx_state_manager/src:shared/bsv/common:shared/generated/retx/bsv:+ mkE4SmallQueue3 experiments/formal/src/E4M9Wrapper.bsv > experiments/formal/build/p5-ring-bsc.log 2>&1
run() {
 local prop="$1" top="$2" depth="$3" inputs="$4"; shift 4
 local dir="$FORMAL_OUTPUT_ROOT/formal/$prop/$depth"; mkdir -p "$dir"
 if [[ -s "$dir/proof.log" ]]; then
  echo "Refusing to overwrite existing proof: $dir/proof.log" >&2
  return 1
 fi
 local reads=""
 local p
 for p in $inputs "experiments/formal/harness/e4_${top}.v"; do
  reads+="read_verilog -sv -formal $p"$'\n'
  printf '%s  %s\n' "$(sha256sum "$p" | cut -d' ' -f1)" "$p" >> "$dir/input-sha256.txt"
 done
 printf 'bsc=%s\nyosys=%s\n' "$BSC" "$YOSYS" > "$dir/tool-versions.txt"
 /usr/bin/yosys -V >> "$dir/tool-versions.txt" 2>&1
 local args=()
 if [[ "$top" != replay_lookup ]]; then args+=(-set-at 1 RST_N 0 -set-at "$depth" RST_N 1); fi
 local e
 for e in "$@"; do args+=(-set-at 1 "$e" 0 -set-at "$depth" "$e" 0); done
 local cmd="${reads}prep -top e4_${top}"$'\n'"flatten"$'\n'"async2sync"$'\n'"opt"$'\n'"memory_map"$'\n'"sat -verify -prove-asserts -set-assumes -seq $depth -set-init-zero ${args[*]} -show-inputs -show-regs"
 printf '%s\n' "$cmd" > "$dir/yosys-command.txt"
 set +e
 "$YOSYS" -Q -T -p "$cmd" > "$dir/proof.log" 2>&1
 local code=$?
 set -e
 printf 'exit_code=%s\n' "$code" > "$dir/process-status.txt"
 if grep -q 'SAT proof finished - no model found: SUCCESS!' "$dir/proof.log"; then echo SUCCESS > "$dir/status.txt";
 elif grep -q 'SAT proof finished - model found: FAIL!\|proof did fail' "$dir/proof.log"; then echo FAIL > "$dir/status.txt";
 elif grep -q 'ERROR:' "$dir/proof.log"; then echo ERROR > "$dir/status.txt"; else echo UNKNOWN > "$dir/status.txt"; fi
}
run P1 doorbell 20 "experiments/formal/build/mkE4Decoder.v $LIB/FIFO2.v" EN_in EN_out
run P2 qp_state 20 "experiments/formal/build/mkE4QpState.v $LIB/FIFO2.v" EN_in EN_out
run P3 ordered 40 "experiments/formal/build/mkE4Ordered.v $LIB/FIFO2.v $LIB/SizedFIFO.v $LIB/RWire.v" EN_flag EN_retire EN_req_deq
run P4 replay_lookup 4 "experiments/formal/build/mkE4ReplayLookup.v"
run P5 ring 20 "experiments/formal/build/mkE4SmallQueue3.v" EN_enq EN_deq EN_clear
# Full M9 depth64 is a known resource-heavy UNKNOWN, not part of the routine
# five-property reproduction. Opt in explicitly; the caller must bound wall time.
if [[ "${INCLUDE_RETX_FULL:-0}" == "1" ]]; then
 run RetxFull retx 64 "experiments/formal/build/mkRetxStateManager.v experiments/formal/build/mkE4Retx.v $LIB/FIFO2.v $LIB/SizedFIFO.v $LIB/RWire.v" EN_wqe EN_reserve EN_sent EN_feedback EN_retired EN_wqe_deq EN_grant_deq EN_release_deq EN_alloc_deq EN_retire_deq
fi
