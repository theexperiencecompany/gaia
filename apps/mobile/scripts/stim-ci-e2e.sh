#!/usr/bin/env bash
# Run the mobile e2e suite inside `stim ci run` on Stim's clean owned simulator.
#
# From the repo root:
#   stim ci build --platform ios --project apps/mobile
#   stim ci run --platform ios --project apps/mobile \
#     --artifacts "$PWD/.context/tmp/stim-ci-results" --timeout 1800 \
#     -- "$PWD/apps/mobile/scripts/stim-ci-e2e.sh"
#
# Stim passes the simulator and recorded build in STIM_CI_*; the e2e config
# reads them as MOBILE_SIM_DEVICE and MOBILE_APP_PATH.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$ROOT"
APP_PATH=$(python3 -c 'import json, os; print(json.load(open(os.environ["STIM_CI_RUN_RESULT"]))["facts"]["appPath"])')
export MOBILE_SIM_DEVICE="$STIM_CI_DEVICE_ID"
export MOBILE_APP_PATH="$APP_PATH"
exec pnpm exec e2e run --config e2e.mobile.config.ts "$@"
