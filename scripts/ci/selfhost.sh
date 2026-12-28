#!/usr/bin/env bash
# selfhost.sh — the self-host stack an end-to-end lane boots and drives.
#
# Subcommands:
#   prepare        Record this checkout as the CLI's install, so `gaia up` boots it. The
#                  record goes in the lane's own CLI config dir (GAIA_CONFIG_DIR),
#                  never the developer's ~/.gaia.
#   prebuild       Start building the images from this checkout in the background, so
#                  they build while the runner installs its tools. `up` builds the same
#                  images and picks up every step that is done or still running.
#   stub           Start the scripted LLM stub (tools/llm-stub) on this host's
#                  private address. Writes base_url to $GITHUB_OUTPUT.
#   up             Build the CLI from this checkout, run `gaia up --yes
#                  --code-sandbox`, and wait until /health/ready answers 200.
#                  Installs the e2e browser meanwhile.
#                  Refuses a machine that already has a self-host install, and a
#                  checkout that already has the settings files it writes.
#   postgres <pause|unpause>
#                  Freeze or thaw the stack's PostgreSQL container.
#   journey        Drive the self-host journey
#                  (tests/selfhost) against the stack `up` booted.
#   logs           Write every stack container's logs, and the CLI's own logs
#                  (the compose build output a failed image build names), into
#                  $OUT_DIR.
#   e2e            The whole lane on this machine, as selfhost-e2e.yml runs it:
#                  prepare, stub, up, journey, then always logs and teardown.
#                  What `nx run cli:selfhost-e2e` runs. The lane shares its
#                  compose project with a real `gaia up`, and teardown deletes that
#                  project's volumes, so it refuses what `up` refuses.
#
# Env contract:
#   every command  RUNNER_TEMP: the lane's CLI config dir is $RUNNER_TEMP/gaia-config
#                  (.selfhost-e2e/gaia-config in the checkout without it).
#   prepare        GITHUB_ACTIONS (installs system packages only on a runner).
#   stub           LLM_STUB_PORT (default 9797), OUT_DIR, GITHUB_OUTPUT.
#   up             IMAGE_TAG (optional: pull gaia + gaia-web at that tag; empty
#                  builds both images from this checkout), WEB_URL (default
#                  http://localhost:3000), READY_TIMEOUT_SECONDS (default 600).
#   journey        LLM_STUB_BASE_URL (stub's base_url), SELFHOST_URL (default
#                  http://localhost:3000).
#   postgres       none.
#   logs           OUT_DIR (required).
#   e2e            OUT_DIR (default .selfhost-e2e/out), IMAGE_TAG as up.
set -euo pipefail

# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
COMPOSE_PROJECT="gaia-selfhost"
# What `gaia up` writes into the checkout it boots, which for this lane is this one.
SETTINGS_FILES=(apps/api/.env packages/cli/selfhost/.env packages/cli/selfhost/.env.bak)
# The CLI reads its config from here (packages/cli/src/lib/config.ts), so `gaia up`
# boots this checkout without touching the developer's own ~/.gaia.
export GAIA_CONFIG_DIR="${RUNNER_TEMP:-$REPO_ROOT/.selfhost-e2e}/gaia-config"

# Prints the container id of one service of the self-host compose project.
_service_container() {
  local service="$1" id
  id=$(docker ps -aq \
    --filter "label=com.docker.compose.project=$COMPOSE_PROJECT" \
    --filter "label=com.docker.compose.service=$service")
  [[ -n "$id" ]] || ci_die "no $COMPOSE_PROJECT container for service '$service'"
  echo "$id"
}

cmd_prepare() {

  if [[ "${GITHUB_ACTIONS:-}" == "true" ]]; then
    df -h /
    # The image store Docker 29 installs with: the runner's older one unpacked the website's
    # 300,000 build files in 82-138 s, this one in about 40 s.
    local config=/etc/docker/daemon.json
    { sudo cat "$config" 2> /dev/null || echo '{}'; } \
      | jq '.features["containerd-snapshotter"] = true' | sudo tee "$config.new" > /dev/null
    sudo mv -f "$config.new" "$config"
    sudo systemctl restart docker
    # What `gaia up` serves gaia.local with, and would stop to install itself.
    nohup sudo sh -c 'apt-get update -qq && apt-get install -y -qq avahi-utils' >/dev/null 2>&1 &
  fi

  # `gaia up` boots the recorded install; record this checkout so it never clones.
  mkdir -p "$GAIA_CONFIG_DIR"
  printf '{\n  "repoPath": "%s"\n}\n' "$REPO_ROOT" > "$GAIA_CONFIG_DIR/config.json"
  ci_ok "selfhost prepare: install recorded at $REPO_ROOT"
}

cmd_prebuild() {

  mkdir -p "$GAIA_CONFIG_DIR/logs"
  # bake, because compose has no output option: the images never leave this machine, and
  # compressing then unpacking the backend's took 67 s. Include docker-compose.selfhost.yml
  # so bake tags the exact image names `gaia up` expects, and record the pid so `up` joins
  # instead of racing a second parallel build.
  cd "$REPO_ROOT/packages/cli/selfhost" # bake reads the file's paths from the working directory
  local pid_file="$GAIA_CONFIG_DIR/logs/prebuild.pid"
  nohup docker buildx bake -f docker-compose.selfhost.yml -f docker-compose.build.yml \
    --allow "fs.read=$REPO_ROOT" \
    --set '*.output=type=docker,compression=uncompressed' --progress plain \
    > "$GAIA_CONFIG_DIR/logs/prebuild.log" 2>&1 &
  local bake_pid=$!
  echo "$bake_pid" > "$pid_file"
  # Remove the PID file once bake finishes so a stale PID can never match a later unrelated process.
  ( while kill -0 "$bake_pid" 2>/dev/null; do sleep 2; done; rm -f "$pid_file" ) >/dev/null 2>&1 &
  ci_ok "selfhost prebuild: building the images in the background (pid $bake_pid)"
}

cmd_stub() {

  : "${OUT_DIR:?OUT_DIR is required}"
  : "${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"
  local port="${LLM_STUB_PORT:-9797}"

  # The containers reach the stub through the host's own private address, the
  # same shape as a LAN model server, which self-host allows as a provider.
  # The source address of the default route, read without sending a packet (a UDP
  # connect only picks a route); `ip route get` does the same but is Linux-only.
  local host_ip
  host_ip=$(python3 -c 'import socket; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("1.1.1.1", 80)); print(s.getsockname()[0])')
  python3 -c 'import ipaddress, sys; sys.exit(0 if ipaddress.ip_address(sys.argv[1]).is_private else 1)' "$host_ip" \
    || ci_die "host address '$host_ip' is not private"

  mkdir -p "$OUT_DIR"
  LLM_STUB_HOST=0.0.0.0 LLM_STUB_PORT="$port" \
    nohup uv run "$REPO_ROOT/tools/llm-stub/server.py" > "$OUT_DIR/llm-stub.log" 2>&1 &
  echo "$!" > "$OUT_DIR/llm-stub.pid"

  local deadline=$((SECONDS + 120))
  until curl -fsS "http://$host_ip:$port/health" > /dev/null 2>&1; do
    ((SECONDS < deadline)) || ci_die "llm-stub did not answer on $host_ip:$port within 120s (see llm-stub.log)"
    sleep 2
  done

  echo "base_url=http://$host_ip:$port/api/v1" >> "$GITHUB_OUTPUT"
  ci_ok "llm-stub: serving on http://$host_ip:$port"
}

cmd_up() {

  _refuse_an_existing_install
  local web_url="${WEB_URL:-http://localhost:3000}"
  local ready_timeout="${READY_TIMEOUT_SECONDS:-600}"

  ci_group "build the CLI from this checkout"
  pnpm --filter @heygaia/cli run build
  ci_endgroup

  pnpm exec e2e-web install chromium &
  local browser_install=$!

  local args=(up --yes --code-sandbox)
  if [[ -n "${IMAGE_TAG:-}" ]]; then
    # The shell environment outranks the compose env file in compose interpolation.
    export GAIA_VERSION="$IMAGE_TAG"
    echo "Pulling gaia + gaia-web at :$IMAGE_TAG"
  else
    # Join background prebuild (started before pnpm/uv/CLI build) so compose sees warm
    # local layers instead of racing a duplicate build for CPU and memory.
    local prebuild_pid_file="$GAIA_CONFIG_DIR/logs/prebuild.pid"
    if [[ -f "$prebuild_pid_file" ]]; then
      local prebuild_pid prebuild_deadline=$((SECONDS + ready_timeout))
      prebuild_pid="$(cat "$prebuild_pid_file")"
      if [[ "$prebuild_pid" =~ ^[0-9]+$ ]] \
        && ps -p "$prebuild_pid" -o args= 2>/dev/null | grep -q "buildx bake"; then
        echo "Waiting for background image prebuild (pid $prebuild_pid)..."
        while ((SECONDS < prebuild_deadline)) \
          && ps -p "$prebuild_pid" -o args= 2>/dev/null | grep -q "buildx bake"; do
          sleep 2
        done
      fi
      rm -f "$prebuild_pid_file"
    fi
    args+=(--build)
    echo "Building gaia + gaia-web from this checkout"
  fi

  ci_group "gaia ${args[*]}"
  node "$REPO_ROOT/packages/cli/dist/index.js" "${args[@]}"
  ci_endgroup

  # `gaia up` exits 0 on a readiness timeout; the lane needs a ready stack.
  local deadline=$((SECONDS + ready_timeout)) code
  while :; do
    code=$(curl -s -o /dev/null -w '%{http_code}' "$web_url/health/ready" || true)
    [[ "$code" == "200" ]] && break
    ((SECONDS < deadline)) || ci_die "$web_url/health/ready answered $code for ${ready_timeout}s"
    sleep 1
  done
  wait "$browser_install" || ci_die "selfhost up: the e2e browser did not install"
  ci_ok "selfhost up: $web_url ready"
}

cmd_journey() {

  : "${LLM_STUB_BASE_URL:?LLM_STUB_BASE_URL is required: the base_url stub printed}"
  GAIA_REPO_ROOT="$REPO_ROOT" SELFHOST_URL="${SELFHOST_URL:-http://localhost:3000}" \
    pnpm exec e2e run --config e2e.selfhost.config.ts
}

# Prints the self-host project's containers and volumes on this machine; nothing when it has none.
_project_leftovers() {
  local filter="label=com.docker.compose.project=$COMPOSE_PROJECT" containers volumes
  containers=$(docker ps -a --filter "$filter" --format '{{.Names}}') \
    || ci_die "selfhost: docker could not list containers, so an existing install cannot be ruled out"
  volumes=$(docker volume ls --filter "$filter" --format '{{.Name}}') \
    || ci_die "selfhost: docker could not list volumes, so an existing install cannot be ruled out"
  [[ -n "$containers$volumes" ]] || return 0
  containers="${containers//$'\n'/, }"
  volumes="${volumes//$'\n'/, }"
  echo "containers: ${containers:-none}; volumes: ${volumes:-none}"
}

# The lane shares its compose project with a real `gaia up`: on a machine that has one it
# would run this checkout's migrations on that data, and e2e would delete it. A checkout's
# own settings files would be rewritten for self-host the same way.
_refuse_an_existing_install() {
  local found file
  for file in "${SETTINGS_FILES[@]}"; do
    [[ ! -e "$REPO_ROOT/$file" && ! -L "$REPO_ROOT/$file" ]] \
      || ci_die "selfhost: this checkout already has $file, which the lane would overwrite with self-host settings. Run the lane from a checkout without one."
  done
  found=$(_project_leftovers) || exit 1
  [[ -z "$found" ]] \
    || ci_die "selfhost: this machine already has a self-host install, which the lane would migrate and e2e would delete ($found). Run the lane on a machine without one."
}

# Deletes the settings files and the project's volumes: only for a run that
# _refuse_an_existing_install let start, so every one of them is that run's own.
_teardown() {
  (cd "$REPO_ROOT" && rm -f "${SETTINGS_FILES[@]}")
  # The API starts each code sandbox itself, outside the compose project, on the workspace
  # volume; compose skips those containers and then leaves the volume they hold.
  local on_workspace left
  on_workspace=$(docker ps -aq --filter "volume=${COMPOSE_PROJECT}_workspace")
  # shellcheck disable=SC2086 # one argument per container id
  [[ -z "$on_workspace" ]] || docker rm -f $on_workspace > /dev/null
  docker compose -p "$COMPOSE_PROJECT" down --volumes --remove-orphans
  if [[ -n "${OUT_DIR:-}" && -f "$OUT_DIR/llm-stub.pid" ]]; then
    # uv runs the stub as its child: stop the tree it heads.
    pkill -TERM -P "$(cat "$OUT_DIR/llm-stub.pid")" 2> /dev/null || true
    kill -TERM "$(cat "$OUT_DIR/llm-stub.pid")" 2> /dev/null || true
    rm -f "$OUT_DIR/llm-stub.pid"
  fi
  # `compose down` exits 0 with a volume still in use.
  left=$(_project_leftovers) || exit 1
  [[ -z "$left" ]] || ci_die "selfhost teardown: left behind $left"
  ci_ok "selfhost teardown: $COMPOSE_PROJECT removed"
}

cmd_e2e() {

  _refuse_an_existing_install
  export OUT_DIR="${OUT_DIR:-$REPO_ROOT/.selfhost-e2e/out}"
  mkdir -p "$OUT_DIR"
  export GITHUB_OUTPUT="$OUT_DIR/steps.out"
  : > "$GITHUB_OUTPUT"
  # Whatever fails, keep the logs and leave nothing running.
  trap 'OUT_DIR="$OUT_DIR/logs" cmd_logs || true; _teardown' EXIT
  cmd_prepare
  cmd_stub
  cmd_up
  LLM_STUB_BASE_URL="$(sed -n 's/^base_url=//p' "$GITHUB_OUTPUT")" cmd_journey
}

cmd_postgres() {

  local action="${1:-}"
  case "$action" in
    pause | unpause) docker "$action" "$(_service_container postgres)" > /dev/null ;;
    *) ci_die "selfhost.sh postgres: expected pause|unpause, got '$action'" ;;
  esac
  ci_ok "postgres: $action"
}

cmd_logs() {

  : "${OUT_DIR:?OUT_DIR is required}"
  mkdir -p "$OUT_DIR"
  # A failed `gaia up` prints only "Full log: <config dir>/logs/…"; the compile error is in there.
  # Copied before the Docker calls: they abort under set -e when the daemon is down.
  if [[ -d "$GAIA_CONFIG_DIR/logs" ]]; then
    cp -R "$GAIA_CONFIG_DIR/logs" "$OUT_DIR/gaia-cli"
  fi
  docker ps -a --filter "label=com.docker.compose.project=$COMPOSE_PROJECT" > "$OUT_DIR/containers.txt"
  local id service
  for id in $(docker ps -aq --filter "label=com.docker.compose.project=$COMPOSE_PROJECT"); do
    service=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$id")
    docker logs "$id" > "$OUT_DIR/$service.log" 2>&1
  done
  ci_ok "selfhost logs: written to $OUT_DIR"
}

usage() {
  sed -n '2,44p' "$0" >&2
}

main() {
  local sub="${1:-}"
  shift || true
  case "$sub" in
    prepare) cmd_prepare "$@" ;;
    prebuild) cmd_prebuild "$@" ;;
    stub)    cmd_stub "$@" ;;
    up)      cmd_up "$@" ;;
    postgres) cmd_postgres "$@" ;;
    journey) cmd_journey "$@" ;;
    logs)    cmd_logs "$@" ;;
    e2e)     cmd_e2e "$@" ;;
    *)
      echo "selfhost.sh: unknown subcommand '${sub}'" >&2
      usage
      exit 2
      ;;
  esac
}

main "$@"
