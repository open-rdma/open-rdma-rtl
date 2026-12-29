#!/usr/bin/env bash
# Wait for DMA serial continuation, then bounded QP and M3 channel-depth tests.
set -Eeuo pipefail
ROOT=/home/ziheng/rdma-ji/open-rdma-rtl
E3=$ROOT/experiments/implementation/E3
PY=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
LOG=$ROOT/results/experiments/E3/logs/qp-m3-functional-continuation.log
RC=$ROOT/results/experiments/E3/logs/qp-m3-functional-continuation.rc
trap 'status=$?; printf "%s\n" "$status" > "$RC"; printf "failed_utc=%s\nrc=%s\nline=%s\n" "$(date -u +%FT%TZ)" "$status" "$LINENO" >> "$LOG"; exit "$status"' ERR
[[ ! -e $LOG && ! -e $RC ]] || { echo 'REFUSED existing continuation evidence'; exit 4; }
printf 'start_utc=%s\n' "$(date -u +%FT%TZ)" > "$LOG"
while pgrep -f '[b]ash experiments/implementation/E3/tools/continue_v0_then_dma.sh|[r]un_dma_scan.py' >/dev/null; do
  printf 'waiting_for_dma_utc=%s\n' "$(date -u +%FT%TZ)" >> "$LOG"
  sleep 60
done
DMA_RC=$ROOT/results/experiments/E3/logs/v0-dma-continuation.rc
[[ -f $DMA_RC ]] || { echo 'DMA continuation terminal rc missing' | tee -a "$LOG" >&2; exit 5; }
printf 'dma_continuation_rc=%s\n' "$(cat "$DMA_RC")" >> "$LOG"
for q in 1 2 4; do
  for seed in 1 7; do
    id=qp-q${q}-seed${seed}-r1
    printf 'start_%s_utc=%s\n' "$id" "$(date -u +%FT%TZ)" >> "$LOG"
    "$PY" "$E3/tools/run_qp_scan.py" --qp "$q" --seed "$seed" --run-id "$id" >> "$LOG" 2>&1
    printf 'pass_%s_utc=%s\n' "$id" "$(date -u +%FT%TZ)" >> "$LOG"
  done
done
for d in 1 2 4; do
  for seed in 1 7; do
    id=m3depth-d${d}-seed${seed}-r1
    printf 'start_%s_utc=%s\n' "$id" "$(date -u +%FT%TZ)" >> "$LOG"
    "$PY" "$E3/tools/run_m3depth_scan.py" --depth "$d" --seed "$seed" --run-id "$id" >> "$LOG" 2>&1
    printf 'pass_%s_utc=%s\n' "$id" "$(date -u +%FT%TZ)" >> "$LOG"
  done
done
printf '0\n' > "$RC"
printf 'end_utc=%s\nall_qp_m3_runs_complete\n' "$(date -u +%FT%TZ)" >> "$LOG"
