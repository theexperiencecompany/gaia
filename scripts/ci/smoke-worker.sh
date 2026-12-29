#!/usr/bin/env bash
# Boots the built Cloudflare Worker locally (workerd — no account, no traffic)
# and asserts that real routes render and hydrate.
#
# A successful `cf:build` only proves the bundle assembles. Next 16.4 moved
# preview props into `.next/server/preview-props.json`; OpenNext 1.20.2's
# loader rejected it, and every dynamic route returned 500 in production while
# the build stayed green. This runs the thing: each route must answer 200 with
# its own <title> and no Next error page, then a browser loads the pages
# (e2e.worker.config.ts) and fails on any uncaught error or unloaded chunk, and
# on a rendered Tailwind utility no stylesheet on the page defines, or on a
# shared link whose share tags or picture a link preview would skip.
#
#   bash scripts/ci/smoke-worker.sh
#   SMOKE_ROUTES=$'/login Login | GAIA\n/c New Chat | GAIA' bash scripts/ci/smoke-worker.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_ROOT"

PORT="${SMOKE_PORT:-8787}"
BASE_URL="http://127.0.0.1:${PORT}"
# "<route> <expected title>".
DEFAULT_ROUTES=(
  # A prerendered page, through the entrypoint the edge caches.
  "/pricing GAIA Pricing: Pro Plan, Monthly or Yearly"
  # The sign-in page everybody is served saved, and the one the worker renders per request.
  "/login Login | GAIA"
  "/login?error=1 Login | GAIA"
  # A second landing page, so one page's own breakage is not the only signal.
  "/contact Contact the GAIA Team: Get Help or Send Feedback"
  # Outside [locale]: the root app tree, with its own layout.
  "/connect Connect an integration"
  # The whole (main) app shell, on a route the worker renders per request; middleware does no auth redirect.
  "/c/00000000-0000-0000-0000-000000000000 GAIA - Your Personal AI Assistant"
)
ROUTES=()
if [[ -n "${SMOKE_ROUTES:-}" ]]; then
  while IFS= read -r line; do ROUTES+=("$line"); done <<<"$SMOKE_ROUTES"
else
  ROUTES=("${DEFAULT_ROUTES[@]}")
fi
LOG="$(mktemp)"
BODY="$(mktemp)"
PID=""

# The worker is wrangler -> node -> workerd. It runs in a process group of its
# own (set -m) so all three stop together; wrangler is exec'd from its bin
# rather than through `pnpm exec`, whose binary re-spawns in a new group.
cleanup() {
  if [[ -n "$PID" ]]; then
    kill -TERM -- "-$PID" 2>/dev/null || true
    for _ in $(seq 1 20); do
      kill -0 -- "-$PID" 2>/dev/null || break
      sleep 0.5
    done
    kill -KILL -- "-$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
  fi
  rm -f "$LOG" "$BODY"
}
trap cleanup EXIT

if [[ ! -f apps/web/.open-next/worker.js ]]; then
  echo "::error::no worker bundle at apps/web/.open-next — run cf:build first"
  exit 1
fi

set -m
( cd apps/web && exec node_modules/.bin/wrangler dev --port "$PORT" >"$LOG" 2>&1 ) &
PID=$!
set +m

for _ in $(seq 1 90); do
  grep -q "Ready on" "$LOG" && break
  sleep 1
done
if ! grep -q "Ready on" "$LOG"; then
  echo "::error::the worker did not boot"
  tail -30 "$LOG"
  exit 1
fi

fail=0
for entry in "${ROUTES[@]}"; do
  route="${entry%% *}"
  title="${entry#* }"
  code="$(curl -sS -o "$BODY" -w "%{http_code}" --max-time 30 "${BASE_URL}${route}" || echo 000)"
  if [[ "$code" != "200" ]]; then
    echo "::error::${route} returned ${code}"
  elif grep -q "__next_error__" "$BODY"; then
    echo "::error::${route} rendered the Next error page"
  elif ! grep -qF "<title>${title}</title>" "$BODY"; then
    echo "::error::${route} rendered without <title>${title}</title>"
  else
    echo "smoke: ${route} → 200, <title>${title}</title>"
    continue
  fi
  grep -iE "error|exception|loadManifest|Unexpected" "$LOG" | tail -6 || true
  fail=1
done

# A worker that died mid-check leaves its reason only in this log.
show_worker() {
  kill -0 "$PID" 2>/dev/null || echo "::error::the worker is no longer running"
  echo "worker log, last 40 lines:"
  tail -40 "$LOG"
  if command -v free >/dev/null; then free -m; fi
}

export SMOKE_BASE_URL="$BASE_URL"
# Run Chrome and Safari sequentially (each uses workers: 2) so two browser engines
# never compete with the tmpfs build tree for the 16 GB runner's RAM.
if ! pnpm exec e2e run --config e2e.worker.config.ts --target chrome; then
  echo "::error::the browser check failed on the booted worker"
  show_worker
  fail=1
fi
if ! pnpm exec e2e run --config e2e.worker.config.ts --target safari tests/worker/gaia-files.e2e.ts; then
  echo "::error::the check in Safari's engine failed on the booted worker"
  show_worker
  fail=1
fi

exit "$fail"
