#!/usr/bin/env bash
# ProofLayer Cloud in containers, one command each.
#
#   bash deploy/stack.sh up [--e2e | --prod]   build, start, wait until every part is healthy
#   bash deploy/stack.sh down                  stop and remove the containers (the data stays)
#   bash deploy/stack.sh destroy               the same AND delete the database and the uploads
#   bash deploy/stack.sh status                what is running
#   bash deploy/stack.sh logs [SERVICE]        the last lines of the logs
#   bash deploy/stack.sh config [--e2e|--prod] print the files as compose understands them (starts nothing)
#
# Plain `up` and `--e2e` are for ONE machine: http://127.0.0.1:8650. The first `up` writes
# var/deploy/local.env with random passwords (var/ is git-ignored), so no password is in
# the repository. The admin's sign-in is in that file.
# `--e2e` puts a scripted stand-in where the model would be (NOT a model).
# `--prod` reads /etc/prooflayer/prod.env (or $PROOFLAYER_ENV_FILE) and adds compose.prod.yaml.
set -euo pipefail
cd "$(dirname "$0")/.."

ACTION="${1:-}"
MODE="${2:-}"
LOCAL_ENV=var/deploy/local.env
MODE_FILE=var/deploy/mode   # remembers how it was started, so `down` uses the same files

make_local_env() {
  if [ -f "$LOCAL_ENV" ]; then return; fi
  mkdir -p "$(dirname "$LOCAL_ENV")"
  # umask 077: the file is created readable by this user only.
  (
    umask 077
    {
      echo "# Made by deploy/stack.sh on first start. For this machine only. Not in git."
      echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
      echo "PROOFLAYER_PUBLIC_ORIGIN=http://127.0.0.1:8650"
      echo "# false = the refresh cookie may travel over plain HTTP. Right for 127.0.0.1 only."
      echo "PROOFLAYER_COOKIE_SECURE=false"
      echo "PROOFLAYER_ADMIN_EMAIL=admin@example.org"
      echo "PROOFLAYER_CLOUD_ADMIN_PASSWORD=$(openssl rand -hex 16)"
    } > "$LOCAL_ENV"
  )
  echo "wrote $LOCAL_ENV (random passwords; the admin's sign-in is in it)"
}

files_for() {  # prints the compose arguments for a mode
  case "$1" in
    --prod) echo "--env-file ${PROOFLAYER_ENV_FILE:-/etc/prooflayer/prod.env} -f deploy/compose.yaml -f deploy/compose.prod.yaml" ;;
    --e2e) echo "--env-file $LOCAL_ENV -f deploy/compose.yaml -f deploy/compose.e2e.yaml" ;;
    "") echo "--env-file $LOCAL_ENV -f deploy/compose.yaml" ;;
    *) echo "unknown mode: $1 (use --e2e, --prod or nothing)" >&2; exit 2 ;;
  esac
}

remembered_mode() { if [ -f "$MODE_FILE" ]; then cat "$MODE_FILE"; fi; }

case "$ACTION" in
  up)
    if [ "$MODE" != "--prod" ]; then make_local_env; fi
    mkdir -p var/deploy && printf '%s' "$MODE" > "$MODE_FILE"
    # shellcheck disable=SC2046  # the arguments are meant to be split into words
    # --wait: come back only when every container with a healthcheck says healthy.
    docker compose $(files_for "$MODE") up --detach --build --wait
    docker compose $(files_for "$MODE") ps
    ;;
  down)
    docker compose $(files_for "$(remembered_mode)") down --remove-orphans
    ;;
  destroy)
    # --volumes: the database and the uploads are deleted too.
    docker compose $(files_for "$(remembered_mode)") down --remove-orphans --volumes
    ;;
  status)
    docker compose $(files_for "$(remembered_mode)") ps --all
    ;;
  logs)
    docker compose $(files_for "$(remembered_mode)") logs --tail 80 ${MODE:+"$MODE"}
    ;;
  config)
    if [ "$MODE" != "--prod" ]; then make_local_env; fi
    docker compose $(files_for "$MODE") config --quiet && echo "compose files are valid for mode '${MODE:-local}'"
    ;;
  *)
    sed -n '2,16p' "$0" >&2
    exit 2
    ;;
esac
