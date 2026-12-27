# syntax=docker/dockerfile:1
# Browser-facing API base baked into the bundle. Same-origin by default: the
# self-host proxy serves /api/v1 beside the app, so one image works on any
# hostname, IP or port with no runtime rewrite. Server-side code reaches the
# API through API_BASE_URL_INTERNAL instead.
ARG NEXT_PUBLIC_API_BASE_URL=/api/v1/

# Node version is declared once in .node-version. Docker cannot read a file in a
# FROM line, so this default mirrors it and tools/lints/check_tool_pins.py fails
# if the two disagree. Build scripts may override with --build-arg NODE_VERSION.
ARG NODE_VERSION=24.22.1

FROM node:${NODE_VERSION}-alpine AS base
# Pinned via corepack, same as apps/bots/Dockerfile. Unpinned `npm install -g
# pnpm` pulled pnpm 11 against this repo's pnpm@10 lockfile and the install
# died on native-binary identity verification (the never-run-unpinned lesson
# from .github/CLAUDE.md). Keep in sync with package.json `packageManager`.
RUN corepack enable && corepack prepare pnpm@10.17.1 --activate

# ===================================
# Stage 1: Builder
# Single pnpm install — no two-stage copy complexity.
# ===================================
FROM base AS builder
WORKDIR /app

ENV CI=true
ENV PNPM_HOME="/pnpm"
ENV PATH="$PNPM_HOME:$PATH"

# Copy all package manifests first for better cache signal.
# patches/ too: root package.json's pnpm.patchedDependencies references
# these files — install fails with ENOENT without them (proved in CI:
# "pnpm: ENOENT ... /app/patches/dmg-builder.patch").
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY patches ./patches/
COPY apps/web/package.json         ./apps/web/
COPY apps/desktop/package.json     ./apps/desktop/
COPY apps/mobile/package.json      ./apps/mobile/
COPY apps/bots/discord/package.json ./apps/bots/discord/
COPY apps/bots/slack/package.json  ./apps/bots/slack/
COPY apps/bots/telegram/package.json ./apps/bots/telegram/
COPY packages/cli/package.json     ./packages/cli/
COPY libs/shared/ts/package.json   ./libs/shared/ts/
COPY libs/artifacts/package.json   ./libs/artifacts/
COPY libs/wake-word/package.json   ./libs/wake-word/
COPY libs/mascot-player/package.json ./libs/mascot-player/

# Only what web needs: the whole workspace adds Electron, Expo and the bots' packages.
# Install BEFORE copying source. Consider the two layouts on a fresh
# GitHub-hosted runner:
#   old: COPY . . then install -> every commit re-ran the full install;
#   new: manifests then install -> the install RUN layer is served from the
#        registry layer cache (build-push-action cache-from type=registry,
#        ghcr gaia-web:buildcache) and only
#        re-runs when a manifest/lockfile changes.
# The store sits beside node_modules so pnpm hard-links each file instead of writing it
# twice; on a cache mount it cannot, and the install took 46-73 s, not 27-37 s.
RUN pnpm install --frozen-lockfile --store-dir /app/.pnpm-store --filter "{./apps/web}..." \
 && rm -rf /app/.pnpm-store

# Copy only the workspace packages and config apps/web builds from so edits to
# apps/api, apps/bots, scripts/ or docs/ never bust gaia-web's Docker build cache.
COPY tsconfig.base.json ./
COPY libs/shared ./libs/shared/
COPY libs/artifacts ./libs/artifacts/
COPY libs/wake-word ./libs/wake-word/
COPY libs/mascot-player ./libs/mascot-player/
COPY apps/web ./apps/web/

ARG NEXT_PUBLIC_API_BASE_URL
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
# This image is the self-host package: the flag is inlined at build time so
# server and browser agree with no runtime probe (see src/lib/selfhost.ts).
ENV NEXT_PUBLIC_GAIA_SELFHOST=true

WORKDIR /app/apps/web
# Bound the Node heap for the production build. Next.js fans static rendering
# out across every core, and on a 6-8 GB self-host box the combined heaps OOM
# mid-compile (measured: SIGKILL building gaia-web on a 6 GB host). The cap
# only forces earlier GC — output is identical, and big CI builders can raise
# it per build. Workers inherit NODE_OPTIONS, so one variable covers all.
ARG NEXT_BUILD_MAX_OLD_SPACE_MB=3072
ENV NODE_OPTIONS=--max-old-space-size=${NEXT_BUILD_MAX_OLD_SPACE_MB}
# Not `pnpm build`: its type check is a CI check, and says nothing about this image.
RUN pnpm run build:bundle

# ===================================
# Stage 2: Runner
# next.config.mjs has output: "standalone" which bundles all
# runtime deps into .next/standalone — no pnpm or node_modules
# needed in the final image.
# ===================================
FROM node:${NODE_VERSION}-alpine AS runner
WORKDIR /app

ENV NODE_ENV=production
ENV PORT=3000
# The standalone server binds to $HOSTNAME, which Docker sets to the container
# id — so localhost (the healthcheck) was refused. Listen on every interface.
ENV HOSTNAME=0.0.0.0
RUN addgroup --system --gid 1001 nodejs \
 && adduser --system --uid 1001 nextjs

COPY --from=builder --chown=nextjs:nodejs /app/apps/web/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/apps/web/.next/static     ./apps/web/.next/static
COPY --from=builder --chown=nextjs:nodejs /app/apps/web/public            ./apps/web/public

USER nextjs

EXPOSE 3000

CMD ["node", "apps/web/server.js"]
