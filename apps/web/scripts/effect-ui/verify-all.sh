#!/usr/bin/env bash
# One command for the full Effect UI route gate. Run against a live dev stack
# (`mise dev --agent`); the stack is not started here.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
WEB_PORT="${WEB_PORT:-3000}"
API_PORT="${API_PORT:-8000}"
DEV_USER="${DEV_USER:-dev@gaia.local}"
WORKERS="${E2E_WORKERS:-4}"

cd "$ROOT"

echo "== package typecheck =="
mise exec -- pnpm --filter @heygaia/effect-ui typecheck

echo "== package tests =="
mise exec -- pnpm --filter @heygaia/effect-ui test

echo "== web typecheck =="
mise exec -- pnpm --filter gaia type-check

echo "== route manifest freshness =="
node apps/web/scripts/effect-ui/generate-route-manifest.mjs --check

echo "== score =="
node apps/web/scripts/effect-ui/score.mjs

echo "== desktop + mobile visual parity =="
cd apps/web
DEV_USER="$DEV_USER" WEB_PORT="$WEB_PORT" API_PORT="$API_PORT" \
  node scripts/effect-ui/visual-parity.mjs

echo "== Playwright route gate =="
DEV_USER="$DEV_USER" WEB_PORT="$WEB_PORT" API_PORT="$API_PORT" \
  mise exec -- pnpm exec playwright test e2e/effect-ui --workers="$WORKERS"

echo "effect-ui gate passed"
