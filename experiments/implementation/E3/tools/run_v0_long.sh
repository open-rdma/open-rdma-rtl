#!/usr/bin/env bash
# One serial, bounded V0 Quartus compile plus five-corner STA. Exact V1 policy.
# Requires explicit run ID and compute all-clear; refuses existing evidence.
set -euo pipefail
ROOT=/home/ziheng/rdma-ji/open-rdma-rtl
E3=$ROOT/experiments/implementation/E3
Q=/tools/altera_pro/25.1/quartus/bin
: "${E3_RUN_ID:?set unique E3_RUN_ID}"
: "${E3_BUNDLE:?set frozen V0 bundle}"
if [[ ! $E3_RUN_ID =~ ^v0-seed1-long-[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
  echo 'REFUSED: E3_RUN_ID must be a new v0 seed1 long ID.' >&2; exit 2
fi
if [[ ${E3_COMPUTE_ALLCLEAR:-0} != 1 ]]; then
  echo 'REFUSED: compute all-clear not provided.' >&2; exit 2
fi
if pgrep -f 'quartus_(fit|syn|sta)|quartus_sh --flow' >/dev/null; then
  echo 'REFUSED: another Quartus job is active.' >&2; exit 3
fi
BUNDLE=$(realpath "$E3_BUNDLE")
[[ -f $BUNDLE/manifest.json ]] || { echo 'REFUSED: missing bundle manifest.' >&2; exit 4; }
WORK=$E3/work/$E3_RUN_ID
LOG=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-compile.log
RC=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-compile.rc
WALL=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-wall.log
STA_LOG=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-sta.log
PRESERVED=$ROOT/results/experiments/E3/logs/$E3_RUN_ID-preserved
for path in "$WORK" "$LOG" "$RC" "$WALL" "$STA_LOG" "$PRESERVED.qsf" "$PRESERVED.sdc"; do
  [[ ! -e $path ]] || { echo "REFUSED: exists: $path" >&2; exit 4; }
done
"$Q/quartus_sh" -t "$E3/tools/create_project.tcl" "$BUNDLE" "$WORK" \
  'Agilex 7' AGIB027R29A1E2VC 400 1 e3_v0_seed1 \
  > "$ROOT/results/experiments/E3/logs/$E3_RUN_ID-create.log" 2>&1
cp "$WORK/e3_v0_seed1.qsf" "$PRESERVED.qsf"
cp "$E3/quartus/e3_tx_400mhz.sdc" "$PRESERVED.sdc"
grep -q 'set_global_assignment -name SEED 1' "$PRESERVED.qsf"
grep -q 'set_global_assignment -name DEVICE AGIB027R29A1E2VC' "$PRESERVED.qsf"
grep -q 'set_global_assignment -name OPTIMIZATION_MODE "HIGH PERFORMANCE EFFORT"' "$PRESERVED.qsf"
printf 'run_id=%s\nbundle=%s\nstart_utc=%s\n' "$E3_RUN_ID" "$BUNDLE" "$(date -u +%FT%TZ)" > "$WALL"
set +e
timeout --signal=TERM --kill-after=30s 2h \
  "$Q/quartus_sh" --flow compile "$WORK/e3_v0_seed1" -c "$WORK/e3_v0_seed1.qpf" > "$LOG" 2>&1
status=$?
set -e
printf '%s\n' "$status" > "$RC"
printf 'end_utc=%s\nrc=%s\n' "$(date -u +%FT%TZ)" "$status" >> "$WALL"
if [[ $status -ne 0 ]]; then
  echo "$E3_RUN_ID incomplete/failed rc=$status; no STA." >&2; exit "$status"
fi
if ! grep -q 'Fitter Status : Successful' "$WORK/output_files/e3_v0_seed1.fit.summary"; then
  echo 'REFUSED STA: successful final fit summary absent.' >&2; exit 5
fi
timeout --signal=TERM --kill-after=30s 20m \
  "$Q/quartus_sta" -t "$E3/tools/report_all_corners.tcl" "$WORK/e3_v0_seed1" \
  "$WORK/timing_reports" e3_v0_seed1 > "$STA_LOG" 2>&1
printf 'sta_rc=0\n' >> "$WALL"
echo "$E3_RUN_ID fit and all-corner STA complete: $WORK"
