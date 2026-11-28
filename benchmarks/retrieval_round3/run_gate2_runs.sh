#!/usr/bin/env bash
# Gate 2 pool (docs/evalbench/GATE-V2.md section 3): wait for the round 3 index, load the model,
# run the 16 questions once with rerun_benchmark.py on that index, unload. Run it detached:
#   systemd-run --user --unit=patentflow-r3-runs --working-directory=$PWD bash benchmarks/retrieval_round3/run_gate2_runs.sh
set -u
cd "$(dirname "$0")/../.."
LOG=var/retrieval_r3/index.log
until grep -q '^INDEX_EXIT=' "$LOG"; do sleep 30; done
grep -q '^INDEX_EXIT=0' "$LOG" || { echo "index build failed: $(grep INDEX_EXIT "$LOG")"; exit 2; }
~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384 --gpu max -y
.venv/bin/python benchmarks/retrieval_round2/rerun_benchmark.py \
  --index var/bulk_index_r3.sqlite3 --out benchmarks/retrieval_round3/results --wait-gpu 45
rc=$?
~/.lmstudio/bin/lms unload --all
echo "RUNS_EXIT=$rc"
