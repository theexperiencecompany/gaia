#!/usr/bin/env bash
# Create this worktree's Postgres database in the dev postgres container when it is missing.
#
# The database is the one POSTGRES_URL names (its path, without query options). Idempotent, and
# it never drops anything.
#
# Usage: ensure-postgres-db.sh [--name]

set -euo pipefail

: "${POSTGRES_URL:?.env.worktree is not loaded: run mise run wt:env, then start through mise}"
database="${POSTGRES_URL##*/}"
database="${database%%\?*}"

# `--name` prints the database name, so every consumer shares this one parse of the URL.
if [ "${1:-}" = "--name" ]; then
  echo "$database"
  exit 0
fi

# The dev container's own superuser (docker-compose.yml), whatever role the URL names.
user=postgres

exists="$(docker exec postgres psql -U "$user" -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = '$database'")"
if [ -z "$exists" ]; then
  docker exec postgres psql -U "$user" -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"$database\"" >/dev/null
  echo "created Postgres database $database"
fi
