#!/usr/bin/env bash
#
# test-services.sh — the PostgreSQL/Redis/MongoDB/ChromaDB/RabbitMQ topology the
# API pytest suite runs against, on whichever runner it lands on.
#
# Subcommands:
#   up            make the services exist and be ready (idempotent)
#   prepare [r]   claim lane r's namespace, clean it, write/export its env
#                 contract. Defaults to $RUNNER_INDEX.
#   reset [r]     release lane r's namespace. Never fails a green lane.
#   down          what a lane's `if: always()` teardown calls: reset on the box,
#                 remove this job's containers on a GitHub-hosted runner.
#   janitor       reset every lane whose env file is older than STALE_HOURS
#                 (the box only; any other runner is thrown away).
#   exec -- cmd   up + prepare, then run cmd with this lane's endpoints and
#                 USE_REAL_SERVICES=1 exported over whatever the caller had.
#                 Wrap the real binary, never `mise …`: mise re-applies a
#                 worktree's .env.worktree over the caller's env.
#   ports         print every host port any lane can bind, one per line, in
#                 either topology. wt_env.py reserves them so a worktree's dev
#                 ports never land on a test lane's.
#
# The script decides for itself which topology it is on — callers never choose:
#
#   the home box (ci_on_the_box)  ONE persistent set of containers per box,
#                                 namespaced per lane by $RUNNER_INDEX.
#   any other runner              five containers for this job alone, host
#   (GitHub-hosted, Blacksmith)   ports offset by $RUNNER_INDEX * 100.
#
# Why the shared set on the box: five containers per job × six concurrent jobs
# is 30 containers — a measured 20-45s of boot paid by every job and ~15-22 GB
# of RAM. The same five kept warm cost ~0.6 GB and zero boot time; only the
# NAMESPACE each lane writes into has to differ:
#
#   Postgres  a database per lane        gaia_test_r<r>       (CREATE DATABASE)
#   Redis     a 32-DB stripe per lane    GAIA_REDIS_DB_BASE=8+r*32
#   MongoDB   a db-name prefix per lane  gaia_test_r<r> (the app) + _gw<n>
#   ChromaDB  a collection suffix        _r<r>   (Chroma has no namespaces)
#   RabbitMQ  a vhost per lane           /r<r>, and /r<r>_gw<n> per xdist worker
#
# Plain `docker run`, never GitHub `services:`, because Redis needs a command
# override (--databases, for pytest-xdist worker isolation) that service
# containers cannot express.
#
# Env contract:
#   RUNNER_NAME             a box runner name (gaia-home-<n>, lib/runner-host.sh)
#                           selects the shared topology.
#   RUNNER_INDEX            lane number / port offset (default 0 on a GitHub
#                           runner, LOCAL_LANE on a developer machine).
#   GAIA_CI_RUNDIR,
#   RUNNER_LOCAL_CACHE      where the per-lane env file and the lock live.
#   GAIA_TEST_SERVICES_ENV  override the env file path (per-job mode).
#   GAIA_SHARED_*_PORT      shared-set host ports.
#   GAIA_SHARED_PG_MAX_CONNECTIONS, GAIA_SHARED_PG_SHARED_BUFFERS
#   GAIA_SHARED_STALE_HOURS janitor threshold (default 3).
#   GAIA_TEST_SERVICES_READY_TIMEOUT_SECS  how long a service gets to answer (90).
#   GAIA_TEST_SERVICES_PROBE_TIMEOUT_SECS  how long one probe attempt may take (10).
#   GAIA_RABBITMQ_CALL_TIMEOUT_SECS  rabbitmqctl's own --timeout on a vhost call (60).
#   GAIA_RABBITMQ_EXEC_BOUND_SECS    how long one vhost call into the broker may take (90).
#   GITHUB_ENV              when set, `prepare` publishes the endpoints to it.
set -euo pipefail

# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"
# shellcheck source=scripts/ci/lib/runner-host.sh
source "$(dirname "$0")/lib/runner-host.sh"
# shellcheck source=scripts/ci/lib/service-images.sh
source "$(dirname "$0")/lib/service-images.sh"

# GAIA's Postgres (postgres:18-alpine + pgvector) is built here, not pulled: the
# published image does not exist for a PR that changes its Dockerfile.
POSTGRES_IMAGE="gaia-postgres:ci"
POSTGRES_BUILD_DIR="$(dirname "$0")/../../infra/docker/postgres"

READY_TIMEOUT_SECS="${GAIA_TEST_SERVICES_READY_TIMEOUT_SECS:-90}"
# One probe attempt that never returns (a wedged `docker exec`) once held a lane for 20 minutes.
PROBE_TIMEOUT_SECS="${GAIA_TEST_SERVICES_PROBE_TIMEOUT_SECS:-10}"
# rabbitmqctl's own --timeout, and the bound on one vhost call into the broker: under
# load an unbounded vhost call hung a lane for 10-20 minutes.
RABBITMQ_CALL_TIMEOUT_SECS="${GAIA_RABBITMQ_CALL_TIMEOUT_SECS:-60}"
RABBITMQ_EXEC_BOUND_SECS="${GAIA_RABBITMQ_EXEC_BOUND_SECS:-90}"
# Exit status of a command that `bounded` killed with SIGTERM (128 + 15).
BOUND_KILLED_STATUS=143
PULL_ATTEMPTS=5
PULL_BACKOFF_SECS=5

# Lanes are numbered 0..MAX_LANE; the Redis stripe arithmetic below assumes the
# server has (MAX_LANE+1)*32 + 32 databases (448 covers twelve lanes with room).
MAX_LANE=12  # lanes 0-12: Redis --databases 448 holds 13 stripes of 32 above DB 8; RUNNER_INDEX 1-12 map directly
REDIS_DATABASES=448
REDIS_STRIPE=32
REDIS_BLOCK_START=8

# One RabbitMQ vhost per pytest-xdist worker of a lane, <base>_gw0 .. <base>_gw15
# (tests/helpers.py:worker_rabbitmq_url): a browser stack's bot is the one consumer
# of its outbound queue, as in production, so two stacks on one vhost took each
# other's deliveries. 16 covers `-n auto` on the box's 16 threads.
RABBITMQ_WORKER_VHOSTS=16
# Each rabbitmqctl call boots an Erlang VM (~1 s): vhosts are deleted this many at once.
RABBITMQ_DELETE_PARALLEL=4

# A lane whose env file has not been touched in this long is assumed dead (the
# job was cancelled, the runner rebooted) and is collected by `janitor`.
STALE_HOURS="${GAIA_SHARED_STALE_HOURS:-3}"

# One Postgres serves every lane. Per-job containers run with
# max_connections=300; here (MAX_LANE+1) lanes each hold up to ~24 xdist workers
# × a few pooled connections at once, so the per-lane figure scaled by lane
# count is the floor. 1200 is that with headroom; the default 100 was the first
# thing to go under two lanes. shared_buffers is raised to match (the default
# 128MB is a single-database figure); the datadir is tmpfs so there is no I/O to
# hide behind anyway.
PG_MAX_CONNECTIONS="${GAIA_SHARED_PG_MAX_CONNECTIONS:-1200}"
PG_SHARED_BUFFERS="${GAIA_SHARED_PG_SHARED_BUFFERS:-512MB}"

# max_connections for a per-job Postgres: the default 100 is a single-client
# default, and this suite is not one client. `pytest -n auto` gives a worker per
# core, and each worker can hold the app engine (pool_size=5 + max_overflow=10)
# AND the checkpointer pool (max_size=20) at once — 35 apiece before the
# per-test NullPool engines the real-services memory tests open. Four workers
# already exceed 100, which is why the suite met "sorry, too many clients
# already" as it grew rather than on any one change. Slots are a few KB each.
PERJOB_PG_MAX_CONNECTIONS=300
# 32 logical databases so each pytest-xdist worker gets an isolated Redis DB.
PERJOB_REDIS_DATABASES=32
# The per-job containers' worker vhosts are gaia_test_gw<n>, beside the default vhost the lane uses.
PERJOB_RABBITMQ_VHOST_BASE=gaia_test

# Per-user run dir for the per-lane env files (same rule in
# the runner hooks and setup-python-test-env):
# GitHub-hosted has no RUNNER_LOCAL_CACHE and keeps /tmp; on the box each runner
# user gets its own.
RUNDIR="${GAIA_CI_RUNDIR:-${RUNNER_LOCAL_CACHE:-/tmp}}"
[ -d "$RUNDIR" ] || RUNDIR=/tmp

# `up` runs under a lock. Every lane calls it at job start, so on a cold box
# several arrive together, all see "unhealthy", and all try to `docker rm -f`
# + `docker run` the same container name — every loser fails its job on a
# name conflict. flock makes the first one do the work and the rest find it
# healthy. The lock file sits in the runner-local cache when there is one
# (per box, persistent), else /tmp.
LOCK_FILE="${RUNDIR}/gaia-shared-test-services.lock"
LOCK_WAIT_SECS=600

env_file_for() { echo "${RUNDIR}/gaia-test-services-$1.env"; }

# A developer machine runs the dev stack's own services on the canonical ports
# lane 0 would bind, so off CI the default lane is the last one.
LOCAL_LANE=12
if [ -z "${RUNNER_INDEX:-}" ]; then
  if [ "${GITHUB_ACTIONS:-}" = "true" ]; then RUNNER_INDEX=0; else RUNNER_INDEX=$LOCAL_LANE; fi
fi

# ── which topology are we on? ─────────────────────────────────────────────
# ci_on_the_box (lib/runner-host.sh) reads the runner name; RUNNER_INDEX comes
# from each instance's .env (gaia-infra:self-hosted-runner/setup.sh).

is_lane() { [[ "$1" =~ ^[0-9]+$ ]] && (($1 <= MAX_LANE)); }

lane_of() {
  local lane="${1:-${RUNNER_INDEX:-0}}"
  is_lane "$lane" || ci_die "lane must be one from 0 to ${MAX_LANE}, got '${lane}'"
  echo "$lane"
}

# Checked before any subcommand runs: a per-job `up` names its containers and
# ports after RUNNER_INDEX, so an index past the last lane started five
# containers that every later subcommand then refused.
is_lane "$RUNNER_INDEX" ||
  ci_die "RUNNER_INDEX must be a lane from 0 to ${MAX_LANE}, got '${RUNNER_INDEX}'"

# The host ports, in Postgres Redis Mongo Chroma RabbitMQ order, of the box's
# shared set. Fixed: there is exactly one shared set, so the per-runner port
# arithmetic has nothing to disambiguate here. High, non-standard host ports:
# the home box runs its own Postgres/Redis/Mongo/RabbitMQ/Chroma alongside CI
# (5432/6379/27017/5672/8000 are taken, and so are 15432/15673), and the
# per-job CI containers use <base>+index*100 below 10000. Surveyed free on
# 2026-08-28: 25432 16379 37017 18000 25673.
shared_ports() {
  echo "${GAIA_SHARED_POSTGRES_PORT:-25432}" "${GAIA_SHARED_REDIS_PORT:-16379}" \
    "${GAIA_SHARED_MONGO_PORT:-37017}" "${GAIA_SHARED_CHROMA_PORT:-18000}" \
    "${GAIA_SHARED_RABBITMQ_PORT:-25673}"
}

# The host ports, in the same order, of per-job lane $1: each canonical port
# offset by lane*100, so concurrent lanes on one runner never collide.
perjob_ports() {
  local offset=$(($1 * 100))
  echo $((5432 + offset)) $((6379 + offset)) $((27017 + offset)) $((8000 + offset)) $((5672 + offset))
}

# Names and host ports differ per topology; everything below reads these.
set_topology() {
  if ci_on_the_box; then
    read -r POSTGRES_PORT REDIS_PORT MONGO_PORT CHROMA_PORT RABBITMQ_PORT <<<"$(shared_ports)"
    PG_NAME="gaia-shared-postgres"
    REDIS_NAME="gaia-shared-redis"
    MONGO_NAME="gaia-shared-mongo"
    CHROMA_NAME="gaia-shared-chroma"
    RABBITMQ_NAME="gaia-shared-rabbitmq"
  else
    # Per-runner isolation: fixed host ports would make a second concurrent
    # lane fail on "port is already allocated". RUNNER_INDEX offsets every
    # host port by index*100 and suffixes every container name; GitHub-hosted
    # runners have no RUNNER_INDEX, so they default to 0 and keep the
    # canonical ports.
    local idx
    idx="${RUNNER_INDEX:-0}"
    read -r POSTGRES_PORT REDIS_PORT MONGO_PORT CHROMA_PORT RABBITMQ_PORT <<<"$(perjob_ports "$idx")"
    PG_NAME="gaia-test-postgres-${idx}"
    REDIS_NAME="gaia-test-redis-${idx}"
    MONGO_NAME="gaia-test-mongo-${idx}"
    CHROMA_NAME="gaia-test-chroma-${idx}"
    RABBITMQ_NAME="gaia-test-rabbitmq-${idx}"
  fi
}

# ── container lifecycle ───────────────────────────────────────────────────
# Data on tmpfs with fsync off: these datasets are thrown away, so durability
# buys nothing and fsync costs real time — Postgres in particular is
# commit-latency bound under a 16-way xdist run. The shared set is sized larger
# because one Postgres now holds every lane's database at the same time.
#
# CONFIG FINGERPRINT: every container is labelled with a hash of the exact image
# digest and flags it was started with. `up` recreates a running container whose
# label no longer matches, so bumping max_connections or --databases actually
# reconciles instead of silently keeping a container started under the old
# values (which is how a box could serve a suite that needed 1200 connections
# from a Postgres still running with 300).
CONFIG_LABEL="gaia.ci.config"

_fingerprint() { printf '%s' "$*" | sha256sum | cut -c1-16; }

_run_labelled() {
  # _run_labelled <name> <fingerprint-source> <docker run args...>
  # The box's shared set outlives any one job, so it restarts with the daemon.
  local name="$1" spec="$2"
  shift 2
  if ci_on_the_box; then
    set -- --restart unless-stopped "$@"
  fi
  docker run -d --name "$name" --label "${CONFIG_LABEL}=$(_fingerprint "$spec")" "$@"
}

# A rebuilt image keeps its tag, so the fingerprint carries the Dockerfile's hash.
_pg_image_spec() { echo "${POSTGRES_IMAGE}@$(sha256sum "${POSTGRES_BUILD_DIR}/Dockerfile" | cut -c1-16)"; }

_pg_spec() {
  if ci_on_the_box; then
    echo "$(_pg_image_spec)|shared|${POSTGRES_PORT}|max_connections=${PG_MAX_CONNECTIONS}|shared_buffers=${PG_SHARED_BUFFERS}|tmpfs=6g"
  else
    echo "$(_pg_image_spec)|perjob|${POSTGRES_PORT}|max_connections=${PERJOB_PG_MAX_CONNECTIONS}|tmpfs=2g"
  fi
}

start_postgres() {
  if ci_on_the_box; then
    _run_labelled "$PG_NAME" "$(_pg_spec)" \
      -e POSTGRES_USER=gaia -e POSTGRES_PASSWORD=gaia -e POSTGRES_DB=gaia_test \
      -e PGDATA=/var/lib/postgresql/data/pgdata \
      --tmpfs /var/lib/postgresql/data:rw,noexec,nosuid,size=6g \
      -p "127.0.0.1:${POSTGRES_PORT}:5432" "$POSTGRES_IMAGE" \
      -c fsync=off -c synchronous_commit=off -c full_page_writes=off \
      -c "max_connections=${PG_MAX_CONNECTIONS}" -c "shared_buffers=${PG_SHARED_BUFFERS}"
  else
    _run_labelled "$PG_NAME" "$(_pg_spec)" \
      -e POSTGRES_USER=gaia -e POSTGRES_PASSWORD=gaia -e POSTGRES_DB=gaia_test \
      -e PGDATA=/var/lib/postgresql/data/pgdata \
      --tmpfs /var/lib/postgresql/data:rw,noexec,nosuid,size=2g \
      -p "127.0.0.1:${POSTGRES_PORT}:5432" "$POSTGRES_IMAGE" \
      -c "max_connections=${PERJOB_PG_MAX_CONNECTIONS}" \
      -c fsync=off -c synchronous_commit=off -c full_page_writes=off
  fi
}

# Shared: 448 logical databases, 32 per lane, so lane r owns
# [8+r*32, 40+r*32) and tests/helpers.py:worker_redis_url can hand each xdist
# worker its own flushable DB inside that stripe without ever crossing into
# another lane. Per-job: 32, one per worker.
# --save "" disables RDB snapshotting: the dataset is discarded with the
# container, and the fork-to-disk pauses only add latency.
_redis_databases() { if ci_on_the_box; then echo "$REDIS_DATABASES"; else echo "$PERJOB_REDIS_DATABASES"; fi; }
_redis_spec() { echo "${REDIS_IMAGE}|${REDIS_PORT}|databases=$(_redis_databases)"; }

start_redis() {
  _run_labelled "$REDIS_NAME" "$(_redis_spec)" \
    -p "127.0.0.1:${REDIS_PORT}:6379" "$REDIS_IMAGE" \
    redis-server --databases "$(_redis_databases)" --save "" --appendonly no
}

_mongo_tmpfs() { if ci_on_the_box; then echo 6g; else echo 2g; fi; }
_mongo_spec() { echo "${MONGO_IMAGE}|${MONGO_PORT}|tmpfs=$(_mongo_tmpfs)"; }

start_mongo() {
  _run_labelled "$MONGO_NAME" "$(_mongo_spec)" \
    -e MONGO_INITDB_ROOT_USERNAME=gaia -e MONGO_INITDB_ROOT_PASSWORD=gaia \
    --tmpfs "/data/db:rw,noexec,nosuid,size=$(_mongo_tmpfs)" \
    -p "127.0.0.1:${MONGO_PORT}:27017" "$MONGO_IMAGE"
}

_chroma_spec() { echo "${CHROMA_IMAGE}|${CHROMA_PORT}"; }

start_chroma() {
  _run_labelled "$CHROMA_NAME" "$(_chroma_spec)" \
    -p "127.0.0.1:${CHROMA_PORT}:8000" "$CHROMA_IMAGE"
}

_rabbitmq_spec() { echo "${RABBITMQ_IMAGE}|${RABBITMQ_PORT}"; }

start_rabbitmq() {
  _run_labelled "$RABBITMQ_NAME" "$(_rabbitmq_spec)" \
    -p "127.0.0.1:${RABBITMQ_PORT}:5672" "$RABBITMQ_IMAGE"
}

# Docker Hub pulls flake — the registry times out or rate-limits transiently.
# One unlucky pull would otherwise surface much later as an opaque `docker run`
# exit 125, so retry each pull with backoff before giving up.
pull_with_retry() {
  local image="$1" attempt=1
  until docker pull --quiet "$image"; do
    if ((attempt >= PULL_ATTEMPTS)); then
      echo "::error::Failed to pull ${image} after ${PULL_ATTEMPTS} attempts"
      return 1
    fi
    ci_warn "Pull of ${image} failed (attempt ${attempt}/${PULL_ATTEMPTS}) — retrying in ${PULL_BACKOFF_SECS}s"
    sleep "$PULL_BACKOFF_SECS"
    attempt=$((attempt + 1))
  done
}

# The base image's pull inside the build flakes like any other, so it retries too.
build_postgres_image() {
  local attempt=1
  until docker build --quiet -t "$POSTGRES_IMAGE" "$POSTGRES_BUILD_DIR" >/dev/null; do
    if ((attempt >= PULL_ATTEMPTS)); then
      echo "::error::Failed to build ${POSTGRES_IMAGE} after ${PULL_ATTEMPTS} attempts"
      return 1
    fi
    ci_warn "Build of ${POSTGRES_IMAGE} failed (attempt ${attempt}/${PULL_ATTEMPTS}) - retrying in ${PULL_BACKOFF_SECS}s"
    sleep "$PULL_BACKOFF_SECS"
    attempt=$((attempt + 1))
  done
}

# ── readiness probes ──────────────────────────────────────────────────────

pg_probe() { docker exec "$PG_NAME" pg_isready -U gaia -d gaia_test; }
redis_probe() { docker exec "$REDIS_NAME" redis-cli ping; }
# The image's entrypoint first runs a temporary mongod bound to loopback only,
# then stops it and starts the real one on every interface. A ping to localhost
# is answered by the temporary one, so "ready" lasted until it was torn down
# (ECONNREFUSED in the clean right after). The container's own hostname resolves
# to its eth0 address, which only the real server listens on, and the probe and
# the clean authenticate the same way so a pass means the clean's connection works.
mongosh_eval() {
  docker exec "$MONGO_NAME" sh -c \
    'exec mongosh --quiet --host "$(hostname)" -u gaia -p gaia --authenticationDatabase admin --eval "$1"' \
    sh "$1"
}
mongo_probe() { mongosh_eval "db.runCommand({ping:1}).ok"; }

# -u rabbitmq is load-bearing: the image has no USER directive, so a plain exec
# runs as root with HOME=/var/lib/rabbitmq — during boot, a root
# `rabbitmq-diagnostics` creates .erlang.cookie owned by root and the server
# (running as rabbitmq) then crashes with eacces
# (docker-library/rabbitmq#318, rabbitmq-server discussion #11856).
rabbitmq_probe() { docker exec -u rabbitmq "$RABBITMQ_NAME" rabbitmq-diagnostics -q ping; }

# rabbit_exec <step> <command...>: run command in the broker as rabbitmq, bounded by
# RABBITMQ_EXEC_BOUND_SECS, its own output dropped (callers say what happened); every
# rabbitmqctl in it carries RABBITMQ_CALL_TIMEOUT_SECS. A step that hangs is retried
# once; a second hang names the step and the lane and returns BOUND_KILLED_STATUS, so `prepare`
# fails on it and teardown only warns.
rabbit_exec() {
  local step="$1" attempt status
  local PROBE_TIMEOUT_SECS="$RABBITMQ_EXEC_BOUND_SECS"
  shift
  for attempt in 1 2; do
    status=0
    bounded docker exec -u rabbitmq "$RABBITMQ_NAME" "$@" >/dev/null 2>&1 || status=$?
    ((status == BOUND_KILLED_STATUS)) || return "$status"
    ci_warn "RabbitMQ: ${step} on lane ${RUNNER_INDEX} gave no answer in ${RABBITMQ_EXEC_BOUND_SECS}s (attempt ${attempt}/2)"
  done
  ci_warn "RabbitMQ: ${step} on lane ${RUNNER_INDEX} hung twice"
  return "$BOUND_KILLED_STATUS"
}

# Chroma's heartbeat path moved between API v1 and v2; probe both so an image
# bump across that boundary can't silently break readiness.
chroma_probe() {
  curl -sf "http://localhost:${CHROMA_PORT}/api/v2/heartbeat" \
    || curl -sf "http://localhost:${CHROMA_PORT}/api/v1/heartbeat"
}

# bounded <cmd...> — run cmd, killing it and its children after PROBE_TIMEOUT_SECS.
bounded() {
  "$@" &
  local pid=$!
  (
    sleep "$PROBE_TIMEOUT_SECS"
    pkill -TERM -P "$pid" 2>/dev/null
    kill -TERM "$pid" 2>/dev/null
  ) >/dev/null 2>&1 &
  local watchdog=$! status=0
  wait "$pid" || status=$?
  pkill -TERM -P "$watchdog" 2>/dev/null || true
  kill -TERM "$watchdog" 2>/dev/null || true
  return "$status"
}

probe_until_deadline() {
  local deadline=$((SECONDS + READY_TIMEOUT_SECS))
  until bounded "$@" >/dev/null 2>&1; do
    if ((SECONDS >= deadline)); then
      return 1
    fi
    sleep 1
  done
}

container_running() {
  [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = "true" ]
}

container_config() {
  docker inspect -f "{{index .Config.Labels \"${CONFIG_LABEL}\"}}" "$1" 2>/dev/null || true
}

all_running() {
  local name
  for name in "$PG_NAME" "$REDIS_NAME" "$MONGO_NAME" "$CHROMA_NAME" "$RABBITMQ_NAME"; do
    container_running "$name" || return 1
  done
}

all_healthy() {
  all_running || return 1
  config_current || return 1
  local probe
  for probe in pg_probe redis_probe mongo_probe rabbitmq_probe chroma_probe; do
    bounded "$probe" >/dev/null 2>&1 || return 1
  done
}

# Every running container was started with the flags this script would use now.
config_current() {
  local i
  local names=("$PG_NAME" "$REDIS_NAME" "$MONGO_NAME" "$CHROMA_NAME" "$RABBITMQ_NAME")
  local specs=("$(_pg_spec)" "$(_redis_spec)" "$(_mongo_spec)" "$(_chroma_spec)" "$(_rabbitmq_spec)")
  for i in "${!names[@]}"; do
    [ "$(container_config "${names[$i]}")" = "$(_fingerprint "${specs[$i]}")" ] || return 1
  done
}

# wait_ready <label> <container> <start_fn> <probe...> — one timeout on a
# container that DIED recreates it and re-waits, so a boot flake costs ~90s
# instead of a red build; a second fails loud with the container's logs.
#
# On the box a container that is still RUNNING is never recreated: these
# containers are shared, a probe that times out under load (a dozen lanes
# hammering Postgres) is not a boot flake, and `docker rm -f` on it would take
# every other lane's database down mid-test. It gets one more probe window and
# then a clear failure for a human. Per-job containers belong to this job alone,
# so the original recreate-once behaviour stands.
wait_ready() {
  local label="$1" container="$2" start_fn="$3"
  shift 3
  if probe_until_deadline "$@"; then
    echo "${label}: ready"
    return 0
  fi
  docker logs "$container" 2>&1 | tail -50
  if ci_on_the_box && container_running "$container"; then
    ci_warn "${label} is running but failed its probe for ${READY_TIMEOUT_SECS}s — NOT recreating a live shared container (other lanes may be using it); waiting once more"
    if probe_until_deadline "$@"; then
      echo "${label}: ready (slow probe, container kept)"
      return 0
    fi
    ci_die "${label} (${container}) is running but unresponsive after $((READY_TIMEOUT_SECS * 2))s. Refusing to recreate a live shared container; inspect it (docker logs ${container}) and, if it is wedged, run: docker restart ${container}"
  fi
  ci_warn "${label} not ready after ${READY_TIMEOUT_SECS}s — recreating container once (boot flake)"
  docker rm -f "$container" >/dev/null 2>&1 || true
  "$start_fn"
  if probe_until_deadline "$@"; then
    echo "${label}: ready (after one restart)"
    return 0
  fi
  docker logs "$container" 2>&1 | tail -50
  ci_die "${label} (${container}) not ready after ${READY_TIMEOUT_SECS}s and one recreate. Inspect it (docker logs ${container}), then run: docker restart ${container}"
}

# ── up ────────────────────────────────────────────────────────────────────

cmd_up() {
  set_topology
  echo "test services: $(ci_on_the_box && echo 'shared set (the box)' || echo "per-job containers (runner index ${RUNNER_INDEX:-0})") — pg=${POSTGRES_PORT} redis=${REDIS_PORT} mongo=${MONGO_PORT} chroma=${CHROMA_PORT} rabbit=${RABBITMQ_PORT}"

  # The whole point is to pay nothing on the common path: every lane calls `up`
  # and only the first one on a cold box does any work. The pre-lock check keeps
  # the warm path lock-free; the post-lock check is what makes the cold-start
  # race safe (see LOCK_FILE above).
  if all_healthy; then
    ci_ok "test services: already healthy — nothing to do"
    return 0
  fi
  if command -v flock >/dev/null 2>&1; then
    exec 9>"$LOCK_FILE"
    flock -w "$LOCK_WAIT_SECS" 9 || ci_die "could not take ${LOCK_FILE} within ${LOCK_WAIT_SECS}s — another 'up' is stuck?"
    if all_healthy; then
      ci_ok "test services: already healthy (brought up by another lane while we waited)"
      return 0
    fi
  else
    ci_warn "flock not available — concurrent 'up' calls on a cold box may race"
  fi

  ci_group "Pull and build service images (parallel)"
  local pull_pids=() pull_failed=0 image pid
  build_postgres_image &
  pull_pids+=("$!")
  for image in "$REDIS_IMAGE" "$MONGO_IMAGE" "$CHROMA_IMAGE" "$RABBITMQ_IMAGE"; do
    pull_with_retry "$image" &
    pull_pids+=("$!")
  done
  # A bare `wait` swallows background exit codes; wait on each PID so a pull
  # that exhausted its retries fails here instead of inside `docker run`.
  for pid in "${pull_pids[@]}"; do
    wait "$pid" || pull_failed=1
  done
  ((pull_failed == 0)) || ci_die "One or more service images could not be pulled or built"
  ci_endgroup

  # Start what is missing, and RECONCILE what no longer matches. A container
  # that exists but is stopped (box rebooted mid-pull, someone ran `docker
  # stop`) is removed and recreated rather than started; a running container
  # whose config fingerprint differs from what this script would start now is
  # also recreated, under the lock, so a flag bump takes effect.
  ci_group "Start missing or stale containers"
  local i name spec start_fn
  local names=("$PG_NAME" "$REDIS_NAME" "$MONGO_NAME" "$CHROMA_NAME" "$RABBITMQ_NAME")
  local specs=("$(_pg_spec)" "$(_redis_spec)" "$(_mongo_spec)" "$(_chroma_spec)" "$(_rabbitmq_spec)")
  local starts=(start_postgres start_redis start_mongo start_chroma start_rabbitmq)
  for i in "${!names[@]}"; do
    name="${names[$i]}"; spec="${specs[$i]}"; start_fn="${starts[$i]}"
    if container_running "$name"; then
      if [ "$(container_config "$name")" = "$(_fingerprint "$spec")" ]; then
        echo "${name}: already running"
        continue
      fi
      ci_warn "${name}: running with stale configuration — recreating so the current flags apply"
    fi
    docker rm -f "$name" >/dev/null 2>&1 || true
    "$start_fn"
  done
  ci_endgroup

  ci_group "Wait for readiness"
  wait_ready "PostgreSQL" "$PG_NAME" start_postgres pg_probe
  wait_ready "Redis" "$REDIS_NAME" start_redis redis_probe
  wait_ready "MongoDB" "$MONGO_NAME" start_mongo mongo_probe
  wait_ready "RabbitMQ" "$RABBITMQ_NAME" start_rabbitmq rabbitmq_probe
  wait_ready "ChromaDB" "$CHROMA_NAME" start_chroma chroma_probe
  ci_endgroup
  ci_ok "test services: up (pg=${POSTGRES_PORT} redis=${REDIS_PORT} mongo=${MONGO_PORT} chroma=${CHROMA_PORT} rabbit=${RABBITMQ_PORT})"
}

# ── prepare ───────────────────────────────────────────────────────────────

psql_exec() {
  docker exec "$PG_NAME" psql -U gaia -d postgres -tAc "$1"
}

cmd_prepare() {
  set_topology
  local lane
  lane="$(lane_of "${1:-}")"
  all_running || ci_die "test services are not running — run '$0 up' first"

  if ci_on_the_box; then
    _prepare_shared "$lane"
  else
    _prepare_perjob
  fi
}

# A namespace is made CLEAN here rather than trusted to have been left clean. A
# reset is best-effort by design (see cmd_reset) and a job that was cancelled
# never ran one at all; a developer machine's `up` reuses the per-job containers
# a previous run left. Either way the next suite would start against a
# half-populated store and fail in ways that look like test pollution.
# Args: postgres db, first redis DB of a REDIS_STRIPE block, mongo db prefix,
# chroma collection suffix ("" clears every collection), rabbitmq vhost, and the
# base its xdist workers' vhosts are named from.
clean_namespace() {
  local pg_db="$1" redis_base="$2" mongo_prefix="$3" chroma_suffix="$4" vhost="$5" worker_base="$6"

  # Drop and recreate rather than CREATE-IF-ABSENT: WITH (FORCE) also
  # terminates backends a cancelled job left connected, which would otherwise
  # make the drop hang until the next janitor pass.
  psql_exec "DROP DATABASE IF EXISTS ${pg_db} WITH (FORCE)" >/dev/null \
    || ci_warn "Postgres: dropping a stale ${pg_db} failed — continuing"
  psql_exec "CREATE DATABASE ${pg_db} OWNER gaia" >/dev/null \
    || ci_die "Postgres: could not create ${pg_db}"
  echo "Postgres: ${pg_db} created empty"

  # Fatal like the Chroma listing below: a store that was not cleared would start
  # the suite on the last run's leftovers, which fails as apparent test pollution.
  flush_redis_stripe "$redis_base" \
    || ci_die "Redis: could not flush DBs from ${redis_base} in ${REDIS_NAME} — restart it with 'docker restart ${REDIS_NAME}' and re-run"
  drop_mongo_databases "$mongo_prefix" \
    || ci_die "MongoDB: could not list or drop stale ${mongo_prefix}[_*] databases in ${MONGO_NAME} — restart it with 'docker restart ${MONGO_NAME}' and re-run"
  reset_chroma "$chroma_suffix" || ci_die "ChromaDB: could not list collections to clear those ending in '${chroma_suffix}'"

  provision_rabbitmq_vhosts "$vhost" "$worker_base"
}

_prepare_shared() {
  local lane="$1"
  local pg_db="gaia_test_r${lane}"
  local vhost="r${lane}"
  local redis_base=$((REDIS_BLOCK_START + lane * REDIS_STRIPE))
  local mongo_base="gaia_test_r${lane}"
  local chroma_suffix="_r${lane}"

  clean_namespace "$pg_db" "$redis_base" "$mongo_base" "$chroma_suffix" "$vhost" "$vhost"

  # Mongo and Chroma need no provisioning: a Mongo database and a Chroma
  # collection both spring into existence on first write. Only their names have
  # to be agreed, which is what this env file does.
  local env_file
  env_file="$(env_file_for "$lane")"
  cat > "$env_file" <<ENVEOF
DATABASE_URL=postgresql://gaia:gaia@localhost:${POSTGRES_PORT}/${pg_db}
POSTGRES_URL=postgresql://gaia:gaia@localhost:${POSTGRES_PORT}/${pg_db}
REDIS_URL=redis://localhost:${REDIS_PORT}/0
GAIA_REDIS_DB_BASE=${redis_base}
MONGODB_URL=mongodb://gaia:gaia@localhost:${MONGO_PORT}/${mongo_base}?authSource=admin
MONGO_DB=mongodb://gaia:gaia@localhost:${MONGO_PORT}/${mongo_base}?authSource=admin
MONGO_DB_NAME=${mongo_base}
GAIA_MONGO_DB_BASE=${mongo_base}
CHROMADB_HOST=localhost
CHROMADB_PORT=${CHROMA_PORT}
GAIA_CHROMA_COLLECTION_SUFFIX=${chroma_suffix}
RABBITMQ_URL=amqp://guest:guest@localhost:${RABBITMQ_PORT}/${vhost}
GAIA_RABBITMQ_VHOST_BASE=${vhost}
GAIA_RABBITMQ_WORKER_VHOSTS=${RABBITMQ_WORKER_VHOSTS}
ENVEOF
  echo "Lane ${lane} env contract written to ${env_file}"

  if [ -n "${GITHUB_ENV:-}" ]; then
    cat "$env_file" >> "$GITHUB_ENV"
    echo "Published lane ${lane} service URLs to GITHUB_ENV"
  fi
  ci_ok "test services: lane ${lane} prepared (${pg_db}, redis ${redis_base}-$((redis_base + REDIS_STRIPE - 1)), vhost ${vhost})"
}

# The per-job containers belong to this runner index alone, but on a developer
# machine `up` reuses the ones a previous run left, so their whole contents are
# cleaned like a lane's. The env file below is the single source of truth for
# the suite's service URLs: consumers never recompute the port arithmetic.
_prepare_perjob() {
  # Redis DBs 0..PERJOB_REDIS_DATABASES-1 (one stripe), every gaia_test* Mongo
  # database, every Chroma collection, and the default vhost the URL below names.
  clean_namespace gaia_test 0 gaia_test "" / "$PERJOB_RABBITMQ_VHOST_BASE"

  local env_file
  env_file="${GAIA_TEST_SERVICES_ENV:-$(env_file_for "${RUNNER_INDEX:-0}")}"
  cat > "$env_file" <<ENVEOF
DATABASE_URL=postgresql://gaia:gaia@localhost:${POSTGRES_PORT}/gaia_test
POSTGRES_URL=postgresql://gaia:gaia@localhost:${POSTGRES_PORT}/gaia_test
REDIS_URL=redis://localhost:${REDIS_PORT}/0
MONGODB_URL=mongodb://gaia:gaia@localhost:${MONGO_PORT}/gaia_test?authSource=admin
MONGO_DB=mongodb://gaia:gaia@localhost:${MONGO_PORT}/gaia_test?authSource=admin
CHROMADB_HOST=localhost
CHROMADB_PORT=${CHROMA_PORT}
RABBITMQ_URL=amqp://guest:guest@localhost:${RABBITMQ_PORT}/
GAIA_RABBITMQ_VHOST_BASE=${PERJOB_RABBITMQ_VHOST_BASE}
GAIA_RABBITMQ_WORKER_VHOSTS=${RABBITMQ_WORKER_VHOSTS}
GAIA_TEST_CONTAINERS="${PG_NAME} ${REDIS_NAME} ${MONGO_NAME} ${CHROMA_NAME} ${RABBITMQ_NAME}"
ENVEOF
  echo "Service endpoints written to $env_file"

  if [ -n "${GITHUB_ENV:-}" ]; then
    # GAIA_TEST_CONTAINERS is a bookkeeping list for teardown, not suite config
    # — keep it out of the job environment.
    grep -v "^GAIA_TEST_CONTAINERS=" "$env_file" >> "$GITHUB_ENV"
    echo "Published service URLs to GITHUB_ENV (runner index ${RUNNER_INDEX:-0})"
  fi
  ci_ok "test services: endpoints published (runner index ${RUNNER_INDEX:-0})"
}

# ── reset ─────────────────────────────────────────────────────────────────

# Flush the lane's whole 32-DB stripe, not just the 24 the workers use: a stray
# key outside the block is still this lane's litter. One docker exec, not one
# per DB: 32 execs cost 3.2 s of every services lane's teardown (run
# 33171716529); a single exec with the loop inside the container is ~0.3 s.
flush_redis_stripe() {
  local base="$1"
  docker exec "$REDIS_NAME" sh -c \
    "for db in \$(seq $base $((base + REDIS_STRIPE - 1))); do redis-cli -n \$db flushdb >/dev/null; done"
}

# Every database under a prefix: the app's own (gaia_test_r<lane> on the box, MONGO_DB_NAME,
# the one the live-server fuzz boots on) and the workers' <prefix>_gw0, _gw1, ...
drop_mongo_databases() {
  local prefix="$1"
  mongosh_eval "db.adminCommand({listDatabases:1,nameOnly:true}).databases
      .map(d => d.name)
      .filter(n => /^${prefix}(_|$)/.test(n))
      .forEach(n => { db.getSiblingDB(n).dropDatabase(); print('dropped ' + n); })"
}

# Delete the lane vhost (none for the default /, which is never deleted) and every
# worker vhost under base that exists; a vhost takes its queues and their contents with it.
delete_rabbitmq_vhosts() {
  local lane_vhost="$1" base="$2" ctl="rabbitmqctl --timeout ${RABBITMQ_CALL_TIMEOUT_SECS} -q"
  rabbit_exec "deleting the vhosts under ${base}" sh -c \
    "${ctl} list_vhosts name | grep -xE '${lane_vhost:+${lane_vhost}|}${base}_gw[0-9]+' \
      | xargs -r -n1 -P${RABBITMQ_DELETE_PARALLEL} ${ctl} delete_vhost"
}

# The definitions that make the lane vhost (none for the default /) and its workers', guest
# allowed everything on each: one import, not two rabbitmqctl calls per vhost.
rabbitmq_vhost_definitions() {
  local lane_vhost="$1" base="$2"
  python3 -c 'import json, sys
lane, base, workers = sys.argv[1], sys.argv[2], int(sys.argv[3])
names = ([lane] if lane else []) + [f"{base}_gw{n}" for n in range(workers)]
grant = {"user": "guest", "configure": ".*", "write": ".*", "read": ".*"}
print(json.dumps({"vhosts": [{"name": n} for n in names],
                  "permissions": [{**grant, "vhost": n} for n in names]}))' \
    "$lane_vhost" "$base" "$RABBITMQ_WORKER_VHOSTS"
}

# Recreate the lane vhost and its workers' empty: a vhost a cancelled job left keeps
# its queues and their contents, so each is deleted before it is made again.
provision_rabbitmq_vhosts() {
  local lane_vhost="$1" base="$2" definitions tries=0 status
  definitions="$(rabbitmq_vhost_definitions "$lane_vhost" "$base")"
  # `rabbitmq-diagnostics ping` (the readiness probe) answers before the
  # management subsystem accepts vhost commands, so right after `up` the first
  # rabbitmqctl call can fail with a usage/"not running" error. Retry briefly.
  while true; do
    status=0
    {
      delete_rabbitmq_vhosts "$lane_vhost" "$base" \
        && rabbit_exec "importing the vhosts under ${base}" sh -c \
          "printf '%s' \"\$1\" > /tmp/gaia-test-vhosts.json && rabbitmqctl --timeout ${RABBITMQ_CALL_TIMEOUT_SECS} -q import_definitions /tmp/gaia-test-vhosts.json" \
          _ "$definitions"
    } || status=$?
    ((status != 0)) || break
    ((status != BOUND_KILLED_STATUS)) || ci_die "RabbitMQ: provisioning the vhosts under ${base} on lane ${RUNNER_INDEX} hung"
    tries=$((tries + 1))
    ((tries < 30)) || ci_die "RabbitMQ: could not provision the vhosts under ${base} after 30 attempts"
    sleep 1
  done
  echo "RabbitMQ: vhost${lane_vhost:+ ${lane_vhost} and} ${base}_gw0-$((RABBITMQ_WORKER_VHOSTS - 1)) ready"
}

# Chroma has no namespace concept, so the lane's collections are identified by
# the name suffix the app appended (GAIA_CHROMA_COLLECTION_SUFFIX) and deleted
# one by one through the v2 REST API. python3 does the JSON parsing: the runner
# has it (it runs the pytest suite), and jq is not guaranteed to be installed.
# A listing that fails returns 1: read as "no collections", it once let a lane
# start on another lane's leftovers, failing in ways that look like pollution.
reset_chroma() {
  local suffix="$1"
  local base="http://localhost:${CHROMA_PORT}/api/v2/tenants/default_tenant/databases/default_database/collections"
  local listing names
  listing="$(curl -sf "${base}?limit=1000")" || return 1
  names="$(python3 -c 'import json,sys
for c in json.load(sys.stdin):
    print(c["name"])' <<< "$listing")" || return 1
  if [ -z "$names" ]; then
    echo "ChromaDB: the server holds no collections"
    return 0
  fi
  local name deleted=0
  while IFS= read -r name; do
    case "$name" in
      *"$suffix")
        if curl -sf -X DELETE "${base}/${name}" >/dev/null; then
          deleted=$((deleted + 1))
        else
          ci_warn "ChromaDB: failed to delete collection ${name}"
        fi
        ;;
    esac
  done <<< "$names"
  echo "ChromaDB: deleted ${deleted} collection(s) ending in ${suffix}"
}

# Releasing a namespace must NEVER red a green lane. Teardown runs from
# `if: always()`, and lanes that took no services (unit-a/unit-b run with
# services: "false") call it too — "there is nothing to reset" is the normal
# case for them, not an error.
cmd_reset() {
  set_topology
  local lane
  lane="$(lane_of "${1:-}")"

  if ! ci_on_the_box; then
    _down_perjob
    return 0
  fi
  if ! all_running; then
    ci_warn "shared test services are not running — nothing to reset for lane ${lane}"
    rm -f "$(env_file_for "$lane")" 2>/dev/null || true
    return 0
  fi

  local pg_db="gaia_test_r${lane}"
  local vhost="r${lane}"
  local redis_base=$((REDIS_BLOCK_START + lane * REDIS_STRIPE))
  local suffix="_r${lane}"

  # Every step below is best-effort: under set -e one Mongo or Rabbit hiccup
  # would abort the reset half-way. A warning per failed step, and the env file
  # always goes — `prepare` re-cleans the namespace before the next lane uses
  # it, so a partial reset costs nothing.
  if psql_exec "DROP DATABASE IF EXISTS ${pg_db} WITH (FORCE)" >/dev/null; then
    echo "Postgres: dropped ${pg_db}"
  else
    ci_warn "Postgres: dropping ${pg_db} failed"
  fi

  if flush_redis_stripe "$redis_base"; then
    echo "Redis: flushed DBs ${redis_base}-$((redis_base + REDIS_STRIPE - 1))"
  else
    ci_warn "Redis: flushing DBs ${redis_base}-$((redis_base + REDIS_STRIPE - 1)) failed"
  fi

  if drop_mongo_databases "gaia_test_r${lane}"; then
    echo "MongoDB: dropped gaia_test_r${lane}[_*] databases"
  else
    ci_warn "MongoDB: dropping gaia_test_r${lane}[_*] databases failed"
  fi

  reset_chroma "$suffix" || ci_warn "ChromaDB: resetting collections ending in ${suffix} failed"

  if delete_rabbitmq_vhosts "$vhost" "$vhost"; then
    echo "RabbitMQ: deleted vhost ${vhost} and its workers'"
  else
    ci_warn "RabbitMQ: deleting vhost ${vhost} and its workers' failed"
  fi

  rm -f "$(env_file_for "$lane")" || ci_warn "could not remove $(env_file_for "$lane")"
  ci_ok "test services: lane ${lane} released"
}

# ── down ──────────────────────────────────────────────────────────────────

# Remove the containers this job started. Reads the list `prepare` recorded so
# the names stay correct as the per-runner index changes, and falls back to the
# naming convention when the env file is gone (interrupted run, cleaned /tmp) so
# containers are never left holding their ports. Never fails the caller.
_down_perjob() {
  local env_file containers
  env_file="${GAIA_TEST_SERVICES_ENV:-$(env_file_for "${RUNNER_INDEX:-0}")}"
  if [ -f "$env_file" ]; then
    containers="$(grep '^GAIA_TEST_CONTAINERS=' "$env_file" | cut -d= -f2- | tr -d '"')"
  else
    containers=""
  fi
  [ -n "${containers// /}" ] || containers="$PG_NAME $REDIS_NAME $MONGO_NAME $CHROMA_NAME $RABBITMQ_NAME"
  # The container list is intentionally word-split into separate arguments.
  # shellcheck disable=SC2086
  docker rm -f $containers >/dev/null 2>&1 || true
  rm -f "$env_file" 2>/dev/null || true
  ci_ok "test services: torn down (runner index ${RUNNER_INDEX:-0})"
}

cmd_down() { cmd_reset "${1:-}"; }

cmd_exec() {
  [ "${1:-}" = "--" ] && shift
  if [ "$#" -eq 0 ]; then
    usage
    exit 2
  fi
  cmd_up
  cmd_prepare
  local env_file
  env_file="${GAIA_TEST_SERVICES_ENV:-$(env_file_for "$RUNNER_INDEX")}"
  set -a
  # shellcheck source=/dev/null
  source "$env_file"
  set +a
  export USE_REAL_SERVICES=1
  exec "$@"
}

# ── janitor ───────────────────────────────────────────────────────────────

# A cancelled job never runs its own reset, so its namespaces would accumulate
# until the box ran out of tmpfs. The env file's mtime is the liveness signal:
# `prepare` writes it at job start, and nothing outlives STALE_HOURS legitimately.
cmd_janitor() {
  set_topology
  if ! ci_on_the_box; then
    ci_ok "test services: janitor is a no-op off the box (GitHub-hosted runners are thrown away)"
    return 0
  fi
  if ! all_running; then
    ci_warn "shared test services are not running — nothing to collect"
    return 0
  fi
  local lane env_file swept=0
  for ((lane = 0; lane <= MAX_LANE; lane++)); do
    env_file="$(env_file_for "$lane")"
    [ -f "$env_file" ] || continue
    if [ -z "$(find "$env_file" -mmin "+$((STALE_HOURS * 60))" -print -quit)" ]; then
      continue
    fi
    echo "Lane ${lane}: env file older than ${STALE_HOURS}h — resetting"
    cmd_reset "$lane"
    swept=$((swept + 1))
  done
  ci_ok "test services: janitor reset ${swept} stale lane(s)"
}

cmd_ports() {
  local lane
  for ((lane = 0; lane <= MAX_LANE; lane++)); do
    perjob_ports "$lane"
  done | tr ' ' '\n'
  shared_ports | tr ' ' '\n'
}

# ── dispatch ──────────────────────────────────────────────────────────────

usage() {
  cat >&2 <<'USAGE'
Usage: test-services.sh <up|prepare|reset|down|janitor> [lane]
       test-services.sh exec -- <command> [args…]
       test-services.sh ports

  up            make the services exist and be ready (idempotent)
  prepare [r]   claim lane r's namespace, clean it, export its env contract
  reset [r]     release lane r's namespace (never fails a green lane)
  down          teardown for an `if: always()` step
  janitor       reset every lane whose env file is stale (the box only)
  exec -- cmd   run cmd against this lane's services (up + prepare first)
  ports         every host port any lane can bind, one per line

The topology (shared set on the box vs per-job containers) is decided from
RUNNER_NAME (lib/runner-host.sh) and RUNNER_INDEX; callers do not choose.
USAGE
}

main() {
  local sub="${1:-}"
  shift || true
  case "$sub" in
    up)      cmd_up "$@" ;;
    prepare) cmd_prepare "$@" ;;
    reset)   cmd_reset "$@" ;;
    down)    cmd_down "$@" ;;
    janitor) cmd_janitor "$@" ;;
    exec)    cmd_exec "$@" ;;
    ports)   cmd_ports ;;
    *)
      echo "test-services.sh: unknown subcommand '${sub}'" >&2
      usage
      exit 2
      ;;
  esac
}

main "$@"
