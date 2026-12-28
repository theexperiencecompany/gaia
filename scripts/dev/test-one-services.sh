#!/usr/bin/env bash
# `mise test:one:services`: test-one.sh against this machine's own test-services lane.
#
# Contract tests need Postgres and Redis, as CI's contract slices start them; RabbitMQ is
# the slowest of the three to be ready, so it starts only when another file is named.
set -euo pipefail

scripts="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -z "${GAIA_TEST_SERVICES_ONLY:-}" ]; then
  only="postgres,redis"
  for arg in "$@"; do
    case "$arg" in
      *.py | *.py::* | */) ;;
      *) [ -d "$arg" ] || continue ;; # a flag, or a flag's value
    esac
    case "$arg" in
      tests/contracts/* | */tests/contracts/*) ;;
      *) only="postgres,redis,rabbitmq" ;;
    esac
  done
  export GAIA_TEST_SERVICES_ONLY="$only"
fi
exec bash "$scripts/ci/test-services.sh" exec -- bash "$scripts/dev/test-one.sh" "$@"
