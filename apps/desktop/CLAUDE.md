# apps/desktop

Electron desktop wrapper for the GAIA web app. It loads GAIA Cloud (heygaia.io) or the user's self-hosted server in its windows and bundles no web build, only its own sign-in page. Built with electron-vite.

## Key Commands

```bash
# Dev (starts the web dev server + Electron in parallel)
nx dev desktop

# Build Electron main, preloads and the first-launch page
nx build desktop

# Package for distribution
nx dist:mac desktop
nx dist:win desktop
nx dist:linux desktop

# Lint
nx lint desktop

# Type check
nx type-check desktop
```

## Architecture

- `src/main/` — Electron main process only. No renderer code lives here.
  - `index.ts` — Entry point: startup sequence, single-instance lock, lifecycle
  - `ipc.ts` — All IPC handler registrations
  - `windows/` — BrowserWindow creation (main window, assistant popup, wake listener, sign-in)
  - `server-config.ts` — Origins: `getAppOrigin()` (self-host or Cloud), `getCloudOrigin()`; dev uses the local Next.js dev server
  - `updater.ts` — Background updates and the sidebar's "Restart to update" (electron-updater; Squirrel.Mac on macOS, which only installs builds signed by the same Developer ID)
  - `deep-link.ts`, `protocol.ts`, `resources.ts` — Single-responsibility modules
  - `server-address.ts`, `server-switch.ts` — Self-hosted server: validate an address, persist it as `selfHostOrigin` in desktop settings, relaunch. When set, every app route loads from that origin (its web app, its `gaia_session` cookie); GAIA Cloud only serves the server form
- `src/preload/` — Preload scripts (context bridge between main and renderer)
- `src/first-launch/` — GAIA's sign-in, the one page the app bundles: plain TypeScript with no React. The card itself is `libs/shared/ts/src/sign-in/`, which the web's `/login` shows too; this folder adds the opening's order of events and its sound. A Mac's first signed-out launch plays the opening over the whole screen; every later sign-in shows the same page in an ordinary window (`windows/sign-in.ts`). When the web app goes to `/desktop-login`, which is where every sign-out leads, this window takes the main window's place. It talks to main only through `src/first-launch-api.ts` (`window.firstLaunch`)
- The web app's `/desktop-login` shows the same shared card. It is for installs older than this page, for changing servers later (the tray's Change Server…, or a server that is down), and for when the bundled page fails
- All other UI is the `apps/web` Next.js app — do not add UI code here
- Two preloads must never import the same runtime module: a sandboxed preload can load only itself, and the build fails when they share one. That is why the opening's channels are not in `src/ipc-channels.ts`

**Startup order**: protocol registration → single-instance lock → IPC setup → main window shown at once (the web app paints into it), or the sign-in window for somebody signed out → background surfaces after `window-ready` IPC or a 10 s fallback.

**`gaia://` deep link** protocol is registered before `app.ready`. Deep links received before the window is ready are queued via `setPendingDeepLink`.

**Production vs dev**: In dev, Electron loads the local Next.js dev server. In production it loads heygaia.io; a failed main-frame load shows `resources/offline.html`, which retries when the network returns.

## Code Style

- Package manager: **pnpm** (never npm or yarn)
- Linter: **Biome** (`nx lint desktop` / `nx lint:fix desktop`) — not ESLint
- TypeScript strict mode; **never use `any`**
- All imports at the top of the file — no inline imports
- Before creating new types, check if they already exist in this file or `src/main/`
- Do not create test files unless explicitly asked
- `noConsole` rule is disabled in `biome.json` — console logs are allowed in the main process

## Gotchas

- Desktop-facing web features (`window.api` in `apps/web/src/lib/electron/api.ts`) ship with the web deploy, while the preload ships with a desktop release. Make new `window.api` methods optional and feature-detect them, since older installs load the newest web app
- Runtime deps are bundled by electron-vite (they are `devDependencies`); only native modules stay in `dependencies`. Use `import.meta.dirname`, not `__dirname` (the main bundle is ESM)
- macOS releases are Developer ID signed and notarized in `desktop-release.yml` (secrets `MAC_DEVELOPER_ID_P12_BASE64`, `MAC_DEVELOPER_ID_P12_PASSWORD`, `APPLE_API_KEY_P8`, `APPLE_API_KEY_ID`, `APPLE_API_ISSUER`); a missing secret fails the release. PR and local builds stay ad-hoc signed (`CSC_IDENTITY_AUTO_DISCOVERY=false`, `scripts/mac-sign.cjs`)
- The API origin is `https://api.heygaia.io` in a packaged build and `http://localhost:8000` in dev; `NEXT_PUBLIC_API_BASE_URL` in the main process environment overrides both (`api-origin.ts`)
- Path alias `@/*` maps to `./src/*`
- Output dirs: `out/` (electron-vite build), `release/<version>/` (electron-builder packages)
