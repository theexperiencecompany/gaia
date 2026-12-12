#!/usr/bin/env bash
#
# Bring up GAIA's backing services on a machine with no Docker daemon.
#
# Cloud sandboxes (Claude Code on the web, CI runners, dev containers) usually
# have no /var/run/docker.sock, so `docker compose up` in infra/docker/ is not
# an option. Everything here installs and runs natively instead, pinned to the
# same major versions we ship in prod (the prod compose lives in gaia-infra).
#
#   ./scripts/dev/sandbox-services.sh up      # install (if needed) + start
#   ./scripts/dev/sandbox-services.sh status  # per-service port probe
#   ./scripts/dev/sandbox-services.sh seed    # minimum rows required to boot (source sandbox-env.sh first)
#   ./scripts/dev/sandbox-services.sh down    # stop
#
# After `up` and `seed`, apps/api boots with scripts/dev/sandbox-env.sh.
#
# Requires root (apt-get + /usr/local/bin). Idempotent: re-running is safe.
set -euo pipefail

REDIS_DATA="${REDIS_DATA:-/var/lib/gaia-redis}"
RUN_DIR="${RUN_DIR:-/var/log/gaia-sandbox}"
PG_CONF_ROOT="${PG_CONF_ROOT:-/etc/postgresql}"
PG_SHARE_ROOT="${PG_SHARE_ROOT:-/usr/share/postgresql}"
API_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../apps/api" && pwd)"

log() { printf '\033[36m[sandbox]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[sandbox] %s\033[0m\n' "$*" >&2; exit 1; }

port_open() { python3 -c "
import socket,sys
s=socket.socket(); s.settimeout(2)
sys.exit(0 if s.connect_ex(('127.0.0.1',$1))==0 else 1)"; }

wait_for_port() {
  local port=$1 name=$2 tries=${3:-30}
  for _ in $(seq "$tries"); do
    port_open "$port" && { log "$name ready on $port"; return 0; }
    sleep 2
  done
  die "$name never opened port $port — check $RUN_DIR/$name.log"
}

install_apt_services() {
  local missing=()
  command -v redis-server   >/dev/null || missing+=(redis-server)
  command -v rabbitmq-server >/dev/null || missing+=(rabbitmq-server)
  compgen -G "$PG_CONF_ROOT/*/main" >/dev/null || missing+=(postgresql)
  if [ ${#missing[@]} -gt 0 ]; then
    log "apt-get install: ${missing[*]}"
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${missing[@]}"
  fi
  install_pgvector
}

# GAIA's Postgres image ships pgvector; the distro cluster needs the package that
# matches its major version.
install_pgvector() {
  compgen -G "$PG_SHARE_ROOT/*/extension/vector.control" >/dev/null && return 0
  local pg_major
  pg_major="$(ls "$PG_CONF_ROOT" | head -1)"
  log "apt-get install: postgresql-${pg_major}-pgvector"
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "postgresql-${pg_major}-pgvector"
}

start_all() {
  mkdir -p "$RUN_DIR"

  # --dir matters: redis snapshots to $PWD/dump.rdb by default, so starting it
  # from a checkout drops a binary dump into the working tree that a careless
  # `git add -A` will happily commit.
  port_open 6379 || {
    log "starting redis"
    mkdir -p "$REDIS_DATA"
    redis-server --port 6379 --daemonize yes --dir "$REDIS_DATA"
  }
  wait_for_port 6379 redis

  # RabbitMQ must NOT run as root: the server refuses a root-owned
  # .erlang.cookie, and a root-owned log path makes it die with
  # {cannot_log_to_file, eacces}. Run as the packaged rabbitmq user and let it
  # use its own default log dir. Same class of bug as the docker-library
  # #318 issue documented in .github/CLAUDE.md.
  port_open 5672 || {
    log "starting rabbitmq (as user rabbitmq)"
    su -s /bin/bash rabbitmq -c "rabbitmq-server -detached"
  }
  wait_for_port 5672 rabbitmq 45

  port_open 5432 || {
    log "starting postgres"
    pg_ctlcluster "$(ls "$PG_CONF_ROOT" | head -1)" main start || true
  }
  wait_for_port 5432 postgres
  # sandbox-env.sh connects as postgres:postgres over TCP; the packaged role has no password.
  su -s /bin/bash postgres -c "psql -qc \"ALTER USER postgres PASSWORD 'postgres'\""

}

# The API refuses to boot until subscription plans exist
# (app/services/startup_validation.py, strategy=ERROR). A plain count,
# so seeding the catalogue once clears the gate. The engine migrates the
# schema to head before the first query, so this works on an empty database.
seed_plans() {
  log "seeding subscription_plans"
  (cd "$API_DIR" && uv run --no-build python - <<'PY'
import asyncio
import json

from app.db.postgresql import run_with_postgres
from app.db.repositories.plans import plan_repository
from scripts.plan_catalogue import ADVERTISED_PRO_MONTHLY_PRICE, ProductPrice, build_plan_catalogue

# The catalogue scripts/payment_setup.py writes, priced as advertised instead of read from
# Dodo (unreachable here), so every row carries what PlanDocument requires.
advertised = json.loads(ADVERTISED_PRO_MONTHLY_PRICE.read_text())
monthly = ProductPrice("dev_pro_monthly", advertised["amount"], advertised["currency"])
yearly = ProductPrice("dev_pro_yearly", advertised["amount"] * 12, advertised["currency"])


async def seed() -> int:
    if await plan_repository.count() == 0:
        for plan in build_plan_catalogue(monthly, yearly):
            await plan_repository.create(plan)
    return await plan_repository.count()


print(f"subscription_plans={asyncio.run(run_with_postgres(seed()))}")
PY
  )
}

status_all() {
  for pair in "6379 redis" "5672 rabbitmq" "5432 postgres"; do
    set -- $pair
    port_open "$1" && printf '  %-10s %-8s UP\n' "$2" "$1" || printf '  %-10s %-8s DOWN\n' "$2" "$1"
  done
}

# Sourced (by the tests), only the functions are wanted.
[[ "${BASH_SOURCE[0]}" != "$0" ]] && return 0

case "${1:-up}" in
  up)
    [ "$(id -u)" -eq 0 ] || die "run as root (apt-get + /usr/local/bin)"
    install_apt_services
    start_all
    log "all services up — now: $0 seed"
    ;;
  seed)   seed_plans ;;
  status) status_all ;;
  down)
    redis-cli shutdown nosave 2>/dev/null || true
    su -s /bin/bash rabbitmq -c "rabbitmqctl stop" 2>/dev/null || true
    log "stopped (postgres left running — pg_ctlcluster stop it manually)"
    ;;
  *) die "usage: $0 {up|seed|status|down}" ;;
esac
