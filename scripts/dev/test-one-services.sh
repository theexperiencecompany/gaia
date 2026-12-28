#!/usr/bin/env bash
# `mise test:one:services`: test-one.sh against this machine's own test-services lane.
#
# Contract tests need Postgres and Redis, as CI's contract slices start them. RabbitMQ is the
# slowest of the three to be ready, so it is left out when every path named is one of theirs.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
contracts="$root/apps/api/tests/contracts"

# resolve <path>: where test-one.sh and pytest find it (the caller's directory, then apps/api),
# with every `..` and link followed; nothing when it is not a file or directory there.
resolve() {
  local base path
  for base in "${MISE_ORIGINAL_CWD:-$PWD}" "$root/apps/api"; do
    path="$1"
    [[ "$path" == /* ]] || path="$base/$1"
    if [ -d "$path" ]; then
      (cd "$path" && pwd -P)
      return
    elif [ -e "$path" ]; then
      echo "$(cd "$(dirname "$path")" && pwd -P)/$(basename "$path")"
      return
    fi
  done
}

if [ -z "${GAIA_TEST_SERVICES_ONLY:-}" ]; then
  named=false
  only_contracts=true
  for arg in "$@"; do
    [[ "$arg" == -* ]] && continue
    found="$(resolve "${arg%%::*}")"
    if [ -z "$found" ]; then
      # A path pytest will reject, or a flag's value (`-k "a or b"`), which names no file.
      [[ "$arg" == *.py* ]] && only_contracts=false
      continue
    fi
    named=true
    case "$found/" in
      "$contracts"/*) ;;
      *) only_contracts=false ;;
    esac
  done
  if $named && $only_contracts; then
    export GAIA_TEST_SERVICES_ONLY="postgres,redis"
  fi
fi
exec bash "$root/scripts/ci/test-services.sh" exec -- bash "$root/scripts/dev/test-one.sh" "$@"
