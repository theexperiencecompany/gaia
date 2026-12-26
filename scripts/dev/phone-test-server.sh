#!/usr/bin/env bash
# The server GAIA Dev's "Test people" sign in to: this checkout's API on the scripted model, with its own
# database and a pretend App Store, kept running by systemd on a Linux machine of the tailnet.
#
#   phone-test-server.sh up        make what is missing, then start it (or restart it on new code)
#   phone-test-server.sh down      stop it, keeping its people
#   phone-test-server.sh purge     stop it and delete its database, its queue and its key
#   phone-test-server.sh status    what runs, and the address for EXPO_PUBLIC_TEST_SERVER_URL
#
# Reached only over Tailscale. It holds no real key: no model, email, Dodo or Apple account.

set -euo pipefail

root="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
state="${PHONE_TEST_STATE:-$HOME/.local/state/gaia-phone-test}"
units="$HOME/.config/systemd/user"
https_port=17444
api_port=8410
stub_port=10410
postgres_port=6540
redis_port=7540
rabbit_port=6780
min_free_gb=15
containers=(gaia-phone-test-postgres gaia-phone-test-redis gaia-phone-test-rabbitmq)
services=(gaia-phone-test-llm gaia-phone-test-api)
# The images CI's service tests run on (scripts/ci/lib/service-images.sh).
source "$root/scripts/ci/lib/service-images.sh"

address() {
  echo "https://$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))'):$https_port"
}

# Tailscale hands the port to the API. Only root may set that, once; it outlives restarts.
is_served() {
  [[ "$(tailscale serve status --json)" == *"\"http://127.0.0.1:$api_port\""* ]]
}

require_disk() {
  local free
  free="$(df --output=avail -BG "$HOME" | tail -1 | tr -dc 0-9)"
  [ "$free" -ge "$min_free_gb" ] || { echo "ERROR: only ${free} GB free, and this stops below ${min_free_gb} GB." >&2; exit 1; }
}

# Runs once: a container that exists is started, never replaced, so its people stay.
container() {
  local name="$1"
  shift
  docker start "$name" >/dev/null 2>&1 || docker run -d --restart unless-stopped --name "$name" "$@" >/dev/null
}

make_store_key() {
  [ -s "$state/store.key" ] && return
  openssl ecparam -name prime256v1 -genkey -noout | openssl pkcs8 -topk8 -nocrypt -outform DER -out "$state/store.key"
  openssl req -new -x509 -days 3650 -subj "/CN=GAIA pretend App Store" -keyform DER -key "$state/store.key" \
    -outform DER -out "$state/store.cer"
}

write_env() {
  cat >"$state/env" <<ENV
ENV=development
HOST=$(address)
FRONTEND_URL=http://localhost:3000
DATABASE_URL=postgresql://gaia:gaia@127.0.0.1:$postgres_port/gaia
POSTGRES_URL=postgresql://gaia:gaia@127.0.0.1:$postgres_port/gaia
REDIS_URL=redis://127.0.0.1:$redis_port/0
RABBITMQ_URL=amqp://guest:guest@127.0.0.1:$rabbit_port/
DEV_AUTH_BYPASS_EMAIL=delivered+phone-default@resend.dev
GAIA_SIM_MODE=1
LLM_STUB_PORT=$stub_port
OPENROUTER_BASE_URL=http://127.0.0.1:$stub_port/api/v1
LANGFUSE_HOST=
APPLE_APP_ID=1
APPLE_LOCAL_STORE_KEY=$(base64 -w0 "$state/store.key")
APPLE_LOCAL_STORE_CERTIFICATE=$(base64 -w0 "$state/store.cer")
ENV
}

unit() {
  local name="$1" about="$2" directory="$3" command="$4"
  cat >"$units/$name.service" <<UNIT
[Unit]
Description=$about
After=docker.service

[Service]
WorkingDirectory=$directory
EnvironmentFile=$state/env
ExecStart=/usr/bin/env bash -c 'source $root/scripts/ci/lib/fixture-env.sh && exec $command'
Restart=always
RestartSec=5
Nice=5

[Install]
WantedBy=default.target
UNIT
}

in_api() {
  (
    cd "$root/apps/api"
    set -a
    # shellcheck source=/dev/null
    source "$state/env"
    source "$root/scripts/ci/lib/fixture-env.sh"
    set +a
    mise exec -- uv run --group backend "$@"
  )
}

cmd_up() {
  require_disk
  mkdir -p "$state" "$units"
  chmod 700 "$state"
  umask 077
  make_store_key
  write_env
  docker build -q -t gaia-postgres:phone-test "$root/infra/docker/postgres" >/dev/null
  container gaia-phone-test-postgres -e POSTGRES_USER=gaia -e POSTGRES_PASSWORD=gaia -e POSTGRES_DB=gaia \
    -p "127.0.0.1:$postgres_port:5432" gaia-postgres:phone-test
  container gaia-phone-test-redis -p "127.0.0.1:$redis_port:6379" "$REDIS_IMAGE"
  container gaia-phone-test-rabbitmq -p "127.0.0.1:$rabbit_port:5672" "$RABBITMQ_IMAGE"
  until docker exec gaia-phone-test-postgres pg_isready -q -h 127.0.0.1 -U gaia; do sleep 1; done
  mise exec -- uv sync --frozen --quiet --directory "$root/apps/api" --group backend
  # Migrates the database to head on its way.
  in_api python -m scripts.seed_dev_plans

  local mise
  mise="$(command -v mise)"
  unit gaia-phone-test-llm "GAIA phone test server: the scripted model" "$root" \
    "$mise exec -- uv run tools/llm-stub/server.py"
  unit gaia-phone-test-api "GAIA phone test server: the API" "$root/apps/api" \
    "$mise exec -- uv run --group backend uvicorn app.main:app --host 127.0.0.1 --port $api_port --log-level info --no-access-log"
  systemctl --user daemon-reload
  systemctl --user enable --quiet "${services[@]}"
  systemctl --user restart "${services[@]}"

  local tries=0
  until curl -sf --max-time 5 -o /dev/null "http://127.0.0.1:$api_port/health/ready"; do
    tries=$((tries + 1))
    [ "$tries" -lt 90 ] || { echo "ERROR: the API is not ready. See: journalctl --user -u gaia-phone-test-api" >&2; exit 1; }
    sleep 2
  done
  cmd_status
}

cmd_down() {
  systemctl --user disable --quiet --now "${services[@]}" 2>/dev/null || true
  docker stop "${containers[@]}" >/dev/null 2>&1 || true
  echo "phone test server down"
}

cmd_purge() {
  cmd_down
  docker rm -fv "${containers[@]}" >/dev/null 2>&1 || true
  rm -rf "$state"
  echo "its database, queue and key are deleted"
}

cmd_status() {
  echo "commit=$(git -C "$root" rev-parse --short HEAD)"
  systemctl --user is-active "${services[@]}" | paste -d' ' <(printf '%s\n' "${services[@]}") - || true
  echo "EXPO_PUBLIC_TEST_SERVER_URL=$(address)"
  is_served || echo "No phone can reach it yet. Once, as root: tailscale serve --bg --https=$https_port http://127.0.0.1:$api_port"
}

case "${1:-}" in
  up | down | purge | status) "cmd_$1" ;;
  *) sed -n '2,12p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
