#!/usr/bin/env bash
# The local PostgreSQL for ProofLayer: one container, pgvector included.
#
#   bash deploy/dev/pg.sh up       start it (creates it the first time) and wait until it answers
#   bash deploy/dev/pg.sh down     stop it (the data stays in the Docker volume)
#   bash deploy/dev/pg.sh status   say whether it is running
#   bash deploy/dev/pg.sh url      print the SQLAlchemy URL of the local database
#   bash deploy/dev/pg.sh destroy  remove the container AND its data
#
# The user name and password below are for this local container only. It listens on
# 127.0.0.1, so nothing outside this machine can reach it. A real deployment gets its own
# secret from the environment (PROOFLAYER_DATABASE_URL), never this one.
set -euo pipefail

NAME=prooflayer-pg
PORT=8632
IMAGE=pgvector/pgvector:pg16
VOLUME=prooflayer-pg-data
DEV_USER=prooflayer
DEV_PASSWORD=prooflayer
DATABASE=prooflayer

case "${1:-}" in
  up)
    if [ -z "$(docker ps -aq -f "name=^${NAME}$")" ]; then
      docker run -d --name "$NAME" -p "127.0.0.1:${PORT}:5432" \
        -e POSTGRES_USER="$DEV_USER" -e POSTGRES_PASSWORD="$DEV_PASSWORD" -e POSTGRES_DB="$DATABASE" \
        -v "${VOLUME}:/var/lib/postgresql/data" "$IMAGE" > /dev/null
    else
      docker start "$NAME" > /dev/null
    fi
    for _ in $(seq 1 30); do
      if docker exec "$NAME" pg_isready -q -U "$DEV_USER" -d "$DATABASE"; then
        echo "$NAME is up on 127.0.0.1:${PORT}"
        exit 0
      fi
      sleep 1
    done
    echo "$NAME did not answer within 30 seconds" >&2
    exit 1
    ;;
  down)
    docker stop "$NAME" > /dev/null && echo "$NAME stopped"
    ;;
  status)
    if [ -n "$(docker ps -q -f "name=^${NAME}$")" ]; then echo "$NAME is running"; else echo "$NAME is not running"; fi
    ;;
  url)
    echo "postgresql+psycopg://${DEV_USER}:${DEV_PASSWORD}@127.0.0.1:${PORT}/${DATABASE}"
    ;;
  destroy)
    docker rm -f "$NAME" > /dev/null 2>&1 || true
    docker volume rm "$VOLUME" > /dev/null 2>&1 || true
    echo "$NAME and its data are removed"
    ;;
  *)
    echo "usage: bash deploy/dev/pg.sh up|down|status|url|destroy" >&2
    exit 2
    ;;
esac
