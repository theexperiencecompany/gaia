# @heygaia/web-effect

The standalone Vite host for the Effect UI migration. It mounts the same
`packages/effect-ui` pages the Next bridge uses, so the eventual cutover is a
host swap, not a second port.

## Run

```bash
cd apps/web-effect
VITE_API_PROXY=http://localhost:8740 pnpm dev
# http://localhost:5173/todos
```

`VITE_API_BASE_URL` defaults to `/api/v1` and the dev/preview server proxies it
to `VITE_API_PROXY` (default `http://localhost:8000`). A deployed host must
serve the same `/api/v1` proxy or set `VITE_API_BASE_URL`.

## Build

```bash
pnpm --filter @heygaia/web-effect build
```

## Limits

- Client-only today. `HtmlServerVite` requires Vite 8; the monorepo pins Vite 7,
  so SSR is parked until that dependency decision is made.
- The GAIA shell, auth, i18n, and marketing pages are not ported. This host has
  one route (`/todos`), the migrated page, and a minimal brand header.
- The API layer is the same `ApiLive` the Next bridge uses; cookies/proxy are
  the host's responsibility.
