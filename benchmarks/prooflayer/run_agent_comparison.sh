#!/usr/bin/env bash
# The two recorded runs behind docs/prooflayer/EVAL.md section 5, one after the other so that
# they never share the graphics card: first the agent workflow, then the plain pipeline again
# on the same code, the same model and the same day. 12 questions, 3 repeats each.
#
# The model must be loaded first:
#   ~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384 --gpu max
# Start it detached and poll the log (a run takes several minutes):
#   setsid nohup bash benchmarks/prooflayer/run_agent_comparison.sh > /dev/null 2>&1 < /dev/null &
#   tail -3 var/evalbench/recorded/prooflayer-agent-1.log
# The pid of THIS script is written to var/evalbench/recorded/agent-comparison.pid, and the
# file var/evalbench/recorded/agent-comparison.done appears when both runs have ended.
set -u
cd "$(dirname "$0")/../.."
OUT=var/evalbench/recorded
mkdir -p "$OUT"
echo $$ > "$OUT/agent-comparison.pid"
rm -f "$OUT/agent-comparison.done"
export PROOFLAYER_LLM_TIMEOUT_S=300

run() {  # run NAME ADAPTER
  .venv/bin/python -m evalbench.cli run --dataset datasets/patent-chem-v1 --tier recorded \
    --repeats 3 --quantisation Q4_K_M --adapter "$2" \
    --out "$OUT/$1.recorded.json" > "$OUT/$1.log" 2>&1
  echo "exit $?" >> "$OUT/$1.log"
}

run prooflayer-agent-1 evalbench.adapters.prooflayer_agent:ProofLayerAgentAdapter
run prooflayer-plain-2 evalbench.adapters.prooflayer:ProofLayerAdapter
date -u +%FT%TZ > "$OUT/agent-comparison.done"
