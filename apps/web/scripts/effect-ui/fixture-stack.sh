#!/usr/bin/env bash
# The signed-out / self-host auth fixture pair: a deterministic fixture API plus
# a second Next dev server built as a self-host instance, on their own ports and
# their own dist dir. The main dev stack (`mise dev`) keeps running untouched.
#
# Why: the main API authenticates every request as DEV_AUTH_BYPASS_EMAIL, so
# /login, /signup, /desktop-login, /onboarding and /profile/[id] cannot paint
# their signed-out or unseeded states there. This pair can.
#
#   bash scripts/effect-ui/fixture-stack.sh --detach   # start, print URLs
#   bash scripts/effect-ui/fixture-stack.sh --stop     # stop
#   bash scripts/effect-ui/fixture-stack.sh --status
#   bash scripts/effect-ui/fixture-stack.sh            # foreground, Ctrl-C stops
#
# Then: node scripts/effect-ui/verify-auth-fixture.mjs
#
# Ports and identity are overridable:
#   FIXTURE_WEB_PORT=4740 FIXTURE_API_PORT=9740
#   FIXTURE_IDENTITY=unseeded|signed_out
#   FIXTURE_AUTH_MODE=local|workos
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
WEB_DIR="$ROOT/apps/web"
STATE_DIR="$ROOT/.context/fixture-stack"
WEB_PORT="${FIXTURE_WEB_PORT:-4740}"
API_PORT="${FIXTURE_API_PORT:-9740}"
DIST_DIR="${FIXTURE_DIST_DIR:-.next-effect-fixture}"
IDENTITY="${FIXTURE_IDENTITY:-unseeded}"
AUTH_MODE="${FIXTURE_AUTH_MODE:-local}"
API_PID_FILE="$STATE_DIR/api.pid"
WEB_PID_FILE="$STATE_DIR/web.pid"

mkdir -p "$STATE_DIR"

FIXTURE_CARD_ID="$(node -e "import('$WEB_DIR/scripts/effect-ui/fixture-api.mjs').then((m) => console.log(m.FIXTURE_CARD_ID))")"
FIXTURE_USER_ID="$(node -e "import('$WEB_DIR/scripts/effect-ui/fixture-api.mjs').then((m) => console.log(m.FIXTURE_USER_ID))")"

usage() {
  sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

stop_stack() {
  for pid_file in "$WEB_PID_FILE" "$API_PID_FILE"; do
    if [[ -f "$pid_file" ]]; then
      pid="$(cat "$pid_file")"
      pkill -P "$pid" 2>/dev/null || true
      kill "$pid" 2>/dev/null || true
      rm -f "$pid_file"
    fi
  done
}

status_stack() {
  local ok=0
  if [[ -f "$WEB_PID_FILE" ]] && kill -0 "$(cat "$WEB_PID_FILE")" 2>/dev/null; then
    echo "web: running (pid $(cat "$WEB_PID_FILE")) on http://localhost:$WEB_PORT"
  else
    echo "web: not running"
    ok=1
  fi
  if [[ -f "$API_PID_FILE" ]] && kill -0 "$(cat "$API_PID_FILE")" 2>/dev/null; then
    echo "api: running (pid $(cat "$API_PID_FILE")) on http://localhost:$API_PORT"
  else
    echo "api: not running"
    ok=1
  fi
  return "$ok"
}

wait_for_url() {
  local name="$1" url="$2" deadline=$((SECONDS + 240))
  until curl -sf -o /dev/null --max-time 2 "$url"; do
    if (( SECONDS > deadline )); then
      echo "timed out waiting for $name ($url)" >&2
      echo "last log lines:" >&2
      tail -20 "$STATE_DIR"/*.log >&2 || true
      exit 1
    fi
    sleep 1
  done
}

print_routes() {
  cat <<EOF

Fixture stack ready.
  web  http://localhost:$WEB_PORT
  api  http://localhost:$API_PORT  (identity=$IDENTITY auth_mode=$AUTH_MODE)

Routes (React -> Effect):
  /login                          /login?effect=1
  /signup                         /signup?effect=1
  /desktop-login?server=choose    /desktop-login?server=choose&effect=1   (+ Electron init script)
  /onboarding                     /onboarding?effect=1                    (+ intro-seen init script)
  /profile/$FIXTURE_CARD_ID  /profile/$FIXTURE_CARD_ID?effect=1

Init scripts the visual manifest must apply:
  onboarding: localStorage.setItem("gaia.onboarding.introSeen.$FIXTURE_USER_ID", "1")
  desktop:    window.api = { isElectron: true, ... }   (see verify-auth-fixture.mjs)
  both:       hide nextjs-portal and [id^='agentation'] before the screenshot

Logs: $STATE_DIR/{api,web}.log
Stop: bash scripts/effect-ui/fixture-stack.sh --stop
EOF
}

case "${1:-}" in
  --help | -h)
    usage
    exit 0
    ;;
  --stop)
    stop_stack
    echo "fixture stack stopped"
    exit 0
    ;;
  --status)
    status_stack
    exit $?
    ;;
  --detach) ;;
  "") ;;
  *)
    echo "unknown argument: $1" >&2
    usage >&2
    exit 2
    ;;
esac

if status_stack >/dev/null 2>&1; then
  echo "fixture stack already running:"
  status_stack
  print_routes
  exit 0
fi
stop_stack

FIXTURE_API_PORT="$API_PORT" FIXTURE_IDENTITY="$IDENTITY" FIXTURE_AUTH_MODE="$AUTH_MODE" \
  nohup node "$WEB_DIR/scripts/effect-ui/fixture-api.mjs" \
  </dev/null >"$STATE_DIR/api.log" 2>&1 &
echo $! >"$API_PID_FILE"

(
  cd "$WEB_DIR"
  TZ=UTC \
    NEXT_DIST_DIR="$DIST_DIR" \
    NEXT_PUBLIC_GAIA_SELFHOST=true \
    NEXT_PUBLIC_API_BASE_URL="http://localhost:$API_PORT/api/v1/" \
    nohup pnpm exec next dev --turbopack --port "$WEB_PORT" \
    </dev/null >"$STATE_DIR/web.log" 2>&1 &
  echo $! >"$WEB_PID_FILE"
)

wait_for_url "fixture api" "http://localhost:$API_PORT/health"
wait_for_url "fixture web" "http://localhost:$WEB_PORT/login"
print_routes

if [[ "${1:-}" == "--detach" ]]; then
  exit 0
fi

trap 'stop_stack' EXIT INT TERM
while true; do
  if ! kill -0 "$(cat "$WEB_PID_FILE")" 2>/dev/null || ! kill -0 "$(cat "$API_PID_FILE")" 2>/dev/null; then
    echo "a fixture process exited; see $STATE_DIR/*.log" >&2
    tail -20 "$STATE_DIR"/*.log >&2 || true
    exit 1
  fi
  sleep 2
done
