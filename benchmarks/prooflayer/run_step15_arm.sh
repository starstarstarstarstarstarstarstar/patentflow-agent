#!/usr/bin/env bash
# One arm of the step 15 comparison: PatentFlow's full pipeline on 4 frozen questions with the
# local model. Two settings are given: ENGINE (passages chosen, stored and checked through
# the ProofLayer engine) and LLM (model calls through the engine's client).
#
#     bash benchmarks/prooflayer/run_step15_arm.sh off off before       # PatentFlow as it was
#     bash benchmarks/prooflayer/run_step15_arm.sh on  on  after        # everything on the engine
#     bash benchmarks/prooflayer/run_step15_arm.sh on  off retrieval    # to tell the two apart
#     bash benchmarks/prooflayer/run_step15_arm.sh off on  client
#
# The 4 questions were fixed BEFORE either arm ran, by a rule that does not look at any
# result: every third question by id (q01, q04, q07, q10). The other settings are the ones of
# recorded run 1 (benchmarks/evalbench/start_recorded_run.sh), so the arms differ in the two
# settings only. (The "before" arm was started when the script took ENGINE and NAME only.)
set -euo pipefail
ENGINE="$1"
LLM="$2"
NAME="$3"
OUT="var/evalbench/recorded/step15-$NAME.recorded.json"
PIDFILE="var/evalbench/recorded/step15-$NAME.pid"
LOG="var/evalbench/recorded/step15-$NAME.log"
if [ -e "$OUT" ]; then
    echo "$OUT exists; a result file is never overwritten" >&2
    exit 1
fi
export PATENTFLOW_ENGINE_RETRIEVAL="$ENGINE"
export PATENTFLOW_ENGINE_LLM="$LLM"
# Each arm gets its own engine store file, so no arm reads what another one saved.
export PATENTFLOW_ENGINE_STORE_PATH="var/evalbench/recorded/step15-$NAME.engine.sqlite3"
export PATENTFLOW_LLM_BACKEND=openai_compatible
export PATENTFLOW_MAX_DOCUMENTS=10
export PATENTFLOW_PASSAGES_PER_DOCUMENT=15
export PATENTFLOW_LLM_MAX_TOKENS=6000
export PATENTFLOW_LLM_TIMEOUT_S=600
# The pidfile must hold the number of the Python process itself (DEBUGGING-NOTES, note 21).
setsid nohup bash -c "echo \$\$ > $PIDFILE; exec .venv/bin/python -m evalbench.cli run \
    --dataset datasets/patent-chem-v1 --tier recorded --repeats ${REPEATS:-1} \
    --questions pcv1-q01,pcv1-q04,pcv1-q07,pcv1-q10 \
    --quantisation Q4_K_M --out $OUT" > "$LOG" 2>&1 < /dev/null &
for _ in 1 2 3 4 5 6 7 8 9 10; do
    [ -s "$PIDFILE" ] && break
    sleep 0.2
done
echo "started, pid $(cat "$PIDFILE"); log $LOG; result $OUT"
