#!/usr/bin/env bash
# Run test files with apps/api's pytest setup, minus xdist (`mise test:one`).
#
# pytest runs from apps/api, so a path is first resolved from the directory mise
# was run in (MISE_ORIGINAL_CWD): `scripts/ci/tests/x.py` from the repo root and
# `tests/unit/x.py` from apps/api both work. A path that does not exist there
# (flags, `-k` expressions, the old apps/api-relative form from the root) is
# passed through unchanged for pytest to resolve or reject.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
caller_dir="${MISE_ORIGINAL_CWD:-$PWD}"

args=()
for arg in "$@"; do
  path="${arg%%::*}"
  if [[ "$arg" != -* && "$arg" != /* && -e "$caller_dir/$path" ]]; then
    arg="$caller_dir/$arg"
  fi
  args+=("$arg")
done

cd "$repo_root/apps/api"
# -c pins the config: pytest picks its rootdir from the paths' common ancestor, so one
# path outside apps/api dropped pytest.ini (asyncio_mode=auto) and failed every async test.
# The real uv, never mise's shim: a shim re-applies the worktree's .env.worktree over the
# caller's environment, so under `test-services.sh exec` the lane's REDIS_URL and Mongo
# lost to the dev stack's and every services test reached the wrong (or no) database.
uv_bin="$(command -v uv)"
case "$uv_bin" in
  */mise/shims/uv) uv_bin="$(mise which uv)" ;;
esac
exec "$uv_bin" run --group backend --group dev pytest -c pytest.ini -p no:xdist -q ${args[@]+"${args[@]}"}
