#!/usr/bin/env bash
# Run the service on the registered EvalBench runs and the BUILT front end together on this
# machine, then open the evaluation dashboard in a headless browser and take pictures.
#
#   bash benchmarks/cloud/dashboard_tour.sh OUT_FOLDER
#
# Needs the local PostgreSQL container (bash deploy/dev/pg.sh up), `pnpm install` in
# cloud/web, and runs in var/evalbench/runs (made by `evalbench run`).
#
# It never writes to var/evalbench/runs: it works on a COPY in a scratch folder. Into that
# copy it adds ONE new run: the real checker on the real dataset, started WITHOUT the label
# facts file, so its result holds an expert score and no limits. That is the case the
# dashboard must withhold, and no registered run has it.
# It makes a database of its own (prooflayer_cloud_dashtour), drops it at the end, and stops
# every process it started (by pid, from pidfiles). No model is needed or called.
# The pictures are for looking at. Nothing here is a measurement.
set -uo pipefail
cd "$(dirname "$0")/../.."

OUT="$(realpath -m "${1:?usage: dashboard_tour.sh OUT_FOLDER}")"
PY=.venv/bin/python
SCRATCH="$(mktemp -d /tmp/prooflayer-dashtour.XXXXXX)"
ADMIN_URL="$(bash deploy/dev/pg.sh url)"
export PROOFLAYER_CLOUD_DATABASE_URL="${ADMIN_URL%/*}/prooflayer_cloud_dashtour"
export PROOFLAYER_CLOUD_DATA_DIR="$SCRATCH/data"
export PROOFLAYER_CLOUD_EVAL_DIR="$SCRATCH/runs"
export PROOFLAYER_CLOUD_COOKIE_SECURE=false   # plain http on this machine only
export PROOFLAYER_CLOUD_PORT=8641
export PROOFLAYER_CLOUD_CORS_ORIGIN=http://127.0.0.1:8650
mkdir -p "$OUT"

say() { printf '\n== %s\n' "$*"; }
database() {  # create | drop
  "$PY" - "$1" "$ADMIN_URL" <<'PYEOF'
import sys
import sqlalchemy as sa
action, url = sys.argv[1], sys.argv[2]
engine = sa.create_engine(url, isolation_level="AUTOCOMMIT")
with engine.connect() as conn:
    conn.execute(sa.text("DROP DATABASE IF EXISTS prooflayer_cloud_dashtour WITH (FORCE)"))
    if action == "create":
        conn.execute(sa.text("CREATE DATABASE prooflayer_cloud_dashtour"))
PYEOF
}
stop_all() {
  for name in web server; do
    if [ -f "$SCRATCH/$name.pid" ]; then kill "$(cat "$SCRATCH/$name.pid")" 2>/dev/null || true; fi
  done
  cp "$SCRATCH"/*.log "$OUT"/ 2>/dev/null || true
  database drop
  rm -rf "$SCRATCH"
}
trap stop_all EXIT

say "1. a copy of the registered runs, plus one run made without the label facts file"
cp -r var/evalbench/runs "$SCRATCH/runs"
# Through the library, not the command line: `evalbench run` finds the facts file by itself
# (docs/evalbench/label-log-facts.json), and this run must be the one that has none.
"$PY" - "$SCRATCH" > "$SCRATCH/evalbench.log" 2>&1 <<'PYEOF'
import sys
from pathlib import Path
from evalbench.cli import DEFAULT_ADAPTER, load_adapter
from evalbench.registry import register
from evalbench.runner import run, write_result

scratch = Path(sys.argv[1])
result = run("datasets/patent-chem-v1", load_adapter(DEFAULT_ADAPTER))  # no label_facts
entry = register(result, write_result(result, scratch / "no-facts.json"), scratch / "runs" / "index.jsonl")
print("registered", entry["id"])
PYEOF
echo "a run without the label facts file: exit code $? ($(tail -1 "$SCRATCH/evalbench.log"))"
export TOUR_RUNS="$("$PY" - "$SCRATCH/runs" <<'PYEOF'
import json, sys
from pathlib import Path
from evalbench.registry import read_index

folder = Path(sys.argv[1])
runs = read_index(folder / "index.jsonl")


def newest(**want):
    """The id of the newest run whose described facts are these, or None."""
    for entry in reversed(runs):
        facts = {
            "tier": entry["tier"],
            "dataset": entry["dataset"]["name"],
            "adapter": entry["adapter"],
            "complete": entry["complete"],
            "repeats": entry["repeats"],
            "checker": (entry.get("config") or {}).get("verifier_version"),
        }
        if all(facts[key] == value for key, value in want.items()):
            return entry["id"]
    return None


def expert_block(run_id):
    return json.loads((folder / f"{run_id}.json").read_text())["citation_verification"]["expert"]


chem = dict(tier="reproducible", dataset="patent-chem-v1", adapter="patentflow")
with_limits = [
    e["id"]
    for e in runs
    if e["tier"] == "reproducible"
    and e["dataset"]["name"] == "patent-chem-v1"
    and e["adapter"] == "patentflow"
    and expert_block(e["id"])["beside_the_score"]["status"] == "recorded"
]
print(
    json.dumps(
        {
            "expert": with_limits[-1] if with_limits else None,
            "withheld": runs[-1]["id"],  # the run this script just made
            "papers": newest(tier="reproducible", dataset="papers-mini-v0"),
            "no_checker": newest(tier="reproducible", dataset="patent-chem-v1", adapter="prooflayer"),
            "recorded_a": newest(tier="recorded", adapter="patentflow", complete=True, repeats=3),
            "recorded_b": newest(tier="recorded", adapter="prooflayer-agent", complete=True, repeats=3),
            "rep_a": newest(**chem, checker=3),
            "rep_b": with_limits[-1] if with_limits else None,
        }
    )
)
PYEOF
)"
echo "runs to open: $TOUR_RUNS"

say "2. a database of its own, an admin account"
database create
"$PY" -m prooflayer_cloud migrate
export TOUR_ADMIN_EMAIL=dashboard-admin@example.org
# A random password that lives in this shell's variables only: never printed, never a file.
TOUR_ADMIN_PASSWORD="$("$PY" -c 'import secrets; print(secrets.token_hex(16))')"
export TOUR_ADMIN_PASSWORD
PROOFLAYER_CLOUD_ADMIN_PASSWORD="$TOUR_ADMIN_PASSWORD" "$PY" -m prooflayer_cloud create-admin "$TOUR_ADMIN_EMAIL" | tail -1

say "3. the service, as a process"
"$PY" -m prooflayer_cloud serve > "$SCRATCH/server.log" 2>&1 &
echo $! > "$SCRATCH/server.pid"
n=0; until curl -sf http://127.0.0.1:8641/health > /dev/null || [ $n -ge 40 ]; do sleep 0.5; n=$((n+1)); done
curl -sS http://127.0.0.1:8641/health; echo

say "4. the front end: built, searched for secrets, served"
( cd cloud/web && pnpm run build 2>&1 | tail -6 && pnpm run check:bundle 2>&1 | tail -3 ) || exit 1
( cd cloud/web && exec node_modules/.bin/vite preview ) > "$SCRATCH/web.log" 2>&1 &
echo $! > "$SCRATCH/web.pid"
n=0; until curl -sf http://127.0.0.1:8650/ > /dev/null || [ $n -ge 40 ]; do sleep 0.5; n=$((n+1)); done
printf 'page: HTTP %s\n' "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8650/)"

say "5. the tour (headless browser); pictures in $OUT"
( cd cloud/web && node scripts/dashboard-tour.mjs "$OUT" ) > "$SCRATCH/tour.log" 2>&1
echo "tour exit code: $?"
"$PY" - "$OUT/dashboard.json" <<'PYEOF'
import json, sys
seen = json.load(open(sys.argv[1]))
print("ok:", seen.get("ok"), "| pictures:", len(seen["shots"]), "| console errors:", len(seen["console"]))
print("requests the service refused:", seen["failedRequests"])
if not seen.get("ok"):
    print("stopped at:", seen.get("error", "")[:600])
PYEOF

say "6. the audit log of the service: who read the dashboard"
grep -c "eval" "$SCRATCH/server.log" | sed 's/^/audit lines that name the dashboard: /'
grep "eval" "$SCRATCH/server.log" | head -3 | cut -c1-200
