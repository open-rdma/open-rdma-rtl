#!/usr/bin/env bash
# Generic serial E3 variant continuation. Requires explicit run ID and archived
# project/bundle. Never edits RTL, QSF, SDC or seed/clock/effort assignments.
set -euo pipefail
ROOT=/home/ziheng/rdma-ji/open-rdma-rtl
E3=$ROOT/experiments/implementation/E3
: "${E3_RUN_ID:?set unique E3_RUN_ID}"
: "${E3_ARCHIVE_RUN:?set archived run containing project/}"
: "${E3_REVISION:?set Quartus revision name}"
if [[ ! $E3_RUN_ID =~ ^v[23]-seed1-long-[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
  echo 'REFUSED: E3_RUN_ID must be a new v2/v3 seed1 long ID.' >&2; exit 2
fi
if [[ ${E3_COMPUTE_ALLCLEAR:-0} != 1 ]]; then
  echo 'REFUSED: compute all-clear not provided.' >&2; exit 2
fi
if pgrep -f 'quartus_(fit|syn|sta)|quartus_sh --flow' >/dev/null; then
  echo 'REFUSED: another Quartus job is active.' >&2; exit 3
fi
if [[ $E3_ARCHIVE_RUN == /* ]]; then
  ARCHIVE=$E3_ARCHIVE_RUN
else
  ARCHIVE=$ROOT/results/experiments/E3/runs/$E3_ARCHIVE_RUN
fi
WORK=$E3/work/$E3_RUN_ID
LOG=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-compile.log
RC=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-compile.rc
WALL=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-wall.log
PRESERVED=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-preserved
for path in "$WORK" "$LOG" "$RC" "$WALL" "$PRESERVED.qsf" "$PRESERVED.sdc"; do
  if [[ -e $path ]]; then echo "REFUSED: exists: $path" >&2; exit 4; fi
done
if [[ -f $ARCHIVE/$E3_REVISION.qpf ]]; then
  SOURCE_PROJECT=$ARCHIVE
elif [[ -f $ARCHIVE/project/$E3_REVISION.qpf ]]; then
  SOURCE_PROJECT=$ARCHIVE/project
else
  echo "REFUSED: missing archived QPF under $ARCHIVE" >&2; exit 4
fi
mkdir -p "$E3/work"
cp -a "$SOURCE_PROJECT" "$WORK"
find "$WORK" -name '*.lock' -delete
cp "$WORK/$E3_REVISION.qsf" "$PRESERVED.qsf"
cp "$E3/quartus/e3_tx_400mhz.sdc" "$PRESERVED.sdc"
grep -q 'set_global_assignment -name SEED 1' "$WORK/$E3_REVISION.qsf"
grep -q 'set_global_assignment -name DEVICE AGIB027R29A1E2VC' "$WORK/$E3_REVISION.qsf"
grep -q 'set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"' "$WORK/$E3_REVISION.qsf"
printf 'run_id=%s\narchive=%s\nstart_utc=%s\n' "$E3_RUN_ID" "$E3_ARCHIVE_RUN" "$(date -u +%FT%TZ)" > "$WALL"
set +e
timeout --signal=TERM --kill-after=30s 2h \
  /tools/altera_pro/25.1/quartus/bin/quartus_sh --flow compile \
  "$WORK/$E3_REVISION" -c "$WORK/$E3_REVISION.qpf" > "$LOG" 2>&1
status=$?
set -e
printf '%s\n' "$status" > "$RC"
printf 'end_utc=%s\nrc=%s\n' "$(date -u +%FT%TZ)" "$status" >> "$WALL"
if [[ $status -ne 0 ]]; then
  echo "$E3_RUN_ID incomplete/failed rc=$status; no STA." >&2; exit "$status"
fi
if ! grep -q 'Fitter Status : Successful' "$WORK/output_files/$E3_REVISION.fit.summary"; then
  echo 'REFUSED STA: successful final fit summary absent.' >&2; exit 5
fi
timeout --signal=TERM --kill-after=30s 20m \
  /tools/altera_pro/25.1/quartus/bin/quartus_sta \
  -t "$E3/tools/report_all_corners.tcl" "$WORK/$E3_REVISION" \
  "$WORK/timing_reports" "$E3_REVISION" \
  > "$ROOT/results/experiments/E3/logs/$E3_RUN_ID-sta.log" 2>&1
printf 'sta_rc=0\n' >> "$WALL"
echo "$E3_RUN_ID fit and all-corner STA complete: $WORK"
