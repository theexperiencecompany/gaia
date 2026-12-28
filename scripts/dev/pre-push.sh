#!/usr/bin/env bash
# The CI lanes this push touches (mise ci:local), then mutation on the app modules it changes
# (mise mutation:one): a survivor found here costs a minute, in the merge queue it ejects the PR.
# Git's own pre-push hook.
# Not a prek hook: prek stashes every uncommitted change around the hooks it runs,
# and an edit made during this multi-minute check was lost when the stash came back.
#   scripts/dev/pre-push.sh install   write the hook (mise run pre-commit:install does)
#   scripts/dev/pre-push.sh           run the check (what the hook calls)
set -euo pipefail

if [ "${1:-}" = "install" ]; then
  hook="$(git rev-parse --git-path hooks)/pre-push"
  mkdir -p "$(dirname "$hook")"
  # The hooks directory is shared by every worktree, so the hook runs the pushing
  # worktree's own copy and skips on a branch that predates this script.
  cat > "$hook" <<'HOOK'
#!/bin/sh
script="$(git rev-parse --show-toplevel)/scripts/dev/pre-push.sh"
if [ ! -x "$script" ]; then
  echo "pre-push: this branch predates scripts/dev/pre-push.sh; merge master to get the CI check." >&2
  exit 0
fi
exec "$script" "$@"
HOOK
  chmod +x "$hook"
  echo "pre-push hook installed at $hook"
  exit 0
fi

cd "$(git rev-parse --show-toplevel)"
# The checks read this checkout, never the pushed commit, so say when the two differ.
head="$(git rev-parse HEAD)"
while read -r local_ref local_sha _; do
  if [[ -n "$local_sha" && ! "$local_sha" =~ ^0+$ && "$local_sha" != "$head" ]]; then
    echo "pre-push: $local_ref is not what is checked out here; the checks below say nothing about it" >&2
  fi
done
if ! git diff --quiet HEAD --; then
  echo "pre-push: the checks read these uncommitted changes, not the commit you push. One that undoes a committed change hides it from them:" >&2
  git diff --name-only HEAD -- | sed 's/^/  /' >&2
fi
# Git points a hook at this repository through GIT_DIR. A test that runs `git init` in a
# temporary folder would then set core.bare on it, which breaks every worktree.
# shellcheck disable=SC2046  # one name per word, as unset wants them
unset $(git rev-parse --local-env-vars)
mise ci:local
exec mise mutation:one
