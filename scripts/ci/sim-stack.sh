#!/usr/bin/env bash
# sim-stack.sh — the sim stack a browser e2e lane boots and drives: the API,
# (which runs the ARQ queues in-process) and the web dev server against the
# scripted LLM stub, with the dev auth bypass on (what `mise dev --sim` runs locally).
#
# Subcommands:
#   up    Start the stub, API and web, wait until each answers (the API's
#         queue worker by its ARQ health key), and
#         publish the endpoints the Playwright and bot harnesses read to $GITHUB_ENV.
#
# Env contract:
#   up    OUT_DIR (required: each process logs to <name>.log there),
#         POSTGRES_URL and the other service URLs
#         (test-services.sh prepare), GITHUB_ENV,
#         BOOT_TIMEOUT_SECONDS (default 600: a cold boot indexes the tool
#         catalog, which has taken over 180s).
set -euo pipefail

# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

API_PORT=18400
WEB_PORT=3000
LLM_STUB_PORT=9797
DEV_USER="dev@gaia.local"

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
  until curl -fsS -o /dev/null "$url"; do
    kill -0 "$pid" 2> /dev/null || ci_die "$name exited while starting (see $name.log)"
    ((SECONDS < deadline)) || ci_die "$name did not answer $url within ${BOOT_TIMEOUT_SECONDS:-600}s (see $name.log)"
    sleep 2
  done
  ci_ok "$name: answering on $url after ${SECONDS}s"
}

# Waits until the API's ARQ queue worker polls its queue (its health key is written) while the API lives:
# a queue that never starts otherwise leaves every job-driven spec failing for the whole run.
_await_queue_worker() {
  local pid="$1"
  (cd "$REPO_ROOT/apps/api" && API_PID="$pid" BOOT_SECONDS="${BOOT_TIMEOUT_SECONDS:-600}" \
    LOG_LEVEL=ERROR uv run --frozen --no-sync python - << 'PY'
import os
import sys
import time

import redis

from app.config.settings import settings
from app.workers.config.worker_settings import WorkerSettings

client = redis.Redis.from_url(settings.REDIS_URL)
deadline = time.monotonic() + float(os.environ["BOOT_SECONDS"])
while not client.exists(WorkerSettings.health_check_key):
    try:
        os.kill(int(os.environ["API_PID"]), 0)
    except ProcessLookupError:
        sys.exit("the API exited before its ARQ queue worker started (see api.log)")
    if time.monotonic() > deadline:
        sys.exit(f"the API's ARQ queue worker did not poll its queue within {os.environ['BOOT_SECONDS']}s (see api.log)")
    time.sleep(2)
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
  export OPENROUTER_BASE_URL="http://localhost:$LLM_STUB_PORT/api/v1"
  # Hosted memory embeddings are asked of the stub, on a stub OpenAI key.
  export OPENAI_EMBEDDINGS_BASE_URL="http://localhost:$LLM_STUB_PORT/api/v1"
  export OPENAI_API_KEY="sk-stub-dev" # pragma: allowlist secret
  # JEV (the approval reply classifier, reactions) is asked on the OpenRouter key, at the
  # stub's Decisions route; an unscripted call is refused there like an unpaid account.
  export OPENROUTER_API_KEY="sk-stub-dev" # pragma: allowlist secret
  export NEXT_PUBLIC_API_BASE_URL="http://localhost:$API_PORT/api/v1/"
  export FRONTEND_URL="http://localhost:$WEB_PORT"
  export HOST="http://localhost:$API_PORT"
  export LLM_STUB_PORT WEB_PORT API_PORT
  # Fixture keys, as tests/offline_env.py provisions them: the auth middleware
  # builds a WorkOS client the bypass never calls, and agent/MCP tokens need a key.
  export WORKOS_API_KEY="sk_test_fake" WORKOS_CLIENT_ID="client_fake" WORKOS_COOKIE_PASSWORD="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  export MCP_ENCRYPTION_KEY="dGVzdF9tY3BfZW5jcnlwdGlvbl9rZXlfMzJfYnl0ZXM=" # pragma: allowlist secret
  export AGENT_SECRET="test-agent-secret-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx" # pragma: allowlist secret
  # The bot API key the harness authenticates with, and the bot session token secret.
  export GAIA_BOT_API_KEY="sim-bot-api-key-xxxxxxxxxxxxxxxxxxxxxxxx" # pragma: allowlist secret
  export BOT_SESSION_TOKEN_SECRET="sim-bot-session-secret-xxxxxxxxxxxxxxxxxxxxxxxx" # pragma: allowlist secret
  export BROWSER_TAKEOVER_TOKEN_SECRET="sim-browser-takeover-secret-xxxxxxxxxxxxxxxxxxxx" # pragma: allowlist secret

  local stub api web
  stub=$(_start llm-stub "$REPO_ROOT" uv run tools/llm-stub/server.py)
  _await llm-stub "$stub" "http://localhost:$LLM_STUB_PORT/health"
  api=$(_start api "$REPO_ROOT/apps/api" uv run --frozen --no-sync \
    uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" --log-level info --no-access-log)
  web=$(_start web "$REPO_ROOT/apps/web" pnpm run dev)
  _await api "$api" "http://localhost:$API_PORT/health"
  _await_queue_worker "$api"
  _await web "$web" "http://localhost:$WEB_PORT/"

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
    echo "BOT_LOG_HASH_SECRET=0000000000000000000000000000000000000000000000000000000000000000" # pragma: allowlist secret
  } >> "$GITHUB_ENV"
  ci_ok "sim stack: web http://localhost:$WEB_PORT, API http://localhost:$API_PORT"
}

usage() {
  echo "Usage: sim-stack.sh up" >&2
}

main() {
  local sub="${1:-}"
  shift || true
  case "$sub" in
    up) cmd_up "$@" ;;
    *)
      usage
      exit 2
      ;;
  esac
}

main "$@"
