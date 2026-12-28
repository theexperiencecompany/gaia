#!/usr/bin/env bash
# sim-stack.sh — the sim stack a browser e2e lane boots and drives: the API,
# (which runs the ARQ queues in-process) and the web dev server against the
# scripted LLM stub, with the dev auth bypass on (what `mise dev --sim` runs locally).
#
# Subcommands:
#   up    Start the stub, API and web, wait until each answers (the API's
#         queue worker by its ARQ health key), and
#         publish the endpoints the Playwright and bot harnesses read to $GITHUB_ENV.
#   space <dir>  Print how full the filesystem holding the web build output is, as an error once it is
#         full: the web server then answers 500 and the specs fail on missing elements.
#
# Env contract:
#   up    OUT_DIR (required: each process logs to <name>.log there),
#         POSTGRES_URL and the other service URLs
#         (test-services.sh prepare), GITHUB_ENV,
#         BOOT_TIMEOUT_SECONDS (default 600).
set -euo pipefail

# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

API_PORT=18400
WEB_PORT=3000
LLM_STUB_PORT=9797
DEV_USER="dev@gaia.local"
# The dev server stops being able to write a few MB before df says 100.
FULL_PERCENT=98

# Starts one process in the background, logging to $OUT_DIR/<name>.log; prints its pid.
_start() {
  local name="$1" dir="$2"
  shift 2
  (cd "$dir" && exec nohup "$@" > "$OUT_DIR/$name.log" 2>&1 < /dev/null) &
  echo "$!"
}

# Waits until a URL answers 200 while its process lives.
_await() {
  local name="$1" pid="$2" url="$3" deadline=$((SECONDS + ${BOOT_TIMEOUT_SECONDS:-600}))
  until curl -fs -o /dev/null "$url"; do
    kill -0 "$pid" 2> /dev/null || ci_die "$name exited while starting (see $name.log)"
    ((SECONDS < deadline)) || ci_die "$name did not answer $url within ${BOOT_TIMEOUT_SECONDS:-600}s (see $name.log)"
    sleep 0.5
  done
  ci_ok "$name: answering on $url after ${SECONDS}s"
}

# Waits until the API's ARQ queue worker polls its queue (its health key is written) while the API lives:
# a queue that never starts otherwise leaves every job-driven spec failing for the whole run.
_await_queue_worker() {
  local pid="$1"
  (cd "$REPO_ROOT/apps/api" && API_PID="$pid" BOOT_SECONDS="${BOOT_TIMEOUT_SECONDS:-600}" \
    uv run --frozen --no-sync python - << 'PY'
import os
import socket
import sys
import time

import redis

client = redis.Redis.from_url(os.environ["REDIS_URL"])
key = f"arq:health:{socket.gethostname()}"
deadline = time.monotonic() + float(os.environ["BOOT_SECONDS"])
while not client.exists(key):
    try:
        os.kill(int(os.environ["API_PID"]), 0)
    except ProcessLookupError:
        sys.exit("the API exited before its ARQ queue worker started (see api.log)")
    if time.monotonic() > deadline:
        sys.exit(f"the API's ARQ queue worker did not poll its queue within {os.environ['BOOT_SECONDS']}s (see api.log)")
    time.sleep(0.25)
PY
  ) || ci_die "the API's ARQ queue worker never served its queue"
  ci_ok "queue worker: polling its queue after ${SECONDS}s"
}

cmd_up() {
  : "${OUT_DIR:?OUT_DIR is required}"
  : "${POSTGRES_URL:?POSTGRES_URL is required (test-services.sh prepare)}"
  : "${GITHUB_ENV:?GITHUB_ENV is required}"
  mkdir -p "$OUT_DIR"

  # The sim profile: development (the only ENV that admits the bypass and the
  # stub), every request as the dev user, every model call to the stub.
  export ENV=development
  export DEV_AUTH_BYPASS_EMAIL="$DEV_USER"
  export GAIA_SIM_MODE=1
  # The suites drive the one dev user far faster than a person: past the per-user request ceiling.
  export DEV_UNLIMITED_RATE_LIMITS=1
  # Off everywhere else until the founder turns it on; the e2e suite and web-screens drive it here.
  export ENABLE_ACCOUNT_DELETION=true
  export OPENROUTER_BASE_URL="http://localhost:$LLM_STUB_PORT/api/v1"
  # JEV (the approval reply classifier, reactions) is asked on the OpenRouter key, at the
  # stub's Decisions route; an unscripted call is refused there like an unpaid account.
  export OPENROUTER_API_KEY="sk-stub-dev" # pragma: allowlist secret
  export NEXT_PUBLIC_API_BASE_URL="http://localhost:$API_PORT/api/v1/"
  export FRONTEND_URL="http://localhost:$WEB_PORT"
  export HOST="http://localhost:$API_PORT"
  export LLM_STUB_PORT WEB_PORT API_PORT
  # shellcheck source=scripts/ci/lib/fixture-env.sh
  source "$REPO_ROOT/scripts/ci/lib/fixture-env.sh"

  local stub api web="" web_ready=""
  # Use the synced API venv for llm-stub (already has fastapi + uvicorn) to skip PEP-723 venv creation,
  # and boot stub, API, and web in parallel instead of serializing API/web behind stub startup.
  stub=$(_start llm-stub "$REPO_ROOT/apps/api" uv run --frozen --no-sync \
    python "$REPO_ROOT/tools/llm-stub/server.py")
  api=$(_start api "$REPO_ROOT/apps/api" uv run --frozen --no-sync \
    uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" --log-level info --no-access-log)
  if [[ "${SIM_STACK_WEB:-true}" == "true" ]]; then
    if [[ "${CI:-}" == "true" ]]; then
      # Committed area-css / image-tones / wake-word assets are already verified in CI; skip predev.
      web=$(_start web "$REPO_ROOT/apps/web" pnpm exec next dev --turbopack --port "$WEB_PORT")
    else
      web=$(_start web "$REPO_ROOT/apps/web" pnpm run dev)
    fi
    # Asked while the API boots: Next compiles the page on its first request.
    _await web "$web" "http://localhost:$WEB_PORT/" &
    web_ready=$!
    # It holds this script's output open, so a failure below must not leave it polling.
    trap "kill $web_ready 2> /dev/null || true" EXIT
  fi
  _await llm-stub "$stub" "http://localhost:$LLM_STUB_PORT/health"
  _await api "$api" "http://localhost:$API_PORT/health"
  _await_queue_worker "$api"
  if [[ -n "$web_ready" ]]; then wait "$web_ready"; fi

  {
    echo "API_PORT=$API_PORT"
    echo "WEB_PORT=$WEB_PORT"
    echo "DEV_USER=$DEV_USER"
    # What the bot harness reads (apps/bots config): the API, its bot key, the web app.
    echo "GAIA_API_URL=http://localhost:$API_PORT"
    echo "GAIA_BOT_API_KEY=$GAIA_BOT_API_KEY"
    echo "FRONTEND_URL=$FRONTEND_URL"
    # A later step that loads the API settings (payment_setup.py) refuses to boot without it.
    echo "BROWSER_TAKEOVER_TOKEN_SECRET=$BROWSER_TAKEOVER_TOKEN_SECRET"
    echo "BOT_LOG_HASH_SECRET=$BOT_LOG_HASH_SECRET"
  } >> "$GITHUB_ENV"
  ci_ok "sim stack: web http://localhost:$WEB_PORT, API http://localhost:$API_PORT"
}

cmd_space() {
  local dir="$1" size used percent
  [ -d "$dir" ] || return 0
  read -r size used percent < <(df -Pm "$dir" | awk 'NR == 2 { print $2, $3, $5 + 0 }')
  if ((percent >= FULL_PERCENT)); then
    echo "::error::${dir} is full (${used} of ${size} MB): the web server answers 500 from then on, so the failed specs say nothing about the change. Give its tmpfs more room in the workflow."
  else
    ci_ok "${dir}: ${used} of ${size} MB used"
  fi
}

usage() {
  echo "Usage: sim-stack.sh up | space <dir>" >&2
}

main() {
  local sub="${1:-}"
  shift || true
  case "$sub" in
    up) cmd_up "$@" ;;
    space) cmd_space "$@" ;;
    *)
      usage
      exit 2
      ;;
  esac
}

main "$@"
