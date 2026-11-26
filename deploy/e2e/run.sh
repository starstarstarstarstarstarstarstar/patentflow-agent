#!/usr/bin/env bash
# Run the browser tests against the containers that are ALREADY up.
#
#   bash deploy/stack.sh up --e2e      first
#   bash deploy/e2e/run.sh             then this
#   bash deploy/stack.sh destroy       when done
#
# It reads the admin's sign-in from var/deploy/local.env (made by stack.sh) and hands it to
# the tests through the environment. It prints neither.
set -euo pipefail
cd "$(dirname "$0")/../.."

value_of() { grep -E "^$1=" var/deploy/local.env | head -1 | cut -d= -f2-; }
E2E_ADMIN_EMAIL="$(value_of PROOFLAYER_ADMIN_EMAIL)"
E2E_ADMIN_PASSWORD="$(value_of PROOFLAYER_CLOUD_ADMIN_PASSWORD)"
export E2E_ADMIN_EMAIL E2E_ADMIN_PASSWORD

( cd cloud/web && pnpm exec playwright test "$@" )

# One thing the page cannot show: did the worker make VECTORS for the uploaded file, or did
# it fall back to keyword search because it could not load its embedding model? The browser
# tests pass either way (that is how note 29 of docs/cloud/DEBUGGING-NOTES.md got through
# the first run). So the database is asked directly.
vectors="$(docker exec prooflayer-db-1 psql -U prooflayer -d prooflayer -At -c 'select count(*) from chunk_vectors')"
echo "rows in chunk_vectors: $vectors"
if [ "$vectors" -lt 1 ]; then
  echo "FAILED: the worker saved no vector, so it ran without its embedding model" >&2
  exit 1
fi
