# syntax=docker/dockerfile:1
# Voice Agent Dockerfile - multi-stage to keep build tools out of runtime
# Build from repo root with: docker build -f apps/voice-agent/Dockerfile .

# ---- Builder: compile Python packages ----
ARG PYTHON_VERSION=3.12.15

FROM python:${PYTHON_VERSION}-slim AS builder
WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

# Build-time deps (not shipped to production)
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    libpq-dev \
    libglib2.0-0

# Create appuser so the venv it creates in /app is owned correctly
RUN adduser --disabled-password --gecos '' --uid 1000 appuser \
    && chown appuser:appuser /app

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
COPY libs ./libs
COPY apps/voice-agent/pyproject.toml ./apps/voice-agent/

# setuptools needs write access to libs/ to create gaia_shared.egg-info during editable install
# Run as root here (before USER appuser) so chown succeeds on the root-owned copies
RUN chown -R appuser:appuser /app/libs

USER appuser

RUN --mount=type=cache,target=/home/appuser/.cache/uv,uid=1000 \
    uv sync --frozen --package gaia-voice-agent

# ---- Runtime: minimal production image ----
FROM python:${PYTHON_VERSION}-slim AS runtime
WORKDIR /app

# Runtime-only system libs — no build-essential or *-dev packages
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libjemalloc2 \
    libpq5 \
    curl

# Create appuser with same UID so copied venv ownership is consistent
RUN adduser --disabled-password --gecos '' --uid 1000 appuser \
    && chown appuser:appuser /app

# Copy venv from builder (already owned by appuser — no chown layer needed)
COPY --from=builder /app/.venv /app/.venv

# gaia-shared is an editable install: the venv points at these sources
COPY libs ./libs

RUN mkdir -p /app/apps/voice-agent/logs \
    && chown -R appuser:appuser /app/libs /app/apps/voice-agent

USER appuser

# jemalloc hands freed memory back within a second; glibc kept a separate pool for each of the
# worker's threads. PYTHONMALLOC sends Python's own small objects to it too.
ENV PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH \
    LD_PRELOAD=libjemalloc.so.2 \
    PYTHONMALLOC=malloc \
    MALLOC_CONF=background_thread:true,narenas:1,dirty_decay_ms:1000,muzzy_decay_ms:0

# Copy app source (root-owned, readable by appuser)
COPY apps/voice-agent/src/ ./apps/voice-agent/src/

# Entrypoint: reads Docker Swarm secrets into env vars before exec-ing the
# process (same script as the API image; its JuiceFS section self-skips here
# because the juicefs binary and R2 env vars are absent).
COPY --chmod=0755 scripts/docker-entrypoint.sh /entrypoint.sh

WORKDIR /app/apps/voice-agent

# Stamped onto every wide event as the `commit` field (see shared.py.wide_events
# env_context) so Loki queries can correlate errors with deploys.
ARG GIT_COMMIT_SHA=""
ENV GIT_COMMIT_SHA=${GIT_COMMIT_SHA}

ENTRYPOINT ["/entrypoint.sh"]
CMD ["python", "-m", "src", "start"]
