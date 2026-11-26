#!/usr/bin/env bash
# Run the service, a worker, a model and the BUILT front end together on this machine, then
# drive the page in a headless browser and take a picture of every screen.
#
#   bash benchmarks/cloud/web_tour.sh OUT_FOLDER [--model]
#
# Needs the local PostgreSQL container (bash deploy/dev/pg.sh up) and `pnpm install` in
# cloud/web. It makes a database of its own (prooflayer_cloud_webtour), drops it at the
# end, and stops every process it started (by pid, from pidfiles).
# Without --model the "model" is benchmarks/cloud/fake_model.py: a fixed script, so that a
# kept claim and two withheld claims are certain to appear. With --model it is whatever
# answers at PROOFLAYER_LLM_BASE_URL (load the local model first; see the session card).
# The pictures are for looking at. Nothing here is a measurement.
set -uo pipefail
cd "$(dirname "$0")/../.."

OUT="$(realpath -m "${1:?usage: web_tour.sh OUT_FOLDER [--model]}")"
WITH_MODEL="${2:-}"
PY=.venv/bin/python
SCRATCH="$(mktemp -d /tmp/prooflayer-webtour.XXXXXX)"
PDF="$(realpath data/samples/2410.22097/2410.22097v1.pdf)"
ADMIN_URL="$(bash deploy/dev/pg.sh url)"
export PROOFLAYER_CLOUD_DATABASE_URL="${ADMIN_URL%/*}/prooflayer_cloud_webtour"
export PROOFLAYER_CLOUD_DATA_DIR="$SCRATCH/data"
export PROOFLAYER_CLOUD_COOKIE_SECURE=false   # plain http on this machine only
export PROOFLAYER_CLOUD_PORT=8641
export PROOFLAYER_CLOUD_CORS_ORIGIN=http://127.0.0.1:8650
if [ "$WITH_MODEL" != "--model" ]; then
  export PROOFLAYER_LLM_BASE_URL=http://127.0.0.1:8612/v1
fi
mkdir -p "$OUT"

say() { printf '\n== %s\n' "$*"; }
database() {  # create | drop
  "$PY" - "$1" "$ADMIN_URL" <<'PYEOF'
import sys
import sqlalchemy as sa
action, url = sys.argv[1], sys.argv[2]
engine = sa.create_engine(url, isolation_level="AUTOCOMMIT")
with engine.connect() as conn:
    conn.execute(sa.text("DROP DATABASE IF EXISTS prooflayer_cloud_webtour WITH (FORCE)"))
    if action == "create":
        conn.execute(sa.text("CREATE DATABASE prooflayer_cloud_webtour"))
PYEOF
}
stop_all() {
  for name in web worker server model; do
    if [ -f "$SCRATCH/$name.pid" ]; then kill "$(cat "$SCRATCH/$name.pid")" 2>/dev/null || true; fi
  done
  cp "$SCRATCH"/*.log "$OUT"/ 2>/dev/null || true
  database drop
  rm -rf "$SCRATCH"
}
trap stop_all EXIT

say "1. a database of its own, both migrations"
database create
"$PY" -m prooflayer.store upgrade "$PROOFLAYER_CLOUD_DATABASE_URL" | tail -1
"$PY" -m prooflayer_cloud migrate

say "2. the model"
if [ "$WITH_MODEL" != "--model" ]; then
  "$PY" benchmarks/cloud/fake_model.py 8612 > "$SCRATCH/model.log" 2>&1 &
  echo $! > "$SCRATCH/model.pid"
  echo "scripted fake on 127.0.0.1:8612 (NOT a model)"
else
  echo "the real model at ${PROOFLAYER_LLM_BASE_URL:-the default address of the engine}"
fi

say "3. the service and a worker, as processes"
"$PY" -m prooflayer_cloud serve > "$SCRATCH/server.log" 2>&1 &
echo $! > "$SCRATCH/server.pid"
n=0; until curl -sf http://127.0.0.1:8641/health > /dev/null || [ $n -ge 40 ]; do sleep 0.5; n=$((n+1)); done
curl -sS http://127.0.0.1:8641/health; echo
"$PY" -m prooflayer_cloud worker > "$SCRATCH/worker.log" 2>&1 &
echo $! > "$SCRATCH/worker.pid"

say "4. the front end: built, searched for secrets, served"
( cd cloud/web && pnpm run build 2>&1 | tail -6 && pnpm run check:bundle 2>&1 | tail -3 ) || exit 1
( cd cloud/web && exec node_modules/.bin/vite preview ) > "$SCRATCH/web.log" 2>&1 &
echo $! > "$SCRATCH/web.pid"
n=0; until curl -sf http://127.0.0.1:8650/ > /dev/null || [ $n -ge 40 ]; do sleep 0.5; n=$((n+1)); done
printf 'page: HTTP %s; /health through the front end: ' "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8650/)"
curl -sS http://127.0.0.1:8650/health; echo

say "5. the tour (headless browser); pictures in $OUT"
( cd cloud/web && node scripts/tour.mjs "$OUT" "$PDF" ) > "$SCRATCH/tour.log" 2>&1
echo "tour exit code: $?"
"$PY" - "$OUT/tour.json" <<'PYEOF'
import json, sys
seen = json.load(open(sys.argv[1]))
print("ok:", seen.get("ok"), "| pictures:", len(seen["shots"]), "| console errors:", len(seen["console"]))
if not seen.get("ok"):
    print("stopped at:", seen.get("error", "")[:600])
PYEOF
