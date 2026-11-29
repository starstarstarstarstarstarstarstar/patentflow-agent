#!/usr/bin/env bash
# Start the recorded run (12 frozen questions, 3 repeats, the local model) so that it keeps
# going after the terminal that started it is closed. Run from the repository root:
#
#     bash benchmarks/evalbench/start_recorded_run.sh
#
# Before: load the model (`~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384
# --gpu max`) and check its quantisation (`lms ps --json`, field "quantization").
#
# Watch:   tail -f var/evalbench/recorded_run.log      (one line per question)
# Alive?   ps -p "$(cat var/evalbench/recorded_run.pid)" -o pid=,etime=,cmd=
# Stop:    kill "$(cat var/evalbench/recorded_run.pid)"
# Result:  var/evalbench/recorded/run-1.recorded.json, rewritten after EVERY repeat
#          ("complete": false until the last repeat is in).
set -euo pipefail

QUANTISATION="${QUANTISATION:-Q4_K_M}"
OUT="${OUT:-var/evalbench/recorded/run-1.recorded.json}"
PIDFILE=var/evalbench/recorded_run.pid
LOG=var/evalbench/recorded_run.log

mkdir -p var/evalbench/recorded
if [ -f "$PIDFILE" ] && ps -p "$(cat "$PIDFILE")" > /dev/null 2>&1; then
    echo "a recorded run is already going (pid $(cat "$PIDFILE")); not starting a second one" >&2
    exit 1
fi
if [ -e "$OUT" ]; then
    # A result file is evidence. It is never overwritten by a later run.
    echo "$OUT exists; move it or set OUT=another/path" >&2
    exit 1
fi

# The settings a real model needs here (docs/history/LIVE-RUN-CHECK.md): 15 passages a document and 6000
# output tokens, or an extraction answer is cut off; 10 documents a question. They are
# written into the manifest of every repeat under "settings".
export PATENTFLOW_LLM_BACKEND=openai_compatible
export PATENTFLOW_MAX_DOCUMENTS=10
export PATENTFLOW_PASSAGES_PER_DOCUMENT=15
export PATENTFLOW_LLM_MAX_TOKENS=6000
# One model call may take 600 s instead of the default 120 s. An extraction answer of 6000
# tokens takes about 100 s on this card when it has the card alone, and twice that when
# another job shares it. A longer wait changes no answer; it only stops a slow moment from
# being recorded as a failed question.
export PATENTFLOW_LLM_TIMEOUT_S=600

# Why `bash -c 'echo $$ ...; exec ...'`: the pidfile must hold the number of the Python
# process itself. `$$` is this inner shell's number and `exec` turns that same process into
# Python. With `setsid ... & echo $!` the file would hold the number of `setsid`, which is
# gone a moment later (docs/evalbench/DEBUGGING-NOTES.md, note 21).
setsid nohup bash -c "echo \$\$ > $PIDFILE; exec .venv/bin/python -m evalbench.cli run \
    --dataset datasets/patent-chem-v1 --tier recorded --repeats 3 \
    --quantisation $QUANTISATION --out $OUT" > "$LOG" 2>&1 < /dev/null &

# Give the inner shell a moment to write its number, without `sleep` in a loop forever.
for _ in 1 2 3 4 5 6 7 8 9 10; do
    [ -s "$PIDFILE" ] && break
    sleep 0.2
done
echo "started, pid $(cat "$PIDFILE"); log $LOG; result $OUT"
