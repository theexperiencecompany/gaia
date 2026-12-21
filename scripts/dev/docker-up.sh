#!/usr/bin/env bash
# Start the shared dev infra, plus this linked worktree's private Redis, RabbitMQ vhost and Postgres database.
#
# The shared project (gaia-dev) bind-mounts files by absolute path, so its config hash
# differs per worktree and a plain `up -d` from a second worktree recreates postgres,
# rabbitmq and searxng under every running stack. --no-recreate starts what is missing
# and leaves running containers alone, except one whose image the compose file has since
# changed: that one is recreated, since it would boot the old image forever.

set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
compose_dir="$(git rev-parse --show-toplevel)/infra/docker"
cd "$compose_dir"
env_file_args=()
[ -f .env ] && env_file_args=(--env-file .env)

compose() { docker compose ${env_file_args[@]+"${env_file_args[@]}"} "$@"; }

compose up -d --no-recreate

# e.g. postgres:18-alpine left running after postgres moved to the pgvector image.
stale=()
while read -r service image; do
  container="$(compose ps -a -q "$service")"
  [ -n "$container" ] || continue
  [ "$(docker inspect -f '{{.Config.Image}}' "$container")" = "$image" ] || stale+=("$service")
done < <(compose config --format json | python3 -c '
import json, sys
for name, service in json.load(sys.stdin)["services"].items():
    if service.get("image"):
        print(name, service["image"])
')
if [ "${#stale[@]}" -gt 0 ]; then
  echo "recreating ${stale[*]}: docker-compose.yml now names a different image"
  compose up -d --no-deps --force-recreate "${stale[@]}"
fi

slot="${GAIA_WT_SLOT:-0}"
[ "$slot" -eq 0 ] && exit 0

: "${WT_REDIS_PORT:?.env.worktree is not loaded: run mise run wt:env, then start through mise}"
: "${RABBITMQ_VHOST:?.env.worktree is not loaded: run mise run wt:env, then start through mise}"
: "${RABBITMQ_URL:?.env.worktree is not loaded: run mise run wt:env, then start through mise}"
: "${POSTGRES_URL:?.env.worktree is not loaded: run mise run wt:env, then start through mise}"

docker compose -p "gaia-wt$((slot * 10))" -f docker-compose.worktree.yml up -d --wait

# The vhost must exist before the API or worker connects; the management API creates it idempotently.
credentials="${RABBITMQ_URL#amqp://}"
credentials="${credentials%%@*}"
management="http://localhost:${RABBITMQ_MGMT_PORT:-15672}/api"
request_timeout_s=10
deadline=$(( $(date +%s) + 90 ))
until curl -sf --max-time "$request_timeout_s" -o /dev/null -u "$credentials" "$management/overview"; do
  if [ "$(date +%s)" -ge "$deadline" ]; then
    echo "ERROR: RabbitMQ's management API at $management did not answer within 90s." >&2
    exit 1
  fi
  sleep 2
done
curl -sfS --max-time "$request_timeout_s" -o /dev/null -u "$credentials" -X PUT "$management/vhosts/$RABBITMQ_VHOST"
user="${credentials%%:*}"
curl -sfS --max-time "$request_timeout_s" -o /dev/null -u "$credentials" -X PUT -H 'content-type: application/json' \
  -d '{"configure":".*","write":".*","read":".*"}' "$management/permissions/$RABBITMQ_VHOST/$user"

"$script_dir/ensure-postgres-db.sh"
echo "worktree infra: Redis on :$WT_REDIS_PORT, RabbitMQ vhost $RABBITMQ_VHOST, Postgres database ${POSTGRES_URL##*/}"
