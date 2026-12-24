# GAIA Mobile

The rebuilt GAIA iOS app: a clean Expo SDK 57 (React Native 0.86) client focused on chat. Liquid Glass composer and chrome (`expo-glass-effect`), a native SwiftUI chat-history sidebar (`@expo/ui`), the exact GAIA icon set, and all existing tool cards, streaming over the shared conversation runtime.

## What is where

- `src/app/` — expo-router routes: `index` (chat), `login`, `auth/scan` (in-app QR scanner opened from the login screen's "Sign in from your computer" card), `auth/qr` (QR deep-link claim), `auth/callback` (OAuth token callback).
- `src/features/auth/` — session store + Google/QR login.
- `src/features/chat/` — chat API, live store wired to `@gaia/shared/conversation` (`createLiveConversationStore` + `createConversationFollower`), row models, and components (`ChatScreen`, `ChatThread`, `ChatSidebar`, `ChatHeader`, `Composer`, `AiMessage`, `UserBubble`, `TimelineSteps`, ...).
- `src/features/chat/tool-cards/` — the ported GAIA tool-card registry (`renderers.tsx`) and cards, driven by the server's `ToolTimeline` cards.
- `src/features/chat/components/code-block/` — syntax-highlighted code blocks.
- `src/components/icons/` — all GAIA icons generated from `libs/shared/ts/src/icons/icon-paths.generated.json` (the same icon names and paths as web/mobile).
- `src/components/ui/` — markdown renderer/parser, `native-kit` primitives used by ported cards, bottom-sheet compat.
- `src/ui/` — theme, aurora background, Liquid Glass surface, haptics, glass icon button.

## Auth

- **Apple or Google (cloud account)**: `GET {origin}/api/v1/oauth/login/{apple,google}/mobile?redirect_uri=gaiamobile://auth/callback` → WorkOS → `gaiamobile://auth/callback?token=...`; the token is kept in SecureStore and sent as `Authorization: Bearer`. The default origin is `https://api.heygaia.io` (override with `EXPO_PUBLIC_API_URL`).
- **QR (local-first)**: web Settings → Link mobile (`POST /api/v1/mobile-auth/qr`) shows a QR inline pointing at `{web}/connect-phone?code=...&api={apiOrigin}`. The app claims it (also recording its device in `mobile_devices`), and Settings lists it under **Linked devices** (`GET /api/v1/mobile-auth/devices`) with **Link another device** to show the QR again. Scanning with the iPhone Camera opens that page, which opens `gaiamobile://auth/qr?code=...&api=...`; the app claims it once (`POST /api/v1/mobile-auth/qr/claim`, Redis, 120s TTL, GETDEL). The claim returns the phone's own bearer token (`gmd_...`), which unlinking revokes. The deep link also switches the app's API origin, so a local QR signs into the local stack.
- Bundle id `io.heygaia.gaiamobile`; scheme `gaiamobile` (production cloud accepts only `gaiamobile://auth/callback`).

## Test people (GAIA Dev only)

One tap signs in as a made-up person on a test server, with no password and no browser: **New person** (starts onboarding), **Paying**, **Plan ended**, **Paid on another account**. "Start over" deletes that person and makes them new. The list is under the sign-in buttons and in the account menu; a line under the status bar says which server the app is on. Real sign-in still talks to live GAIA.

As a test person, Subscribe opens a pretend App Store marked TEST STORE: Pay, Declined, Needs approval, Paid but GAIA unreachable, Cancel. What it sells is signed by the test server and goes through the real purchase desk and the real billing code.

1. On a Linux machine of the tailnet: `scripts/dev/phone-test-server.sh up`. It keeps running, on the scripted model, with its own database.
2. Put the address it prints in `apps/mobile/.env.local` as `EXPO_PUBLIC_TEST_SERVER_URL`, and restart Metro with `--clear`.

Without the address, or in a release build, none of it exists. The server half is the dev router and `APPLE_LOCAL_STORE_KEY`, which production has no route for and refuses to start with.

`GAIA_API_ORIGIN=http://localhost:<port> pnpm test:server test/server/test-people` buys through the real screens against such a server.

## Build (local Xcode, no EAS)

Apple team `7N4H4A28DG`. `ios/` is generated and gitignored.

```bash
pnpm install --prefer-offline
cd apps/mobile
pnpm exec expo prebuild --platform ios      # once; app.json enables ios.enableSceneSupport for Xcode 27
scripts/build-ios.sh sim                    # Release simulator .app (ad-hoc signed with keychain entitlements)
scripts/build-ios.sh device                 # Release device .app signed with team 7N4H4A28DG
```

`expo-build-properties` with `ios.enableSceneSupport: true` is required on SDK 57 + Xcode 27: it makes `AppDelegate` conform to `ExpoReactNativeFactoryProvider` and adds the `UIApplicationSceneManifest` (`EXExpoAppSceneDelegate`). Without it the app is terminated at launch on iOS 27.

The simulator build passes `CODE_SIGN_ENTITLEMENTS=ios/sim.entitlements` (ad-hoc keychain group) so `expo-secure-store` can write the session in the simulator. On a real device the normal development provisioning profile provides keychain access.

## E2E (e2e.com mobile engine)

Prereqs: local GAIA sim stack up on this worktree (`mise infisical -- dev --sim` → API `8120`, web `3120`), iOS 27.3 simulator runtime installed, app built with `scripts/build-ios.sh sim`.

```bash
# Mobile suite on the booted iPhone 17 simulator (installs the app itself)
pnpm exec e2e run --config e2e.mobile.config.ts

# Single test
pnpm exec e2e run --config e2e.mobile.config.ts tests/mobile/chat-send.e2e.ts --retries 0

# Web connect-phone flow (runs under the root web config)
pnpm exec e2e run tests/mobile-connect.e2e.ts --retries 0
```

- `e2e.mobile.config.ts` targets `@e2e-dev/mobile` (`mobile({ platform: "ios", device: "iPhone 17" })`) with `bundleId: "io.heygaia.gaiamobile"` and `appPath` to the simulator build. `tests/mobile/support/fixtures.ts` installs the app once per worker and mints a fresh dev user + seeded conversation per test via `/api/v1/dev/*`, deleting it afterwards.
- `tests/mobile/login.e2e.ts` — fresh install shows the Google button and QR hint.
- `tests/mobile/qr-login.e2e.ts` — scanning a fresh QR claims it, lands on the new-chat screen, opens the native sidebar, lists and opens the seeded chat; an unknown code explains the failure and returns to login.
- `tests/mobile/chat-send.e2e.ts` — QR sign-in, send a scripted message (`[[tool:create_todo ...]] [[say:...]]`), streamed reply, ported Todo tool card, drawer open/close, history still lists the account's chats.
- Locators only: these tests make zero model calls. When iOS shows the "Open in “Gaia”?" prompt after `device.openLink`, the tests accept it if it appears.

## Stim (local build + device runner)

[Stim](https://stim.appandflow.com) (`npm install --global stim`, Node ≥ 22.12) builds the app, boots its own simulator and runs either the app or the e2e suite without touching the existing simulator or `scripts/build-ios.sh` output. State lives in `~/.stim`.

```bash
cd apps/mobile
stim doctor                                  # environment check (read-only)
stim ios                                     # build or restore from cache, boot owned sim, launch
stim stop                                    # stop its dev server and owned simulator

# Full e2e on Stim's clean owned simulator (from the repo root):
stim ci build --platform ios --project apps/mobile
stim ci run --platform ios --project apps/mobile \
  --artifacts "$PWD/.context/tmp/stim-ci-results" --timeout 1800 \
  -- "$PWD/apps/mobile/scripts/stim-ci-e2e.sh"
```

- Install Stim under the repo's pinned Node when `stim` reports "No version is set for shim": `cd apps/mobile && mise exec -- npm install --global stim`.
- `stim ios` runs `expo prebuild` clean when `ios/` is not from Stim's fingerprint, which removes `ios/build*` and `ios/sim.entitlements`; re-run `scripts/build-ios.sh sim|device` to recreate them.
- If Stim prints "pnpm-lock.yaml changed after the last install; the build will be installed but not cached", run `pnpm install --frozen-lockfile --prefer-offline` once, then `stim ios` again.

## Handoff

1. Keep the local stack running: `mise infisical -- dev --sim` from the worktree (stub `9917`, API `8120`, web `3120`). `.env.worktree` sets `API_BIND_HOST=0.0.0.0` for slot 12 so the API listens on the LAN (`*:8120`) for the phone and survives `mise run sim:down` / `mise dev --sim`; `mise run wt:env` regenerates that file and drops the line, so re-add it if you rerun it.
2. `apps/web/.env.local` points QR links at the Mac's LAN address (`NEXT_PUBLIC_MOBILE_CONNECT_BASE_URL=http://192.168.100.14:3120`, `NEXT_PUBLIC_MOBILE_API_ORIGIN=http://192.168.100.14:8120`). If the Mac's IP changes, update it; Next dev reloads it automatically.
3. Connect and unlock the iPhone (same Wi-Fi), trust the Mac, then:
   ```bash
   xcrun devicectl device install app --device 00008150-001A5CE60280201C \
     apps/mobile/ios/build-device/Build/Products/Release-iphoneos/Gaia.app
   ```
   (Or open the `.app` through Xcode's Devices window.) The build is signed with the wildcard team profile that already includes this iPhone.
4. On the phone, open Gaia:
   - **QR (local stack)**: open `http://localhost:3120/settings/mobile` on the Mac (or tap the QR card in the app's login screen to open the in-app scanner) → scan the QR with the iPhone Camera → tap **Open in Gaia** (and **Open** if iOS asks). The QR refreshes itself when it expires or with **New code**. You land signed in as the local dev user with the seeded chats.
   - **Google (cloud account)**: tap **Continue with Google** → sign in to `api.heygaia.io` (WorkOS) → redirected back via `gaiamobile://auth/callback?token=...`.
5. Try a new chat: tap the compose button (or pick **New chat** in the drawer), type, send, open the drawer to switch chats, sign out from the drawer footer.

## Not included yet

- File attachments, voice recording/playback, push notifications, slash commands, and model/tool pickers were intentionally left out of this chat-only rebuild.
- Server `:::openui` blocks render as a small "available on web" placeholder; no OpenUI runtime is bundled.
- Integration/notification tool-card actions work against the local API; OAuth connect opens the API login URL.
