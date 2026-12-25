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
extras=()
for arg in "$@"; do
  path="${arg%%::*}"
  if [[ "$arg" != -* && "$arg" != /* && -e "$caller_dir/$path" ]]; then
    arg="$caller_dir/$arg"
  fi
  # tools/db-migration's tests run as its nx target does: the tool with its extras installed,
  # and apps/api importable for the conftest's tests.offline_env.
  if [[ "$arg" != -* && "$arg" == *tools/db-migration* && ${#extras[@]} -eq 0 ]]; then
    extras=(--with-editable "$repo_root/tools/db-migration[anonymise]")
    export PYTHONPATH="$repo_root/apps/api${PYTHONPATH:+:$PYTHONPATH}"
  fi
  args+=("$arg")
done

# Started from a git hook, a test's own git calls would act on the repository that ran it.
# shellcheck disable=SC2046 # one name per word
unset $(git rev-parse --local-env-vars)
cd "$repo_root/apps/api"
# -c pins the config: pytest picks its rootdir from the paths' common ancestor, so one
# path outside apps/api dropped pytest.ini (asyncio_mode=auto) and failed every async test.
# The real uv: under `test-services.sh exec` a shim sent every services test to the
# dev stack's Redis and Postgres instead of the lane's.
uv_bin="$(bash "$repo_root/scripts/dev/real-uv.sh")"
# CI's setup installs the Chromium shell the render tests launch; uv does not.
if bash "$repo_root/scripts/ci/browser.sh" needs-playwright-chromium ${args[@]+"${args[@]}"}; then
  "$uv_bin" run --group backend --group dev bash "$repo_root/scripts/ci/browser.sh" install-playwright-chromium python
fi
exec "$uv_bin" run --group backend --group dev ${extras[@]+"${extras[@]}"} pytest -c pytest.ini -p no:xdist -q ${args[@]+"${args[@]}"}
