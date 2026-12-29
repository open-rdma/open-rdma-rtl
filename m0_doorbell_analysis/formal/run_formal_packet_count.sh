#!/usr/bin/env bash
# Freshly compile the real MRC packet-count DUT and run Yosys bounded SAT.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$HERE/../.." && pwd)"
M0="$ROOT/m0_doorbell_analysis"
BSC="${BSC:-/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc}"
DEPTH="${DEPTH:-60}"
LOG="${LOG:-$HERE/proof-packet-count-mrc-depth${DEPTH}.log}"
BUILD="$HERE/build"
mkdir -p "$BUILD"
"$BSC" -u -check-assert -warn-action-shadowing -warn-method-urgency -show-schedule \
  -verilog -p "$M0/src:$M0/tb:$ROOT/shared/bsv/common:+" \
  -bdir "$BUILD" -vdir "$BUILD" -info-dir "$BUILD" \
  -g mkTestQpPacketCount "$M0/tb/TestQpPacketCount.bsv" \
  2>&1 | tee "$BUILD/packet-count-bsc.log"
sha256sum "$BUILD/mkTestQpPacketCount.v" \
  /home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/FIFO2.v \
  "$HERE/formal_packet_count.v" > "$BUILD/packet-count-input-sha256.txt"
SAT_ARGS=(-verify -prove-asserts -set-assumes -seq "$DEPTH" -set-init-zero
          -set-at 1 RST_N 0 -set-at 1 EN_request_enq 0 -set-at 1 EN_response_deq 0
          -set-at "$DEPTH" RST_N 1 -set-at "$DEPTH" EN_request_enq 0 -set-at "$DEPTH" EN_response_deq 0)
yosys -Q -T -p "
read_verilog -sv -formal $BUILD/mkTestQpPacketCount.v;
read_verilog -sv -formal /home/ziheng/.local/opt/bsc-2025.01.1/lib/Verilog/FIFO2.v;
read_verilog -sv -formal $HERE/formal_packet_count.v;
prep -top formal_packet_count;
flatten;
async2sync;
opt;
memory_map;
sat ${SAT_ARGS[*]} -show-inputs -show-regs
" 2>&1 | tee "$LOG"
