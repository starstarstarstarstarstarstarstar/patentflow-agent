#!/usr/bin/env bash
# A live tour of uploads and background jobs with REAL processes: the web server, the worker,
# a real `kill -9`, a model port where nothing listens, and (if asked) the real local model.
#
#   bash benchmarks/cloud/jobs_tour.sh [--model]
#
# Needs the local PostgreSQL container (bash deploy/dev/pg.sh up). It makes a database of its
# own (prooflayer_cloud_tour), drops it at the end, and stops every process it started.
# With --model the last part asks the local model (load it first; see the session card).
# Nothing here is a benchmark: each line is one observation of one run.
set -uo pipefail
cd "$(dirname "$0")/../.."

PY=.venv/bin/python
WITH_MODEL="${1:-}"
SCRATCH="$(mktemp -d /tmp/prooflayer-tour.XXXXXX)"
PORT=8641
BASE="http://127.0.0.1:${PORT}"
PDF="data/samples/2409.16657/2409.16657v2.pdf"
ADMIN_URL="$(bash deploy/dev/pg.sh url)"
export PROOFLAYER_CLOUD_DATABASE_URL="${ADMIN_URL%/*}/prooflayer_cloud_tour"
export PROOFLAYER_CLOUD_DATA_DIR="$SCRATCH/data"
export PROOFLAYER_CLOUD_COOKIE_SECURE=false
export PROOFLAYER_CLOUD_PORT="$PORT"
export PROOFLAYER_CLOUD_JOB_BACKOFF_BASE_S=2
export PROOFLAYER_CLOUD_BREAKER_FAILURES=2
export PROOFLAYER_LLM_MAX_RETRIES=0
PASSWORD="tour-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"

say() { printf '\n== %s\n' "$*"; }
database() {  # create | drop
  "$PY" - "$1" "$ADMIN_URL" <<'PYEOF'
import sys
import sqlalchemy as sa
action, url = sys.argv[1], sys.argv[2]
engine = sa.create_engine(url, isolation_level="AUTOCOMMIT")
with engine.connect() as conn:
    conn.execute(sa.text("DROP DATABASE IF EXISTS prooflayer_cloud_tour WITH (FORCE)"))
    if action == "create":
        conn.execute(sa.text("CREATE DATABASE prooflayer_cloud_tour"))
PYEOF
}
field() {  # field NAME [NAME...]: read JSON on stdin, print the named fields on one line
  "$PY" -c '
import json, sys
data = json.load(sys.stdin)
def get(d, path):
    for part in path.split("."):
        d = d[int(part)] if isinstance(d, list) else d.get(part) if isinstance(d, dict) else None
        if d is None: break
    return d
print("  ".join(f"{p}={get(data, p)!r}" for p in sys.argv[1:]))' "$@"
}
raw() { "$PY" -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
api() { curl -sS -H "Authorization: Bearer $TOKEN" "$@"; }
stop_all() {
  for name in server worker hang; do
    if [ -f "$SCRATCH/$name.pid" ]; then kill "$(cat "$SCRATCH/$name.pid")" 2>/dev/null || true; fi
  done
  database drop
  rm -rf "$SCRATCH"
}
trap stop_all EXIT

say "1. a database of its own, both migrations"
database create
"$PY" -m prooflayer.store upgrade "$PROOFLAYER_CLOUD_DATABASE_URL"
"$PY" -m prooflayer_cloud migrate

say "2. the web server, as a process"
"$PY" -m prooflayer_cloud serve > "$SCRATCH/server.log" 2>&1 &
echo $! > "$SCRATCH/server.pid"
n=0; until curl -sf "$BASE/health" > /dev/null || [ $n -ge 40 ]; do sleep 0.5; n=$((n+1)); done
curl -sS "$BASE/health"; echo

say "3. sign up, sign in (the token is kept in a variable and never printed)"
curl -sS -o /dev/null -w 'sign-up: HTTP %{http_code}\n' -X POST "$BASE/v1/auth/sign-up" \
  -H 'Content-Type: application/json' -d "{\"email\":\"tour@example.org\",\"password\":\"$PASSWORD\"}"
TOKEN="$(curl -sS -X POST "$BASE/v1/auth/sign-in" -H 'Content-Type: application/json' \
  -d "{\"email\":\"tour@example.org\",\"password\":\"$PASSWORD\"}" | raw access_token)"
echo "sign-in: got a token of ${#TOKEN} characters"

say "4. upload limits, from the outside"
head -c 1024 /dev/urandom > "$SCRATCH/noise.pdf"
printf 'random bytes named .pdf  -> '; api -o /dev/null -w 'HTTP %{http_code}\n' -X POST "$BASE/v1/documents?filename=noise.pdf" --data-binary "@$SCRATCH/noise.pdf"
head -c $((26 * 1024 * 1024)) /dev/zero > "$SCRATCH/big.bin"
printf '26 MiB file (limit 25) -> '; api -o /dev/null -w 'HTTP %{http_code}\n' -X POST "$BASE/v1/documents" -H 'Expect:' --data-binary "@$SCRATCH/big.bin"
printf 'no token               -> '; curl -sS -o /dev/null -w 'HTTP %{http_code}\n' -X POST "$BASE/v1/documents" --data-binary "@$PDF"

say "5. upload a real paper ($(basename "$PDF"), $(stat -c %s "$PDF") bytes, CC BY)"
UP="$(api -X POST "$BASE/v1/documents?filename=$(basename "$PDF")" -H 'Content-Type: application/pdf' --data-binary "@$PDF")"
echo "$UP" | field duplicate document.status document.media_type document.size_bytes document.sha256
DOC="$(echo "$UP" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["document"]["document_id"])')"
echo "sha256sum of the file on this side: $(sha256sum "$PDF" | cut -d' ' -f1)"
echo "stored as: $(cd "$SCRATCH/data/uploads" && find . -type f -printf '%M %s bytes  <owner id>/%f\n')"
printf 'the same file again     -> '; api -X POST "$BASE/v1/documents?filename=copy.pdf" --data-binary "@$PDF" | field duplicate document.document_id | sed "s/$DOC/<the same id>/"

say "6. the worker ingests it (real parser, real embedding model)"
/usr/bin/time -f 'worker --once took %e s' "$PY" -m prooflayer_cloud worker --once 2>&1 | grep -E "^ran|took|job .* try|-> "
api "$BASE/v1/documents/$DOC/status" | field document.status document.pages document.chunks document.vectors job.status job.attempts

say "7. a worker killed with kill -9 in the middle of a job, and the sweeper"
# A "model server" that accepts the connection and never answers: the worker hangs in the call.
"$PY" -c '
import socket, time
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", 8612)); s.listen(8)
held = []
while True: held.append(s.accept())' &
echo $! > "$SCRATCH/hang.pid"
ASK="$(api -X POST "$BASE/v1/ask" -H 'Content-Type: application/json' -d '{"question":"What problem does the paper address?"}')"
JOB="$(echo "$ASK" | raw job_id)"; ANSWER="$(echo "$ASK" | raw answer_id)"
PROOFLAYER_LLM_BASE_URL=http://127.0.0.1:8612/v1 "$PY" -m prooflayer_cloud worker > "$SCRATCH/worker.log" 2>&1 &
echo $! > "$SCRATCH/worker.pid"
n=0; until api "$BASE/v1/jobs/$JOB" | grep -q '"stage":"answering"' || [ $n -ge 60 ]; do sleep 0.5; n=$((n+1)); done
printf 'before the kill: '; api "$BASE/v1/jobs/$JOB" | field status stage attempts
kill -9 "$(cat "$SCRATCH/worker.pid")"; wait "$(cat "$SCRATCH/worker.pid")" 2>/dev/null; rm "$SCRATCH/worker.pid"
echo "worker killed with SIGKILL"
printf 'after the kill:  '; api "$BASE/v1/jobs/$JOB" | field status stage attempts
printf 'sweep, limit 30 min: '; "$PY" -m prooflayer_cloud sweep
sleep 2
printf 'sweep, limit 1 s:    '; PROOFLAYER_CLOUD_JOB_STUCK_AFTER_S=1 "$PY" -m prooflayer_cloud sweep
printf 'after the sweep: '; api "$BASE/v1/jobs/$JOB" | field status attempts error
kill "$(cat "$SCRATCH/hang.pid")"; rm "$SCRATCH/hang.pid"

say "8. a model port where nothing listens: retries, then the circuit breaker"
for q in "What method is used?" "What data is used?"; do
  api -o /dev/null -X POST "$BASE/v1/ask" -H 'Content-Type: application/json' -d "{\"question\":\"$q\"}"
done
PROOFLAYER_LLM_BASE_URL=http://127.0.0.1:8613/v1 /usr/bin/time -f 'worker --once took %e s' \
  "$PY" -m prooflayer_cloud worker --once 2>&1 | grep -E "^ran|took|-> " | cut -c 1-330 | sed -E 's/job [0-9a-f]{32}/job <id>/'
printf 'the first question now: '; api "$BASE/v1/jobs/$JOB" | field status attempts max_attempts
api "$BASE/v1/answers/$ANSWER" | field status error | cut -c 1-300

if [ "$WITH_MODEL" = "--model" ]; then
  say "9. the real local model answers a new question (one run, judged by nobody)"
  ASK="$(api -X POST "$BASE/v1/ask" -H 'Content-Type: application/json' -d '{"question":"What problem does the paper address?"}')"
  JOB="$(echo "$ASK" | raw job_id)"; ANSWER="$(echo "$ASK" | raw answer_id)"
  /usr/bin/time -f 'worker --once took %e s' "$PY" -m prooflayer_cloud worker --once 2>&1 | grep -E "^ran|took"
  api "$BASE/v1/jobs/$JOB" | field status attempts error
  api "$BASE/v1/answers/$ANSWER/claims" > "$SCRATCH/claims.json"
  field abstained abstain_reason support < "$SCRATCH/claims.json"
  "$PY" - "$SCRATCH/claims.json" <<'PYEOF'
import json, sys
body = json.load(open(sys.argv[1]))
print(f"claims kept: {len(body['claims'])}, dropped: {len(body['dropped'])}")
for claim in body["claims"][:3]:
    quote = claim["evidence"][0]
    place = quote["spans"][0] if quote["spans"] else {}
    print(f"- [{claim['support']}] {claim['statement'][:110]}")
    print(f"    quote (page {place.get('page_number')}): {quote['quote'][:110]!r}")
PYEOF
  api "$BASE/v1/answers/$ANSWER/evidence" | "$PY" -c '
import json, sys
passages = json.load(sys.stdin)["passages"]
mine = sum(1 for p in passages if p["document_id"] == sys.argv[1])
print(f"evidence passages: {len(passages)}, of them under my document id: {mine}")' "$DOC"
fi

say "10. what is left in the queue"
api "$BASE/v1/jobs?limit=50" | "$PY" -c '
import collections, json, sys
jobs = json.load(sys.stdin)
print(dict(collections.Counter((j["kind"], j["status"]) for j in jobs)))'
