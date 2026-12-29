#!/usr/bin/env bash
# Prepared only: launch requires explicit coordinator compute all-clear.
# Usage: E3_RUN_ID=v1-seed1-long-r2 E3_COMPUTE_ALLCLEAR=1 bash run_v1_seed1_long.sh
# E3_RUN_ID is mandatory and must be a new unique ID; paths are never reused.
set -euo pipefail
ROOT=/home/ziheng/rdma-ji/open-rdma-rtl
E3=$ROOT/experiments/implementation/E3
RUN_ID=${E3_RUN_ID:-}
if [[ ! $RUN_ID =~ ^v1-seed1-[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
  echo 'REFUSED: set a new unique E3_RUN_ID such as v1-seed1-long-r2.' >&2
  exit 2
fi
RUN=$ROOT/results/experiments/E3/runs/$RUN_ID
WORK=$E3/work/$RUN_ID
LOG=$ROOT/results/experiments/E3/logs/$RUN_ID-compile.log
RC=$ROOT/results/experiments/E3/logs/$RUN_ID-compile.rc
WALL=$ROOT/results/experiments/E3/logs/$RUN_ID-wall.log
PRESERVED=$ROOT/results/experiments/E3/logs/$RUN_ID-preserved
if [[ ${E3_COMPUTE_ALLCLEAR:-0} != 1 ]]; then
  echo 'REFUSED: compute all-clear not provided; no job started.' >&2
  exit 2
fi
if pgrep -f 'quartus_(fit|syn|sta)|quartus_sh --flow' >/dev/null; then
  echo 'REFUSED: another Quartus job is active; serial policy requires an idle Quartus host.' >&2
  exit 3
fi
if [[ -e $WORK || -e $RUN || -e $LOG || -e $RC || -e $WALL || -e $PRESERVED.qsf || -e $PRESERVED.sdc ]]; then
  echo "REFUSED: evidence/output already exists; use a new approved run ID: $RUN_ID" >&2
  exit 4
fi
mkdir -p "$E3/work"
cp -a "$ROOT/results/experiments/E3/runs/v1-seed1/project" "$WORK"
# No QSF/SDC/QIP/RTL edits. Remove only stale runtime lock files in the NEW copy.
find "$WORK" -name '*.lock' -delete
cp "$WORK/e3_v1_seed1.qsf" "$PRESERVED.qsf"
# The archived QPF intentionally references the reviewed SDC by relative path;
# snapshot that exact file rather than assuming a revision-local copy exists.
SDC_PATH=$ROOT/experiments/implementation/E3/quartus/e3_tx_400mhz.sdc
grep -Fq "set_global_assignment -name SDC_FILE \"$ROOT/experiments/implementation/E3/tools/../quartus/e3_tx_400mhz.sdc\"" "$WORK/e3_v1_seed1.qsf"
cp "$SDC_PATH" "$PRESERVED.sdc"
printf 'run_id=%s\nstart_utc=%s\n' "$RUN_ID" "$(date -u +%FT%TZ)" > "$WALL"
set +e
timeout --signal=TERM --kill-after=30s 2h \
  /tools/altera_pro/25.1/quartus/bin/quartus_sh --flow compile \
  "$WORK/e3_v1_seed1" -c "$WORK/e3_v1_seed1.qpf" > "$LOG" 2>&1
status=$?
set -e
printf '%s\n' "$status" > "$RC"
printf 'end_utc=%s\nrc=%s\n' "$(date -u +%FT%TZ)" "$status" >> "$WALL"
if [[ $status -ne 0 ]]; then
  echo "V1 seed1 long run incomplete/failed rc=$status; no STA launched." >&2
  exit "$status"
fi
if ! grep -q 'Fitter Status : Successful' "$WORK/output_files/e3_v1_seed1.fit.summary"; then
  echo 'REFUSED STA: compile returned zero but final successful fit summary is absent.' >&2
  exit 5
fi
# Separate bounded STA stage; does not modify the fitted design.
timeout --signal=TERM --kill-after=30s 20m \
  /tools/altera_pro/25.1/quartus/bin/quartus_sta \
  -t "$E3/tools/report_all_corners.tcl" "$WORK/e3_v1_seed1" \
  "$WORK/timing_reports" e3_v1_seed1 \
  > "$ROOT/results/experiments/E3/logs/$RUN_ID-sta.log" 2>&1
printf 'sta_rc=0\n' >> "$WALL"
echo "V1 seed1 long fit and scoped all-corner STA complete: $WORK"
