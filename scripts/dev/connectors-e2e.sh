#!/usr/bin/env bash
# Every catalog connector's real flow against the provider simulator (`mise connectors:e2e [ids...]`).
#
# Real Mongo, Redis and Postgres (this machine's test-services lane), the real docker runner and
# the simulator in tools/provider-sim: only the provider is a stand-in. The first run of each
# connector builds its runner image, which downloads the CLI or SDK. Docker is required.
# Ids are catalog connector ids (github-cli, resend, ...); none runs them all.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
select=()
expr=""
for id in "$@"; do
  [[ -n "$id" ]] || continue
  expr="${expr:+$expr or }$id"
done
if [[ -n "$expr" ]]; then
  select=(-k "$expr")
fi

cd "$repo_root"
exec bash scripts/ci/test-services.sh exec -- bash scripts/dev/test-one.sh \
  apps/api/tests/e2e/connectors -m connector_e2e ${select[@]+"${select[@]}"}
