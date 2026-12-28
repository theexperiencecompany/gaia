#!/usr/bin/env bash
# The Postgres schema gates, run under `test-services.sh exec` so a worktree with no
# apps/api/.env has every setting the app's import chain needs, and each gate gets the lane's
# own database; `lint` reads no database, so it runs without (`mise db:check`, `db:lint`,
# `db:schema-lint`, `db:splinter`, `db:plpgsql-check`; the nx targets api:db-* run the same
# commands, which is how CI runs them).
#
#   check          migrate the lane's Postgres to head, then `alembic check` (models and
#                  migrations agree), then schema_parity.py for what alembic check skips:
#                  CHECK expressions, index definitions, defaults and comments
#   lint           squawk over `alembic upgrade 0001_baseline:head --sql`. The SQL is written to
#                  a file first: piped straight in, a failed generation reached squawk as empty
#                  input and reported "Found 0 issues" with exit 0.
#   schema-lint    migrate a scratch database to head, lint it with tbls, then schema_db.py
#                  check: the rules no linter knows, pg-index-health and the role timeouts
#   splinter       the vendored Supabase splinter lints over a freshly migrated scratch database
#   plpgsql-check  plpgsql_check over every PL/pgSQL function of a freshly migrated scratch
#                  database, each trigger function against every table it fires on
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
uv_bin="$(bash "$repo_root/scripts/dev/real-uv.sh")"
# The suite's fake secrets, so a newly required deployment secret cannot break a gate.
alembic=("$uv_bin" run --frozen --group backend python scripts/alembic_offline.py)
schema_db=("$uv_bin" run --frozen --group backend python scripts/schema_db.py)
cd "$repo_root/apps/api"

case "${1:-}" in
  check)
    # Migrate gaia_test_schema ONCE and reuse it across alembic check, schema_parity,
    # and the sibling schema-lint / splinter / plpgsql-check gates (saves 2 full migrations).
    dsn="$("${schema_db[@]}" ensure)"
    migrated_db="${dsn##*/}"
    migrated_db="${migrated_db%%\?*}"
    POSTGRES_URL="$dsn" DATABASE_URL="$dsn" "${alembic[@]}" check
    "$uv_bin" run --frozen --group backend python scripts/schema_parity.py --migrated-db "$migrated_db"
    ;;
  lint)
    sql_file="$(mktemp)"
    trap 'rm -f "$sql_file"' EXIT
    if ! "${alembic[@]}" upgrade 0001_baseline:head --sql >"$sql_file"; then
      echo "db:lint: alembic could not generate the migration SQL (see above)" >&2
      exit 1
    fi
    if ! grep -q '[^[:space:]]' "$sql_file"; then
      echo "db:lint: alembic generated no SQL, so there is nothing to lint" >&2
      exit 1
    fi
    squawk --config "$repo_root/config/squawk.toml" "$sql_file"
    ;;
  schema-lint)
    dsn="$("${schema_db[@]}" ensure)"
    tbls lint --config "$repo_root/config/tbls.yml" --dsn "$dsn?sslmode=disable"
    "${schema_db[@]}" check
    ;;
  splinter | plpgsql-check)
    "${schema_db[@]}" --ensure "$1"
    ;;
  *)
    echo "usage: db-gates.sh check|lint|schema-lint|splinter|plpgsql-check" >&2
    exit 2
    ;;
esac
