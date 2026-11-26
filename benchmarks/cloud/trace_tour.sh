#!/usr/bin/env bash
# One upload and one question through REAL processes, and what the tracing wrote about them:
# the traces as text, the JSON log lines of one failed request, the cost and latency table,
# and a picture of the admin screen.
#
#   bash benchmarks/cloud/trace_tour.sh OUT_FOLDER [--model]
#
# Needs the local PostgreSQL container (bash deploy/dev/pg.sh up) and `pnpm install` in
# cloud/web. It makes a database of its own (prooflayer_cloud_tracetour), drops it at the end
# and stops every process it started. Ports 8612 (fake model), 8641 (service), 8650 (page).
#
# Without --model the "model" is benchmarks/cloud/fake_model.py: A SCRIPT, NOT A MODEL. It is
# asked for under the name `scripted/not-a-model`, which the price file does not list, so its
# calls show as "unknown" and never as GPU seconds. With --model the local model answers
# (load it first; see the session card) and the seconds are real.
# Nothing here is a benchmark: each number is one observation of one run.
set -uo pipefail
cd "$(dirname "$0")/../.."

PY=.venv/bin/python
OUT="${1:?usage: trace_tour.sh OUT_FOLDER [--model]}"
WITH_MODEL="${2:-}"
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
SCRATCH="$(mktemp -d /tmp/prooflayer-tracetour.XXXXXX)"
BASE="http://127.0.0.1:8641"
PDF="data/samples/2409.16657/2409.16657v2.pdf"
ADMIN_URL="$(bash deploy/dev/pg.sh url)"
export PROOFLAYER_CLOUD_DATABASE_URL="${ADMIN_URL%/*}/prooflayer_cloud_tracetour"
export PROOFLAYER_CLOUD_DATA_DIR="$SCRATCH/data"
export PROOFLAYER_CLOUD_COOKIE_SECURE=false
export PROOFLAYER_CLOUD_PORT=8641
export PROOFLAYER_CLOUD_CORS_ORIGIN=http://127.0.0.1:8650
export PROOFLAYER_LLM_MAX_RETRIES=1
if [ "$WITH_MODEL" != "--model" ]; then
  export PROOFLAYER_LLM_BASE_URL=http://127.0.0.1:8612/v1
  export PROOFLAYER_LLM_MODEL=scripted/not-a-model
fi
PASSWORD="tour-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"

say() { printf '\n== %s\n' "$*"; }
database() {  # create | drop
  "$PY" - "$1" "$ADMIN_URL" <<'PYEOF'
import sys
import sqlalchemy as sa
action, url = sys.argv[1], sys.argv[2]
engine = sa.create_engine(url, isolation_level="AUTOCOMMIT")
with engine.connect() as conn:
    conn.execute(sa.text("DROP DATABASE IF EXISTS prooflayer_cloud_tracetour WITH (FORCE)"))
    if action == "create":
        conn.execute(sa.text("CREATE DATABASE prooflayer_cloud_tracetour"))
PYEOF
}
raw() { "$PY" -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
api() { curl -sS -H "Authorization: Bearer $TOKEN" "$@"; }
stop_all() {
  for name in server web model; do
    if [ -f "$SCRATCH/$name.pid" ]; then kill "$(cat "$SCRATCH/$name.pid")" 2>/dev/null || true; fi
  done
  database drop
  rm -rf "$SCRATCH"
}
trap stop_all EXIT

say "1. a database of its own, the engine's tables and the service's three migrations"
database create
"$PY" -m prooflayer.store upgrade "$PROOFLAYER_CLOUD_DATABASE_URL" | tail -1
"$PY" -m prooflayer_cloud migrate

say "2. the web server as a process; its error stream (logs and spans) is kept"
"$PY" -m prooflayer_cloud serve > "$SCRATCH/server.out" 2> "$SCRATCH/server.log" &
echo $! > "$SCRATCH/server.pid"
n=0; until curl -sf "$BASE/health" > /dev/null || [ $n -ge 40 ]; do sleep 0.5; n=$((n+1)); done
curl -sS "$BASE/health"; echo
if [ "$WITH_MODEL" != "--model" ]; then
  "$PY" benchmarks/cloud/fake_model.py 8612 > "$SCRATCH/model.log" 2>&1 &
  echo $! > "$SCRATCH/model.pid"
  echo "model: the scripted fake on 127.0.0.1:8612 (NOT a model)"
else
  echo "model: the real local model at ${PROOFLAYER_LLM_BASE_URL:-http://127.0.0.1:1234/v1}"
fi

say "3. sign up and sign in (the token is kept in a variable and never printed)"
curl -sS -o /dev/null -w 'sign-up: HTTP %{http_code}\n' -X POST "$BASE/v1/auth/sign-up" \
  -H 'Content-Type: application/json' -d "{\"email\":\"tour@example.org\",\"password\":\"$PASSWORD\"}"
TOKEN="$(curl -sS -X POST "$BASE/v1/auth/sign-in" -H 'Content-Type: application/json' \
  -d "{\"email\":\"tour@example.org\",\"password\":\"$PASSWORD\"}" | raw access_token)"
echo "sign-in: got a token of ${#TOKEN} characters"

say "4. ONE upload ($(basename "$PDF"), $(stat -c %s "$PDF") bytes, CC BY), then the worker"
UP="$(api -D "$SCRATCH/upload.headers" -X POST "$BASE/v1/documents?filename=$(basename "$PDF")" -H 'Content-Type: application/pdf' --data-binary "@$PDF")"
DOC="$(echo "$UP" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["document"]["document_id"])')"
echo "response header: $(grep -i '^x-trace-id' "$SCRATCH/upload.headers" | tr -d '\r')"
"$PY" -m prooflayer_cloud worker --once 2> "$SCRATCH/worker1.log" | tail -1
api "$BASE/v1/documents/$DOC/status" | "$PY" -c 'import json,sys; d=json.load(sys.stdin)["document"]; print("document:", d["status"], d["pages"], "pages", d["chunks"], "chunks", d["vectors"], "vectors")'

say "5. ONE question, then the worker"
ASK="$(api -X POST "$BASE/v1/ask" -H 'Content-Type: application/json' -d '{"question":"What problem does the paper address?"}')"
JOB="$(echo "$ASK" | raw job_id)"; ANSWER="$(echo "$ASK" | raw answer_id)"
"$PY" -m prooflayer_cloud worker --once 2> "$SCRATCH/worker2.log" | tail -1
api "$BASE/v1/jobs/$JOB" | "$PY" -c 'import json,sys; j=json.load(sys.stdin); print("job:", j["status"], "attempts", j["attempts"], "error", j.get("error"))'
api "$BASE/v1/answers/$ANSWER/claims" | "$PY" -c '
import json, sys
body = json.load(sys.stdin)
if "error" in body: print("answer:", body["error"]["code"])
else: print("answer: abstained", body.get("abstained"), "claims kept", len(body["claims"]), "dropped", len(body["dropped"]), "(judged by nobody)")'

say "6. a request that fails: the trace id in the header, in the error body and in the log"
api -D "$SCRATCH/missing.headers" "$BASE/v1/documents/00000000000000000000000000000000"; echo
echo "response header: $(grep -i '^x-trace-id' "$SCRATCH/missing.headers" | tr -d '\r')"
MISSING_TRACE="$(grep -i '^x-trace-id' "$SCRATCH/missing.headers" | tr -d '\r' | cut -d' ' -f2)"

say "7. the admin, and the cost and latency table (the service writes its rows every 5 s)"
export TOUR_ADMIN_EMAIL=trace-admin@example.org
TOUR_ADMIN_PASSWORD="$("$PY" -c 'import secrets; print(secrets.token_hex(16))')"
export TOUR_ADMIN_PASSWORD
PROOFLAYER_CLOUD_ADMIN_PASSWORD="$TOUR_ADMIN_PASSWORD" "$PY" -m prooflayer_cloud create-admin "$TOUR_ADMIN_EMAIL" | tail -1
n=0; until [ $n -ge 7 ]; do sleep 1; n=$((n+1)); done
ADMIN_TOKEN="$(curl -sS -X POST "$BASE/v1/auth/sign-in" -H 'Content-Type: application/json' \
  -d "{\"email\":\"$TOUR_ADMIN_EMAIL\",\"password\":\"$TOUR_ADMIN_PASSWORD\"}" | raw access_token)"
curl -sS -H "Authorization: Bearer $ADMIN_TOKEN" "$BASE/v1/admin/usage?days=1&recent=200" > "$OUT/usage_api.json"
"$PY" - "$OUT/usage_api.json" <<'PYEOF'
import json, sys
body = json.load(open(sys.argv[1]))
print(f"prices_version {body['prices_version']}; rows by user and day:")
for d in body["by_day"]:
    print(f"  {d['day']}  {d['email'] or '(not signed in)'}: requests {d['requests']} "
          f"(p50 {d['request_p50_s']}, p95 {d['request_p95_s']} s); jobs {d['jobs']} "
          f"(p50 {d['job_p50_s']}, p95 {d['job_p95_s']} s); model calls {d['model_calls']}, "
          f"tokens in {d['tokens_in']}, out {d['tokens_out']}, retries {d['retries']}; "
          f"GPU seconds {d['gpu_seconds']}; charges: {d['charges']}")
print("model calls, one by one:")
for r in body["recent"]:
    if r["kind"] == "llm_call":
        print(f"  {r['name']}  status {r['status']}  tokens {r['tokens_in']}/{r['tokens_out']}  "
              f"retries {r['retries']}  model seconds {r['model_seconds']}  {r['charges']}  trace {r['trace_id']}")
PYEOF

say "8. the page, in a real headless browser"
( cd cloud/web && pnpm run build 2>&1 | tail -3 ) || exit 1
( cd cloud/web && exec node_modules/.bin/vite preview ) > "$SCRATCH/web.log" 2>&1 &
echo $! > "$SCRATCH/web.pid"
n=0; until curl -sf http://127.0.0.1:8650/ > /dev/null || [ $n -ge 40 ]; do sleep 0.5; n=$((n+1)); done
( cd cloud/web && node scripts/usage-tour.mjs "$OUT" ) > "$SCRATCH/tour.log" 2>&1
echo "tour script exit: $?"; tail -5 "$SCRATCH/tour.log"
kill "$(cat "$SCRATCH/web.pid")" 2>/dev/null; rm -f "$SCRATCH/web.pid"

say "9. stop the server (it sends the spans still waiting), then read what was printed"
kill "$(cat "$SCRATCH/server.pid")"; n=0
until ! kill -0 "$(cat "$SCRATCH/server.pid")" 2>/dev/null || [ $n -ge 20 ]; do sleep 0.5; n=$((n+1)); done
rm -f "$SCRATCH/server.pid"
cp "$SCRATCH/server.log" "$OUT/server.log"; cat "$SCRATCH/worker1.log" "$SCRATCH/worker2.log" > "$OUT/worker.log"
"$PY" benchmarks/cloud/trace_text.py check "$OUT/server.log" "$OUT/worker.log"

say "10. the log lines of the failed request of part 6, found by its trace id (JSON, as printed)"
"$PY" benchmarks/cloud/trace_text.py logs "$MISSING_TRACE" "$OUT/server.log"
echo "(lines without a trace id: written outside any request, for example at start-up)"
grep -v '"kind": "span"' "$OUT/server.log" | grep '"trace_id": ""' | head -2

say "11. the traces of the worker: the ingest job and the ask job, as text"
"$PY" benchmarks/cloud/trace_text.py traces "$OUT/worker.log" | tee "$OUT/worker_traces.txt"

say "12. the traces of the web server (one per request; the admin page's own requests last)"
"$PY" benchmarks/cloud/trace_text.py traces "$OUT/server.log" > "$OUT/server_traces.txt"
grep -c '^trace ' "$OUT/server_traces.txt" | sed 's/^/traces: /'
grep -B1 -A0 -E 'POST /v1/(documents|ask)' "$OUT/server_traces.txt"
