#!/usr/bin/env bash
# Serial continuation: wait for owned V0 task, archive it, then bounded DMA tests.
# Does not launch another Quartus job or alter production RTL.
set -Eeuo pipefail
ROOT=/home/ziheng/rdma-ji/open-rdma-rtl
E3=$ROOT/experiments/implementation/E3
PY=/home/ziheng/.venvs/rdma-cocotb2/bin/python3
RUN=v0-seed1-long-r1c
LOG=$ROOT/results/experiments/E3/logs/v0-dma-continuation.log
RC=$ROOT/results/experiments/E3/logs/v0-dma-continuation.rc
trap 'status=$?; printf "%s\n" "$status" > "$RC"; printf "failed_utc=%s\nrc=%s\nline=%s\n" "$(date -u +%FT%TZ)" "$status" "$LINENO" >> "$LOG"; exit "$status"' ERR
[[ ! -e $LOG && ! -e $RC ]] || { echo "REFUSED existing continuation evidence"; exit 4; }
printf 'start_utc=%s\n' "$(date -u +%FT%TZ)" > "$LOG"
while pgrep -f '[q]uartus_sh --flow compile .*v0-seed1-long-r1c|[q]uartus_sta .*v0-seed1-long-r1c' >/dev/null; do
  printf 'waiting_for_v0_utc=%s\n' "$(date -u +%FT%TZ)" >> "$LOG"
  sleep 60
done
V0_WALL=$ROOT/results/experiments/E3/logs/$RUN-wall.log
V0_RC=$ROOT/results/experiments/E3/logs/$RUN-compile.rc
[[ -f $V0_RC && -f $V0_WALL ]] || { echo 'V0 terminal rc/wall evidence absent' | tee -a "$LOG" >&2; exit 5; }
printf 'v0_terminal_rc=%s\n' "$(cat "$V0_RC")" >> "$LOG"
V0_ARCHIVE=$ROOT/results/experiments/E3/runs/v0-seed1-long-r1c
if [[ ! -e $V0_ARCHIVE ]]; then
  "$PY" "$E3/tools/archive_run.py" \
    --project "$E3/work/$RUN" --revision e3_v0_seed1 --seed 1 \
    --run "$V0_ARCHIVE" --bundle "$E3/work/v0-seed1-long-r1b/bundle" >> "$LOG" 2>&1
fi
# Continue DMA functional work even if V0 timing failed; the raw negative result
# is already archived. A missing/failed Fitter also remains a valid outcome.
for n in 1 2 4 8; do
  for seed in 1 7; do
    id=dma-n${n}-seed${seed}-r1
    printf 'start_%s_utc=%s\n' "$id" "$(date -u +%FT%TZ)" >> "$LOG"
    "$PY" "$E3/tools/run_dma_scan.py" --outstanding "$n" --seed "$seed" --run-id "$id" >> "$LOG" 2>&1
    printf 'pass_%s_utc=%s\n' "$id" "$(date -u +%FT%TZ)" >> "$LOG"
  done
done
"$PY" "$E3/tools/aggregate_dma_scan.py" >> "$LOG" 2>&1
printf '0\n' > "$RC"
printf 'end_utc=%s\nall_dma_runs_complete\n' "$(date -u +%FT%TZ)" >> "$LOG"

