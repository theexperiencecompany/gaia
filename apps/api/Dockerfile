# syntax=docker/dockerfile:1

# ---- Browsers: Playwright's Chromium, keyed ONLY on its version ----
# crawl4ai's dedicated crawls (no UndetectedAdapter anywhere in app/, so crawl4ai
# never takes its patchright path) and the browser host's default Chromium
# (resolve_chromium_path) launch Playwright's, so only Playwright's revision is
# downloaded, and patchright is excluded from the lock (root pyproject.toml
# exclude-dependencies). Fortress, the host's opt-in engine, is the fortress target's alone.
#
# --only-shell: both launchers run headless and take Playwright's headless shell,
# so the full ~620 MB Chromium build was never started.
#
# No --force (re-downloads unconditionally) and no --with-deps (an apt install
# into this throwaway rootfs; the runtime installs its own deps further down).
# This stage is invalidated only by the ARG below, never by uv.lock or code.
#
# PLAYWRIGHT_VERSION must equal the uv.lock entry: a drift means the runtime
# looks for a revision that is not in /opt/browsers and Chromium fails to
# launch. scripts/ci/audit.sh playwright-pin enforces it in CI.
# Runtime versions are declared once: .python-version for Python, mise.toml
# for Rust. Docker cannot read a file in a FROM line, so these ARGs mirror
# them and tools/lints/check_tool_pins.py fails when one disagrees.
ARG PYTHON_VERSION=3.15.3
ARG MODELS_PYTHON_VERSION=3.14
ARG RUST_VERSION=1.99.1
# Node version is declared once in .node-version; this default mirrors it and
# tools/lints/check_tool_pins.py fails if the two disagree.
ARG NODE_VERSION=24.22.1

FROM python:${PYTHON_VERSION}-slim AS browsers
ARG PLAYWRIGHT_VERSION=1.60.0
# Optional package index override. Defaults to upstream PyPI so a plain
# `docker build` is unchanged; CI passes a nearer mirror as a build arg on
# runners whose route to PyPI's CDN is slow. Hashes in uv.lock are verified
# either way, so a mirror cannot substitute a different artifact.
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --only-binary :all: "playwright==${PLAYWRIGHT_VERSION}" \
    && python -m playwright install --only-shell chromium

# ---- Models: the memory engine's ONNX weights, baked so first boot never downloads them ----
# A cold container used to fetch ~1.5 GB from Hugging Face before the API could
# serve (self-host first boot: 1.5-4 min, or never on a slow link). Only the
# files fastembed loads are taken, at a pinned commit, laid out as
# /opt/models/<repo id>; app/embeddings/engine.py loads them through
# MEMORY_BAKED_MODELS_DIR. Keyed only on these ARGs and scripts/bake_models.py,
# so the layer is shared across every build. The repo ids must equal LOCAL_EMBEDDING_MODEL.name and
# RERANKER_MODEL_NAME in app/constants/memory.py (scripts/ci/audit.sh model-pin).
# onnxruntime writes the files, and has no build for the app's Python: MODELS_PYTHON_VERSION, the
# minor version scripts/dev/sync-models.sh installs the models' own environment on.
FROM python:${MODELS_PYTHON_VERSION}-slim AS models
ARG HF_HUB_VERSION=1.5.0
# Writes the model files the runtime reads: never newer than uv.lock's onnxruntime.
ARG ONNXRUNTIME_VERSION=1.32.0
# Same index override as the browsers stage.
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
ARG EMBEDDING_MODEL=mixedbread-ai/mxbai-embed-large-v1
ARG EMBEDDING_MODEL_REVISION=b33106f585b9ce46904ad7443a3b52b7a63e231c
ARG RERANKER_MODEL=jinaai/jina-reranker-v1-turbo-en
ARG RERANKER_MODEL_REVISION=b8c14f4e723d9e0aab4732a7b7b93741eeeb77c2
RUN --mount=type=cache,target=/root/.cache/pip \
    --mount=type=bind,source=apps/api/scripts/bake_models.py,target=/bake_models.py \
    pip install --only-binary :all: "huggingface_hub==${HF_HUB_VERSION}" "onnxruntime==${ONNXRUNTIME_VERSION}" \
    && python /bake_models.py /opt/models \
       "${EMBEDDING_MODEL}@${EMBEDDING_MODEL_REVISION}" "${RERANKER_MODEL}@${RERANKER_MODEL_REVISION}"

# ---- The local models' environment, which app.embeddings starts its processes in ----
FROM python:${PYTHON_VERSION}-slim AS model-env
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_INSTALL_DIR=/opt/models-python
ARG UV_DEFAULT_INDEX=https://pypi.org/simple
ENV UV_DEFAULT_INDEX=${UV_DEFAULT_INDEX}
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml ./apps/api/
COPY libs/pyproject.toml ./libs/
COPY apps/voice-agent/pyproject.toml ./apps/voice-agent/
COPY tools/db-migration/pyproject.toml ./tools/db-migration/
COPY scripts/dev/sync-models.sh ./scripts/dev/
RUN --mount=type=cache,target=/root/.cache/uv bash scripts/dev/sync-models.sh /opt/models-env

# ---- Builder: install the Python dependency closure (no browsers here) ----
FROM python:${PYTHON_VERSION}-slim AS builder
WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

# Install build-time only system deps (not shipped to production)
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    libpq-dev

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_SYSTEM_PYTHON=1 \
    UV_PROJECT_ENVIRONMENT=/usr/local

# Same override for uv's own fetches (see the browsers stage). Declared here so
# the layer is invalidated only when the value actually changes.
ARG UV_DEFAULT_INDEX=https://pypi.org/simple
ENV UV_DEFAULT_INDEX=${UV_DEFAULT_INDEX}

# Copy workspace structure for uv to resolve dependencies
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml ./apps/api/
# Manifests only. Our own packages are installed in the runtime stage, so an edit under libs
# keeps this step cached. Bind-mounting their sources here does not: BuildKit keys the step on
# what it mounts, and one shared-code edit reinstalled everything (200 s, run 51470545670).
COPY libs/pyproject.toml ./libs/
COPY tools/db-migration/pyproject.toml ./tools/db-migration/

# UV_PROJECT_ENVIRONMENT=/usr/local tells uv sync to use the system Python dir
# instead of creating a .venv — entry points (crawl4ai-setup etc.) land in /usr/local/bin
# No --no-build: cloudinary, pysher and standardwebhooks ship only sdists; --frozen builds only hash-pinned
# ones. Sonar docker:S8541 does not honour NOSONAR, so it is resolved as Accepted in the SonarCloud UI.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --package gaia --group backend \
    && uv sync --frozen --no-dev --no-install-workspace --inexact --package gaia-db-migration

# Vendored test suites (pandas, scipy, numpy, pyarrow, ...) are never imported at
# runtime; dropping them before the runtime COPY saves ~120 MB.
RUN find /usr/local/lib/python3.15/site-packages -type d -name tests -prune -exec rm -rf {} +

# NOTE: crawl4ai-setup deliberately does NOT run here. Its browser downloads
# live in the `browsers` stage (keyed on tool versions, not uv.lock) and its
# home-directory/db half runs in the runtime stage as the user that actually
# reads it. Running it here cost 244s per uv.lock change and shipped nothing:
# the state went to /root/.crawl4ai inside a discarded builder rootfs, and the
# `--mount=type=cache,target=/root/.cache/crawl4ai` guarding it pointed at a
# path crawl4ai never writes.

# ---- Obscura build: compile the browser engine from source ----
# Built from source, never a release tarball: our fixes ride on the pinned commit
# as a patch series (below), which no release artifact can carry. The pin is a
# commit past v0.2.2 with the dynamic-import / frame-realm SIGSEGV fix (upstream
# #850 + #841, PR #864). deno_core's v8 crate pulls a PREBUILT V8, so this compiles
# Rust only (~few min), not V8. render+stealth = the build we launch with
# --stealth (native rendering + TLS impersonation). libunwind-dev is required by
# the stealth feature's BoringSSL (btls-sys); GitHub's runners preinstall it so
# Obscura's own CI never lists it.
FROM rust:${RUST_VERSION}-slim-bookworm AS obscura-builder
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    build-essential ca-certificates clang cmake git libclang-dev \
    libssl-dev libunwind-dev llvm-dev make perl pkg-config
ARG OBSCURA_COMMIT=8f9c630b17d655920e13907afd8b498bbb9a2291
# Our fixes ride on the pinned upstream commit as a patch series, so taking an
# update is a pin bump: git am fails the build loudly when a patch no longer
# applies, and one upstream has merged is deleted from the series.
COPY apps/api/obscura-patches /obscura-patches
WORKDIR /obscura
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    git clone https://github.com/h4ckf0r0day/obscura . \
    && git checkout "${OBSCURA_COMMIT}" \
    && git -c user.name=gaia -c user.email=build@heygaia.io am /obscura-patches/*.patch \
    && cargo build --locked --release -p obscura-cli --bins --features render,stealth

# The engine's own tests, patches included, on the features the image ships.
# Not on the runtime image's path: .github/workflows/obscura-compat.yml builds
# this target whenever the series changes. nextest runs each test in its own
# process, as upstream's CI does: some tests set process-wide env. The gzip
# fixture binds loopback, so only it runs with private networks allowed.
FROM obscura-builder AS obscura-test
ARG NEXTEST_VERSION=0.9.146
ARG OBSCURA_TEST_FEATURES=obscura-cli/render,obscura-cli/stealth,obscura/render,obscura/stealth
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    cargo install --locked cargo-nextest --version "${NEXTEST_VERSION}" \
    && cargo nextest run --locked --release --workspace --no-fail-fast \
       --features "${OBSCURA_TEST_FEATURES}" -E 'not test(stealth_client_decodes_gzip_response)' \
    && OBSCURA_ALLOW_PRIVATE_NETWORK=1 cargo nextest run --locked --release --workspace \
       --features "${OBSCURA_TEST_FEATURES}" -E 'test(stealth_client_decodes_gzip_response)'

# Just the two binaries, for `--target obscura-bin --output type=local`: the
# nightly compat probe (.github/workflows/obscura-compat.yml) runs this exact build.
FROM scratch AS obscura-bin
COPY --from=obscura-builder /obscura/target/release/obscura /obscura
COPY --from=obscura-builder /obscura/target/release/obscura-worker /obscura-worker

# ---- Artifact validator: @gaia/artifacts' validator as one Node script ----
# create_artifact checks every generated program with it (app/services/openui_artifacts/
# validate.py). Only the validator's and the library's runtime dependencies are installed,
# and only the bundle and the node binary reach the runtime.
FROM node:${NODE_VERSION}-slim AS artifact-validator
WORKDIR /src
RUN corepack enable && corepack prepare pnpm@10.17.1 --activate
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY patches ./patches
COPY tools/artifact-validate/package.json ./tools/artifact-validate/
COPY libs/artifacts/package.json ./libs/artifacts/
RUN --mount=type=cache,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile --ignore-scripts --prod --filter "@gaia/artifact-validate..."
COPY tools/artifact-validate ./tools/artifact-validate
COPY libs/artifacts/src ./libs/artifacts/src
RUN node tools/artifact-validate/build.mjs

# ---- Runtime: minimal production image ----
FROM python:${PYTHON_VERSION}-slim AS runtime-base
WORKDIR /app

# Install only runtime system libraries (no build-essential / *-dev)
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    curl \
    fuse3 \
    libpq5 \
    postgresql-client \
    tesseract-ocr

# Early in the stage so code and dependency changes never re-key this ~1.5 GB layer.
COPY --from=models /opt/models /opt/models

# JuiceFS client — needed by the host-side sidecar mount that the API writes
# skills + migration data through. Sandboxes have their own copy baked into
# the E2B template.
# Arch-aware: TARGETARCH is auto-populated by BuildKit (amd64/arm64). Using a
# native binary matters — the amd64 build crashes (Go runtime abort in the PG
# meta client) under Rosetta/QEMU emulation on arm64 hosts (Apple Silicon
# dev, Graviton prod).
ARG TARGETARCH
ARG JUICEFS_VERSION=1.3.0
RUN curl --proto "=https" --tlsv1.2 -fsSL "https://github.com/juicedata/juicefs/releases/download/v${JUICEFS_VERSION}/juicefs-${JUICEFS_VERSION}-linux-${TARGETARCH:-amd64}.tar.gz" \
    | tar -xz -C /tmp \
    && install -m 0755 /tmp/juicefs /usr/local/bin/juicefs \
    && rm -rf /tmp/juicefs /tmp/LICENSE /tmp/README.md

# Docker CLI (client only) — the self-host local coding sandbox
# (app/services/sandbox/local_sandbox.py) drives per-user sibling containers
# with `docker exec`/`docker cp` through the host socket the self-host compose
# mounts. Docker names arches x86_64/aarch64, not BuildKit's amd64/arm64.
ARG DOCKER_CLI_VERSION=29.9.0
RUN case "${TARGETARCH:-amd64}" in \
      amd64) arch=x86_64 ;; \
      arm64) arch=aarch64 ;; \
      *) echo "unsupported arch ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
    && curl --proto "=https" --tlsv1.2 -fsSL "https://download.docker.com/linux/static/stable/${arch}/docker-${DOCKER_CLI_VERSION}.tgz" \
    | tar -xz -C /tmp docker/docker \
    && install -m 0755 /tmp/docker/docker /usr/local/bin/docker \
    && rm -rf /tmp/docker

# Obscura — the browser-host engine (default; BROWSER_ENGINE=obscura). A single
# self-contained Rust CDP server + its render worker, built from source in the
# obscura-builder stage above (the fixed commit; v0.2.2's release tarball crashes
# the whole process on dynamic-import pages — see that stage's comment). Native
# render build needs no runtime libs beyond glibc (Obscura ships on distroless).
COPY --from=obscura-builder /obscura/target/release/obscura /opt/obscura/obscura
COPY --from=obscura-builder /obscura/target/release/obscura-worker /opt/obscura/obscura-worker
RUN chmod 0755 /opt/obscura/obscura /opt/obscura/obscura-worker

# Copy uv binary (pinned version)
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

# Copy Python packages and entry points from builder
COPY --from=builder /usr/local/lib/python3.15/site-packages /usr/local/lib/python3.15/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# The local models' environment and its Python
COPY --from=model-env /opt/models-python /opt/models-python
COPY --from=model-env /opt/models-env /opt/models-env

# Copy Playwright's Chromium (see the browsers stage)
COPY --from=browsers /opt/browsers /opt/browsers

# Install the Chromium system-dependency set for the bundled Playwright browser.
# Using Playwright's own installer (not a hand-maintained apt list) keeps the
# deps correct across Debian releases — notably the trixie ``t64`` library
# renames (libatk-bridge-2.0-0t64, libcups2t64, libatspi2.0-0t64, …) that a
# static list misses. Their absence is what made crawl4ai's Chromium fail to
# launch ("libatk-bridge-2.0.so.0: cannot open shared object file"), silently
# degrading webpage fetch and deep research to the httpx fallback.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && playwright install-deps chromium

# The tokenizer hosted embeddings cut long inputs with, baked so no request waits on its download.
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

# The artifact validator: node itself and the one-file bundle validate.py runs. Above the
# sources, so a source change does not fetch the stage that builds it.
COPY --from=artifact-validator /usr/local/bin/node /usr/local/bin/node
COPY --from=artifact-validator /src/tools/artifact-validate/dist ./tools/artifact-validate/dist

# MALLOC_*: glibc gives each thread its own pool (up to 8 per core) and keeps what is freed in
# them. Two pools that return free memory hold about 170 MB less after a day's chats.
# SSL_CERT_FILE: psycopg's wheel bundles an OpenSSL that cannot find Debian's CA store, so a
# verify-full URL's sslrootcert=system fails without it (libpq reads this variable).
ENV ENV=production \
    MALLOC_ARENA_MAX=2 \
    MALLOC_TRIM_THRESHOLD_=131072 \
    MALLOC_MMAP_THRESHOLD_=65536 \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_SYSTEM_PYTHON=1 \
    UV_PROJECT_ENVIRONMENT=/usr/local \
    PYTHONPATH=/app/apps/api \
    PLAYWRIGHT_BROWSERS_PATH=/opt/browsers \
    OBSCURA_BIN=/opt/obscura/obscura \
    MEMORY_BAKED_MODELS_DIR=/opt/models \
    MEMORY_MODEL_PYTHON=/opt/models-env/bin/python

# Copy workspace pyproject files (needed for uv run --group)
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml ./apps/api/
# The runtime needs the real sources: gaia-shared is an editable install here
# (see the chown note below), so the sources must ship. Narrowed to what the
# editable install actually exposes — libs/pyproject.toml declares
# `packages.find include = ["shared*"]`, and apps/api only ever imports
# `shared` / `shared.py.*`. This drops libs/shared/ts (1.2 MB of TypeScript)
# and libs/wake-word (880 KB), neither of which is a Python package.
COPY libs/pyproject.toml ./libs/
COPY libs/shared/__init__.py libs/shared/py.typed libs/shared/bot-identity.json libs/shared/onboarding-needs.json ./libs/shared/
COPY libs/shared/py ./libs/shared/py
COPY libs/shared/assets ./libs/shared/assets
# db-transfer and db-verify (gaia-db-migration's core, no anonymiser), which a self-host
# upgrade runs in the migrate service; an editable install, and decisions.yaml is read beside src.
COPY tools/db-migration/pyproject.toml tools/db-migration/decisions.yaml ./tools/db-migration/
COPY tools/db-migration/src ./tools/db-migration/src
# Our own packages, editable, onto the third-party ones the builder installed. Those are compiled
# already, so this adds a few links and commands.
ARG UV_DEFAULT_INDEX=https://pypi.org/simple
RUN --mount=type=cache,target=/root/.cache/uv \
    export UV_COMPILE_BYTECODE=0 UV_DEFAULT_INDEX=${UV_DEFAULT_INDEX} \
    && uv sync --frozen --no-dev --inexact --package gaia --group backend \
    && uv sync --frozen --no-dev --inexact --package gaia-db-migration

# Setup non-root user and permissions
# - libs needs to be writable so setuptools can create gaia_shared.egg-info during editable install
# - /app/uv.lock and /app/pyproject.toml need to be writable because `uv run` may touch the
#   lockfile even when nothing changed (e.g. metadata refresh). Failing back to read-only
#   produces "Permission denied" on every invocation in the running container.
RUN adduser --disabled-password --gecos '' appuser \
    && mkdir -p /home/appuser/.cache \
    && chown -R appuser:appuser /home/appuser \
    && mkdir -p /app/apps/api/logs \
    && chown appuser:appuser /app/apps/api/logs \
    && chown -R appuser:appuser /app/libs \
    && chown appuser:appuser /app/uv.lock /app/pyproject.toml \
    && mkdir -p /etc/gaia /var/cache/juicefs /mnt/jfs /var/lib/gaia/files \
    && chown -R appuser:appuser /etc/gaia /var/cache/juicefs /mnt/jfs /var/lib/gaia \
    # Persistent fastembed model cache (MEMORY_MODEL_CACHE_DIR). Pre-created and
    # owned by appuser so a mounted named volume inherits writable ownership.
    && mkdir -p /models \
    && chown appuser:appuser /models

# The non-browser half of crawl4ai-setup: the ~/.crawl4ai skeleton and its
# sqlite db. It must be created for `appuser`, not root — the old builder wrote
# it to /root/.crawl4ai and then threw the rootfs away, so the running
# container built it lazily on the first crawl. HOME is set explicitly because
# crawl4ai resolves the location through Path.home().
RUN HOME=/home/appuser python -c "from crawl4ai.install import setup_home_directory, run_migration; \
      setup_home_directory(); run_migration()" \
    && chown -R appuser:appuser /home/appuser/.crawl4ai /home/appuser/global.yml

# Copy API application code (root-owned, readable by appuser)
COPY apps/api/app ./apps/api/app
COPY apps/api/scripts ./apps/api/scripts
# uv compiles the libraries, not this code, and the root-owned tree keeps a running process
# from saving its own, so without this every start translates the whole app again.
RUN python -m compileall -q -j 0 ./apps/api/app ./apps/api/scripts ./libs/shared
# The knowledge base the catalog seeds at boot (app/constants/catalog.py GAIA_KNOWLEDGE_PATH).
COPY docs/GAIA.md ./docs/GAIA.md

# Entrypoint: reads Docker Swarm secrets into env vars before exec-ing the process
COPY scripts/docker-entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

WORKDIR /app/apps/api

USER appuser
EXPOSE 8000
# A browser-host container (python -m app.browser_host) serves the internal
# network; its port is never published. Natively the host binds loopback.
ENV BROWSER_HOST_BIND_ADDRESS=0.0.0.0

# Stamped onto every wide event as the `commit` field (see shared.py.wide_events
# env_context) so Loki queries can correlate errors with deploys. Kept in the final
# targets (after runtime-base and after fortress copies /opt/fortress) so a commit
# SHA change never invalidates the ~400 MB Fortress layer.
FROM runtime-base AS runtime
ARG GIT_COMMIT_SHA=""
ENV GIT_COMMIT_SHA=${GIT_COMMIT_SHA}

ENTRYPOINT ["/entrypoint.sh"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--forwarded-allow-ips", "*"]

# ---- Fortress: the API image plus the browser host's opt-in Chromium ----
# Published as gaia-fortress, for a browser host that sets BROWSER_HOST_FORTRESS
# (off by default). The default `api` target never builds these two stages, so
# the API, worker and self-host images do not depend on an optional binary.
# Fortress is a Chromium fork that sets the fingerprint in C++, driven over CDP like
# Chrome. Pinned to a release and its SHA-256 per arch (the release's SHA256SUMS);
# scripts/ci/browser.sh reads these ARGs, so CI's browser stack runs this exact
# build. Downloaded in its own stage, keyed only on these ARGs, so a code change
# never re-fetches it. The slim base has no curl: Python's urllib fetches it.
FROM python:${PYTHON_VERSION}-slim AS fortress-dist
ARG TARGETARCH
ARG FORTRESS_VERSION=156.0.8078.47
ARG FORTRESS_SHA256_AMD64=fa56589c44765627447be075afa9675b06b09befdb8b62347391b9a83e4812b2
ARG FORTRESS_SHA256_ARM64=2fead923de56b92fad78940bde373c07d38a925f229b710353e601b07d13af87
RUN case "${TARGETARCH:-amd64}" in \
      amd64) platform=linux-x64 sha256="${FORTRESS_SHA256_AMD64}" ;; \
      arm64) platform=linux-arm64 sha256="${FORTRESS_SHA256_ARM64}" ;; \
      *) echo "unsupported arch ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
    && python -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' \
       "https://github.com/tiliondev/fortress/releases/download/v${FORTRESS_VERSION}/fortress-v${FORTRESS_VERSION%%.*}-${platform}.tar.gz" \
       /tmp/fortress.tar.gz \
    && echo "${sha256}  /tmp/fortress.tar.gz" | sha256sum -c - \
    && mkdir -p /opt/fortress \
    && tar -xzf /tmp/fortress.tar.gz -C /opt/fortress --strip-components=1 \
    && rm -f /tmp/fortress.tar.gz

# The host launches /opt/fortress/tilion (FORTRESS_IMAGE_BIN), its launcher, which
# sets up the fonts; its runtime libraries are Chromium's, installed by the runtime
# stage's playwright install-deps. TILION_LICENSE_KEY (browser_host_settings) is
# passed through; the pinned release runs its strongest engine with or without it.
FROM runtime-base AS fortress
COPY --from=fortress-dist /opt/fortress /opt/fortress
ARG GIT_COMMIT_SHA=""
ENV GIT_COMMIT_SHA=${GIT_COMMIT_SHA}

ENTRYPOINT ["/entrypoint.sh"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--forwarded-allow-ips", "*"]

# ---- Browser host alone: what one Cloudflare Container runs ----
# apps/browser-host-worker builds this target. Only the host's own packages (the browser-host
# dependency group), no models, JuiceFS or backend, so a container starts in seconds. It ships
# both Chromium and Fortress; BROWSER_HOST_FORTRESS picks, as it does on our own hosts.
FROM python:${PYTHON_VERSION}-slim AS browser-host
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml ./apps/api/
COPY libs/pyproject.toml ./libs/
COPY tools/db-migration/pyproject.toml ./tools/db-migration/
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=from=ghcr.io/astral-sh/uv:0.14.0,source=/uv,target=/bin/uv \
    UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/usr/local \
    uv sync --frozen --no-build --package gaia --only-group browser-host
COPY --from=browsers /opt/browsers /opt/browsers
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    playwright install-deps chromium
COPY --from=fortress-dist /opt/fortress /opt/fortress
COPY libs/shared/__init__.py libs/shared/py.typed libs/shared/bot-identity.json ./libs/shared/
COPY libs/shared/py ./libs/shared/py
COPY apps/api/app ./apps/api/app
ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/apps/api:/app/libs \
    PLAYWRIGHT_BROWSERS_PATH=/opt/browsers \
    BROWSER_HOST_BIND_ADDRESS=0.0.0.0 \
    BROWSER_ENGINE=chromium \
    LOG_FORMAT=json \
    LOG_COLORIZE=false
# Importing the host here fails the build when the dependency group misses a package.
RUN python -m compileall -q -j 0 ./apps/api/app ./libs/shared \
    && python -c "import app.browser_host.server" \
    && adduser --disabled-password --gecos '' appuser
WORKDIR /app/apps/api
USER appuser
EXPOSE 8930
CMD ["python", "-m", "app.browser_host"]

# ---- The default target: the API image, without Fortress ----
# Last, so a plain `docker build` (nx docker:build, compose, the self-host build)
# builds the API image.
FROM runtime AS api
