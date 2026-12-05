#!/usr/bin/env bash
# Print the path of the real uv binary, never mise's shim.
#
# A shim re-applies the worktree's .env.worktree over the caller's environment, so a
# command run under `test-services.sh exec` through it reaches the dev stack's Redis,
# Mongo and Postgres instead of the lane's. A shim is a symlink to the mise binary
# wherever MISE_SHIMS_DIR puts it.
set -euo pipefail

uv_bin="$(command -v uv)"
if [[ "$(basename "$(readlink -f "$uv_bin")")" == mise ]]; then
  uv_bin="$(mise which uv)"
fi
printf '%s\n' "$uv_bin"
