# infra/docker

Docker Compose configuration for all GAIA environments.

## Files

The self-host stack lives in `packages/cli/selfhost/`, not here: release-please releases the CLI only for changes under `packages/cli`, and the self-host bundle ships with each CLI release. This folder keeps the developer and simulation stacks.

| File | Purpose |
|---|---|
| `docker-compose.yml` | Local development — profile-gated app services, infra always on |
| `docker-compose.prod.yml` | **Moved** — production compose now lives in the private `theexperiencecompany/gaia-infra` repo (this repo is public; prod topology is not) |
| `../../packages/cli/selfhost/docker-compose.selfhost.yml` | Self-hosting (project `gaia-selfhost`) — image-only: pulls multi-arch `ghcr.io/theexperiencecompany/gaia` + `gaia-web`, all pinned to `GAIA_VERSION`; Caddy `proxy` profile is the single published port |
| `../../packages/cli/selfhost/docker-compose.build.yml` | Self-host override that builds the app images from this checkout (`gaia up --build`) |
| `../../packages/cli/selfhost/docker-compose.sandbox.yml` | Self-host override for the local code sandbox (`gaia up --code-sandbox`): mounts the Docker socket into the backend |
| `../../packages/cli/selfhost/docker-compose.bot-{discord,slack,telegram}.yml` + `bot.yml` | One override per self-host bot, added by `gaia bots add` (`ENV: selfhost`, `GAIA_API_URL=http://gaia-backend:8000`) |
| `docker-compose.sim.yml` | `mise dev:vm --sim` override pointing the dockered API at the scripted LLM stub |
| `../../packages/cli/selfhost/Caddyfile` | Self-host proxy: `/api/v1/*` and `/health/ready` → backend, everything else → web (`GAIA_BACKEND_UPSTREAM` / `GAIA_WEB_UPSTREAM` override the upstreams); HTTPS when `GAIA_DOMAIN` is set, with plain-HTTP `localhost` always answering for the CLI's readiness probe; `GAIA_CADDY_GLOBAL_OPTIONS=local_certs` for a domain no public CA will certify; optional `GAIA_LINK_DOMAIN` (307 `/<slug>` → `/l/<slug>`, `no-store`) and `GAIA_USERCONTENT_DOMAIN` (only `/api/v1/usercontent/*` → backend, Cookie/Authorization and Set-Cookie stripped) site blocks, whose compose fallback is an inert `http://*.gaia.invalid` address |
| `../../deploy/` | One-click deploy templates: `proxy.Dockerfile` (Caddyfile baked in), `coolify/gaia.yaml`, `digitalocean/`, and `render.yaml` at the repo root; all but `digitalocean/` are generated (`mise deploy:templates`) |
| `observability/` | Config files for Prometheus, Loki, Promtail, Grafana, Blackbox — see `observability/CLAUDE.md` before adding or editing an alert rule |

## Port Mappings (defaults, overridable via .env)

Dev compose (`docker-compose.yml`). The self-host compose publishes only the proxy rows marked "selfhost only"; its API and datastores are unpublished (use `docker compose exec`).

| Service | Host Port | Container Port | Override Var |
|---|---|---|---|
| API (gaia-backend) | 8000 | 80 | `API_HOST_PORT` |
| PostgreSQL | 5432 | 5432 | `POSTGRES_HOST_PORT` |
| Redis | 6379 | 6379 | `REDIS_HOST_PORT` |
| JuiceFS metadata Redis | 6380 | 6379 | `JFS_META_REDIS_HOST_PORT` |
| MongoDB | 27017 | 27017 | `MONGO_HOST_PORT` |
| RabbitMQ AMQP | 5672 | 5672 | `RABBITMQ_HOST_PORT` |
| RabbitMQ Management UI | 15672 | 15672 | `RABBITMQ_MGMT_PORT` |
| RabbitMQ Prometheus | 15692 | 15692 | `RABBITMQ_PROM_PORT` |
| Mongo Express | 8083 | 8081 | `MONGO_EXPRESS_HOST_PORT` |
| Grafana | 4000 | 3000 | `GRAFANA_HOST_PORT` |
| Loki | 3100 | 3100 | `LOKI_HOST_PORT` |
| Proxy HTTP (selfhost only) | 3000 | 80 | `WEB_HOST_PORT` |
| Proxy HTTPS (selfhost only) | 3443 | 443 | `HTTPS_HOST_PORT` |
| Discord bot server | 3200 | 3200 | `DISCORD_BOT_PORT` |
| Slack bot server | 3201 | 3201 | `SLACK_BOT_PORT` |
| Telegram bot server | 3202 | 3202 | `TELEGRAM_BOT_PORT` |
| WhatsApp bot server | 3203 | 3203 | `WHATSAPP_BOT_PORT` |

## Key Commands

```bash
# Mise (top-level dev workflows)
mise dev          # API + web natively, infra in docker. Port 8000 free for hot reload.
mise dev:vm      # API in docker (with JuiceFS FUSE mount) + web natively.
                  # Use when working on workspace v2, file uploads, artifacts, sandbox file ops.
                  # Builds the image from this checkout on every start and, in a linked
                  # worktree, uses that worktree's own Mongo and Postgres databases.

# Via Nx (preferred for ad-hoc docker control — auto-loads .env if present)
nx docker:up docker
nx docker:down docker
nx docker:restart docker
nx docker:logs docker
nx docker:ps docker

# Direct Docker Compose (from infra/docker/)
docker compose up -d                     # infra only (gaia-backend is profile-gated)
docker compose --profile backend up -d   # gaia-backend + voice-agent-worker + infra
docker compose --profile voice up -d     # voice-agent + infra
docker compose --profile bots up -d      # discord/slack/telegram/whatsapp bots
docker compose --profile all up -d       # everything

# Production — compose lives in gaia-infra (private); CI deploys it via Swarm

# Self-hosting, from packages/cli/selfhost/ (gaia up writes COMPOSE_PROFILES=proxy to its .env; without it nothing is published)
docker compose -f docker-compose.selfhost.yml --profile proxy up -d
docker compose -f docker-compose.selfhost.yml -f docker-compose.build.yml --profile proxy up -d --build  # from source
```

## Profiles (docker-compose.yml)

Services gated by profile (not started by default):
- `backend` — `gaia-backend`, `voice-agent-worker`
- `voice` — `voice-agent-worker`
- `bots` — `discord-bot`, `slack-bot`, `telegram-bot`, `whatsapp-bot`
- `observability` — `loki`, `promtail`, `grafana`
- `all` — everything above

Infrastructure services (postgres, redis, jfs-meta-redis, mongo, rabbitmq) start without any profile. Observability stack (loki/promtail/grafana) is opt-in — set `COMPOSE_PROFILES=observability` in `infra/docker/.env` or run `docker compose --profile observability up -d`.

## Service Dependencies

```
gaia-backend → postgres, redis, jfs-meta-redis, mongo (all healthy)
bots         → gaia-backend (healthy)
voice-agent  → (no hard deps in dev; depends on gaia-backend in prod)
grafana      → loki (healthy)
promtail     → loki (healthy)
```

## Gotchas

- **`gaia-backend` is profile-gated by design.** `docker compose up -d` (what `mise dev` and `nx docker:up` run) starts only infra services. The API is expected to run **natively** on the host via `nx dev api` for hot reload. To run the dockered API, opt in with `mise dev:vm` or `docker compose --profile backend up -d`. The dockered path is required for JuiceFS-backed features (workspace v2, file uploads, artifact streaming, sandbox file ops) because the FUSE mount needs `CAP_SYS_ADMIN` + `/dev/fuse` + `apparmor:unconfined`, which a native Mac process cannot provide. See `apps/api/CLAUDE.md` → "Native vs Dockered API" for what works in each mode.
- **API listens on port 80 inside the container** in dev/prod compose files. The host-side port is 8000. The selfhost compose file runs it on 8000 and never publishes it — the proxy is the only entrypoint, which is what makes the backend's `--forwarded-allow-ips *` safe. Do not add `ports:` to selfhost app or datastore services.
- **Self-host containers have no `container_name`** — address them via `docker compose -f docker-compose.selfhost.yml <cmd> <service>` so a `gaia-dev` stack can coexist with `gaia-selfhost`.
- **`LOG_FORMAT=json` and `LOG_COLORIZE=false`** are hardcoded in the dev compose for Docker-hosted app services; Promtail expects NDJSON from stdout — do not change these. The selfhost compose sets neither and caps json-file logs at 10m × 3.
- **The deploy templates are generated from the selfhost compose.** `deploy/coolify/gaia.yaml` (inline Caddyfile), `render.yaml` and `deploy/proxy.Dockerfile` are written by `scripts/ci/lib/deploy_templates.py` from `docker-compose.selfhost.yml`, `selfhost/Caddyfile` and the CLI's machine secrets (`packages/cli/src/lib/machine-secrets.json`). Never edit them by hand: change a source (or a platform table in the generator), run `mise deploy:templates`, commit the result. CI's api-schema lane (`checks.mjs deploy-templates`) fails on drift, and the generator fails loud on a compose service, key, volume or secret a platform table does not map.
- **A release's data migrations finish before its API starts.** `apps/api/scripts/post_deploy.py` is a one-off process, never a startup side effect: the `migrate` service in the selfhost and dev compose (the API waits on it with `service_completed_successfully`, so every `gaia up`/`update`/`start`/`restore` and the Coolify template run it), Render's `preDeployCommand`, `nx dev api` through `api:migrate`, and on GAIA Cloud `deploy.sh migrate` before `deploy.sh stack` (order in `scripts/ci/CLAUDE.md`). A new migration joins `POST_DEPLOY_STEPS`; nothing else. The previous release keeps serving while the step runs, so a migration that moves a field is expand/contract: the expand copies into the new shape and leaves the old field (the new code reads only the new shape), and a separate contract step drops the old field a release later. **Next release's step:** `apps/api/scripts/contract_moved_fields.py` (todo `notify_on_run`, notification `metadata` once its typed details are copied) is written but not in `POST_DEPLOY_STEPS`; the first release after this one ships appends `("contract_moved_fields", contract)` to it.
- **Promtail mounts `apps/api/logs`** to ship logs from services running outside Docker (e.g., `nx dev api`). This directory is created automatically when file logging is enabled.
- **There is no separate ARQ worker service.** `gaia-backend` runs every ARQ queue and cron in the API process (`app/core/lifespan.py`); job metrics are on its `/metrics` and job logs carry `service=gaia-backend`.
- **Fortress is never in the `gaia` image.** `BROWSER_HOST_FORTRESS=true` needs the `gaia-fortress` image (`apps/api/Dockerfile`'s `fortress` target): in dev, `docker build -f apps/api/Dockerfile --target fortress -t gaia-fortress .` and `BROWSER_HOST_CHROME_IMAGE=gaia-fortress`. A host with the flag on and no Fortress refuses to start.
- **RabbitMQ requires `observability/rabbitmq-enabled-plugins`** to be present (in dev compose). This file enables the Prometheus plugin.
- **Grafana default credentials**: admin / changeme (dev), admin / `$GRAFANA_ADMIN_PASSWORD` (prod). Set `GRAFANA_ADMIN_PASSWORD` in `.env` before production deployment.
- **PostgreSQL database name is `langgraph`** (not `gaia` or `postgres`).
- **`gaia-postgres` is Debian (glibc); its data directories used to be alpine (musl).** The two sort text differently, so a musl-made btree on text is out of order under glibc. `postgres/gaia-entrypoint.sh` rebuilds the btrees of any database with a NULL `datcollversion` (musl records none) on a socket-only server before Postgres serves, then records the version, so it runs once per data directory: self-host `gaia update`, dev volumes and prod alike. `postgres/test-musl-adoption.sh` proves it (ci.yml `docker-image`).
- **Voice agent caches HuggingFace models** in the `voice_agent_models` named volume. First start downloads models and is slow. In prod, `HF_HUB_OFFLINE=1` prevents re-downloads.
