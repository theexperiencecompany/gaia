#!/usr/bin/env bash
# Connect a connector from a chat platform, end to end (`mise connectors:bots-e2e`).
#
# Boots the provider simulator (docker) and this worktree's sim stack trusting its CA, then plays
# every scenario in apps/bots/harness/scenarios-provider-sim/ through gaia-sim. The scripted model
# and the simulator are stand-ins; the bot pipeline, API, worker, login driver and runner are real.
# Needs Docker. The first run builds the connector's runner image, which downloads its CLI.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

control="$(mktemp -d)"
hold_pid=""
cleanup() {
  touch "$control/stop"
  mise run sim:down >/dev/null 2>&1 || true
  if [[ -n "$hold_pid" ]]; then wait "$hold_pid" 2>/dev/null || true; fi
  rm -rf "$control"
}
trap cleanup EXIT

bash scripts/dev/infisical-run.sh uv run --project apps/api python scripts/dev/connector_sim_hold.py "$control" supabase-cli &
hold_pid=$!
for _ in $(seq 1 450); do
  [[ -f "$control/dir" ]] && break
  kill -0 "$hold_pid" 2>/dev/null || { echo "connectors-bots-e2e: the provider simulator did not start" >&2; exit 1; }
  sleep 2
done
[[ -f "$control/dir" ]] || { echo "connectors-bots-e2e: the provider simulator took too long" >&2; exit 1; }

export CONNECTOR_SIM_CA_PATH="$(cat "$control/ca_path")"
export CONNECTOR_SIM_ADDRESS="$(cat "$control/address")"
export GAIA_PROVIDER_SIM_DIR="$(cat "$control/dir")"
mise infisical dev --sim
BOT_LOG_HASH_SECRET="${BOT_LOG_HASH_SECRET:-$(openssl rand -hex 32)}"
export BOT_LOG_HASH_SECRET

status=0
for scenario in apps/bots/harness/scenarios-provider-sim/*.yaml; do
  bash scripts/dev/infisical-run.sh bash -c "cd apps/bots/harness && pnpm -s exec tsx src/cli.ts run ../../../$scenario" || status=1
done
exit "$status"
