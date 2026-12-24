#!/usr/bin/env bash
# Keep a cloudflared quick tunnel to the local API up for the mobile QR flow.
#
#   bash scripts/dev/mobile-qr-tunnel.sh [api_port]
#
# Quick-tunnel URLs are ephemeral: they die with the process and change on every
# restart. This script starts the tunnel once, remembers its PID/URL under
# .context/, and rewrites NEXT_PUBLIC_MOBILE_API_ORIGIN in apps/web/.env.local
# whenever the URL changes, so a dead tunnel costs one command instead of
# hand-editing env. The QR also carries NEXT_PUBLIC_MOBILE_API_FALLBACK_ORIGIN
# (LAN IP) as a second origin, so the phone can still claim on the same Wi-Fi.
#
# After the URL changes, restart the web dev server (Next.js reads env at boot).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PORT="${1:-8120}"
STATE_DIR="$ROOT/.context"
PID_FILE="$STATE_DIR/mobile-tunnel.pid"
URL_FILE="$STATE_DIR/mobile-tunnel.url"
LOG_FILE="$STATE_DIR/mobile-tunnel.log"
ENV_FILE="$ROOT/apps/web/.env.local"

mkdir -p "$STATE_DIR"

update_env() {
  local url="$1"
  [ -f "$ENV_FILE" ] || : > "$ENV_FILE"
  if grep -q '^NEXT_PUBLIC_MOBILE_API_ORIGIN=' "$ENV_FILE"; then
    local tmp
    tmp="$(mktemp)"
    sed "s|^NEXT_PUBLIC_MOBILE_API_ORIGIN=.*|NEXT_PUBLIC_MOBILE_API_ORIGIN=$url|" "$ENV_FILE" > "$tmp"
    mv "$tmp" "$ENV_FILE"
  else
    printf 'NEXT_PUBLIC_MOBILE_API_ORIGIN=%s\n' "$url" >> "$ENV_FILE"
  fi
}

if [ -f "$PID_FILE" ] && [ -f "$URL_FILE" ]; then
  PID="$(cat "$PID_FILE")"
  URL="$(cat "$URL_FILE")"
  if kill -0 "$PID" 2>/dev/null; then
    update_env "$URL"
    echo "Tunnel already running (pid $PID): $URL"
    exit 0
  fi
fi

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "cloudflared is not installed (brew install cloudflared)" >&2
  exit 1
fi

echo "Starting cloudflared quick tunnel to http://localhost:$PORT ..."
cloudflared tunnel --url "http://localhost:$PORT" --no-autoupdate > "$LOG_FILE" 2>&1 &
PID=$!
echo "$PID" > "$PID_FILE"

URL=""
for _ in $(seq 1 40); do
  URL="$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG_FILE" | head -1 || true)"
  [ -n "$URL" ] && break
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "cloudflared exited before printing a URL; see $LOG_FILE" >&2
    exit 1
  fi
  sleep 1
done

if [ -z "$URL" ]; then
  kill "$PID" 2>/dev/null || true
  echo "No tunnel URL after 40s; see $LOG_FILE" >&2
  exit 1
fi

echo "$URL" > "$URL_FILE"
update_env "$URL"
echo "Tunnel ready (pid $PID): $URL"
echo "NEXT_PUBLIC_MOBILE_API_ORIGIN updated in apps/web/.env.local — restart the web dev server to pick it up."
