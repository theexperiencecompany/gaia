#!/usr/bin/env bash
# The Alembic gates, run under `test-services.sh exec` so a worktree with no apps/api/.env
# has every setting the app's import chain needs (`mise db:check`, `mise db:lint`).
#
#   check  migrate the lane's Postgres to head, then `alembic check` (models and
#          migrations agree), then schema_parity.py for what alembic check skips:
#          CHECK expressions, index definitions, defaults and comments
#   lint   squawk over `alembic upgrade 0001_baseline:head --sql`. The SQL is written to
#          a file first: piped straight in, a failed generation reached squawk as empty
#          input and reported "Found 0 issues" with exit 0.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
uv_bin="$(bash "$repo_root/scripts/dev/real-uv.sh")"
# The suite's fake secrets, so a newly required deployment secret cannot break a gate.
alembic=("$uv_bin" run --frozen --group backend python scripts/alembic_offline.py)
cd "$repo_root/apps/api"

case "${1:-}" in
  check)
    "${alembic[@]}" upgrade head
    "${alembic[@]}" check
    "$uv_bin" run --frozen --group backend python scripts/schema_parity.py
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
  *)
    echo "usage: db-gates.sh check|lint" >&2
    exit 2
    ;;
esac
