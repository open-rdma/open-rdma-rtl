#!/usr/bin/env bash
# Rebuild the active EV/Path Table manager and run bounded feedback proof.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$HERE/../.." && pwd)"
M3="$ROOT/m3_mrc_tx_scheduler"
BSC="${BSC:-/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc}"
DEPTH="${DEPTH:-32}"
BUILD="$HERE/build-feedback"
mkdir -p "$BUILD"
"$BSC" -u -check-assert -verilog \
  -p "$M3/tb:$M3/src:$ROOT/shared/bsv/common:$ROOT/shared/bsv/tx:+" \
  -bdir "$BUILD" -vdir "$BUILD" -info-dir "$BUILD" \
  -g mkTestEvPathTable "$M3/tb/TestEvPathTable.bsv" \
  2>&1 | tee "$BUILD/elaboration.log"
BSC_ROOT="$(dirname "$(dirname "$(readlink -f "$BSC")")")"
sha256sum "$BUILD/mkTestEvPathTable.v" \
  "$BSC_ROOT/lib/Verilog/SizedFIFO.v" "$HERE/formal_ev_feedback.v" > "$BUILD/input-sha256.txt"
yosys -Q -T -p "
read_verilog -sv -formal $BUILD/mkTestEvPathTable.v;
read_verilog -sv -formal $BSC_ROOT/lib/Verilog/SizedFIFO.v;
read_verilog -sv -formal $HERE/formal_ev_feedback.v;
prep -top formal_ev_feedback;
flatten;
async2sync;
opt;
memory_map;
sat -verify -prove-asserts -set-assumes -seq $DEPTH -set-init-zero -show-inputs
" 2>&1 | tee "$HERE/proof-ev-feedback.log"
