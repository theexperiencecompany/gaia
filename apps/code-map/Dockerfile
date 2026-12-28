# syntax=docker/dockerfile:1
# gaia-code-map: GAIA's own source at one release, with CodeGraph's index of it, answering questions over
# HTTP. Built from the repo root; the image is read-only and holds only what the public repo holds.
# .node-version is the one declaration; tools/lints/check_tool_pins.py fails when this disagrees.
ARG NODE_VERSION=24.22.1
FROM node:${NODE_VERSION}-bookworm-slim
ENV CODEGRAPH_TELEMETRY=0 NODE_ENV=production
WORKDIR /code
RUN npm install --global --ignore-scripts --no-audit --no-fund @colbymchenry/codegraph@1.6.7 && npm cache clean --force
# What decides how GAIA behaves: the API, the web app, the bots and what they share.
COPY apps/api/app apps/api/app
COPY apps/web/src apps/web/src
COPY apps/bots apps/bots
COPY libs/shared libs/shared
# A question the index cannot answer fails the build, not the first user who asks.
RUN codegraph init . && codegraph explore --max-files 1 -- reminder_scheduler | grep -q reminder \
  && chown -R node:node .codegraph
COPY apps/code-map/server.mjs /srv/server.mjs
ARG GIT_COMMIT_SHA=unreleased
ENV RELEASE=$GIT_COMMIT_SHA
USER node
EXPOSE 8940
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["node", "-e", "fetch('http://127.0.0.1:8940/health').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
CMD ["node", "/srv/server.mjs"]
