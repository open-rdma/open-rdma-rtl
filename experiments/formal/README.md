# E4 formal harnesses

Experiment-local bounded formal assets. Production RTL is compiled through thin
wrappers in `src/`; no production or shared file is modified.

- `scripts/run_formal.sh`: BSC elaboration, per-property exact Yosys commands,
  input/library hashes, raw logs and parsed status.
- `scripts/mutate.py`: disposable-copy generated-Verilog mutations with preserved
  diffs and raw proof logs.
- `scripts/summarize.py`: generate `formal-summary.json` and `mutation-results.csv`.
- `harness/`: independent reference monitors and explicit legal domains.

See `results/experiments/E4/properties.md` and `REPORT.md` for claim boundaries,
depths, mutation outcomes and the full-M9 UNKNOWN blocker.
