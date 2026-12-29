#!/usr/bin/env bash
# Rebuild the proof DUT from active BSV and run Yosys' bounded internal SAT engine.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$HERE/../.." && pwd)"
M0="$ROOT/m0_doorbell_analysis"
BSC="${BSC:-/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc}"
DEPTH="${DEPTH:-12}"
BOUND_DEPTH="${BOUND_DEPTH:-$DEPTH}"
SAT_ARGS=(-verify -prove-asserts -set-assumes -seq "$DEPTH" -set-init-zero
          -set-at 1 RST_N 0
          -set-at 1 EN_doorbellPipeIn_enq 0
          -set-at 1 EN_decodedPipeOut_deq 0
          -set-at "$BOUND_DEPTH" RST_N 1
          -set-at "$BOUND_DEPTH" EN_doorbellPipeIn_enq 0
          -set-at "$BOUND_DEPTH" EN_decodedPipeOut_deq 0
          -show-inputs -show-regs)
if [ "$DEPTH" -gt 1 ]; then
    SAT_ARGS+=(-set-at 2 RST_N 1 -set-at 2 EN_doorbellPipeIn_enq 0 -set-at 2 EN_decodedPipeOut_deq 0)
fi
for ((step=3; step<BOUND_DEPTH; step++)); do
    SAT_ARGS+=(-set-at "$step" RST_N 1)
done
BUILD="$HERE/build"
mkdir -p "$BUILD"
rm -rf "$BUILD/bsc"
mkdir -p "$BUILD/bsc"
(
  cd "$M0"
  "$BSC" -u -check-assert -warn-action-shadowing -warn-method-urgency -show-schedule \
    -verilog -p "tb:src:$ROOT/shared/bsv/common:+" \
    -bdir "$BUILD/bsc" -vdir "$BUILD/bsc" -info-dir "$BUILD/bsc" \
    -g mkTestDoorbellDecoder tb/TestDoorbellDecoder.bsv
) 2>&1 | tee "$BUILD/decoder-bsc.log"
sha256sum "$BUILD/bsc/mkTestDoorbellDecoder.v" \
  /home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/FIFO2.v \
  "$HERE/formal_decoder.v" > "$BUILD/input-sha256.txt"
SAT_COMMAND="sat ${SAT_ARGS[*]}"
yosys -Q -T -p "
read_verilog -sv -formal $BUILD/bsc/mkTestDoorbellDecoder.v;
read_verilog -sv -formal /home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/FIFO2.v;
read_verilog -sv -formal $HERE/formal_decoder.v;
prep -top formal_decoder;
flatten;
async2sync;
opt;
memory_map;
$SAT_COMMAND
" 2>&1 | tee "$HERE/proof.log"
