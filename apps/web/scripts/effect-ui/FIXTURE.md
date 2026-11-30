# Signed-out auth fixture

`/login`, `/signup`, `/desktop-login`, `/onboarding` and `/profile/[id]` cannot be
verified on the normal dev stack. The API authenticates every request as
`DEV_AUTH_BYPASS_EMAIL`, and the hosted web build always resolves the WorkOS
redirect, so the React pages never paint the states a real visitor sees:

- `/login` and `/signup` redirect to WorkOS instead of painting a form.
- `/onboarding` sees an onboarded user and the guard replaces the route with `/c`.
- `/profile/<id>` needs a public card, and the bypass user has none.

This fixture is the second pair the routes need: a deterministic API that answers
like a self-host instance (`AUTH_MODE=local`) with **no real session**, plus a
second Next dev server built with `NEXT_PUBLIC_GAIA_SELFHOST=true`. The main
stack keeps running; nothing is shared except the repo.

## Run it

```bash
cd apps/web

# Start: fixture API on 9740, self-host web on 4740, own dist dir.
bash scripts/effect-ui/fixture-stack.sh --detach

# Screenshot + diff (writes .context/proofs/effect-ui-auth/*)
node scripts/effect-ui/verify-auth-fixture.mjs

# Drive the wired login/signup forms against the fixture API (22 checks)
node scripts/effect-ui/verify-auth-flow.mjs

# Stop
bash scripts/effect-ui/fixture-stack.sh --stop
```

Ports, identity and auth mode are overridable:

| Variable | Default | Meaning |
|---|---|---|
| `FIXTURE_WEB_PORT` | `4740` | Second web dev server |
| `FIXTURE_API_PORT` | `9740` | Fixture API |
| `FIXTURE_IDENTITY` | `unseeded` | `unseeded` or `signed_out` |
| `FIXTURE_AUTH_MODE` | `local` | `local` paints the auth forms; `workos` paints the hosted desktop-login tree |

Logs: `.context/fixture-stack/{api,web}.log`.

The two processes:

- `scripts/effect-ui/fixture-api.mjs` — a plain `node:http` server. It answers
  `/setup/status` (`auth_mode=local`, admin exists, registration open),
  `/user/me`, `/user/holo-card/<id>`, `/ping`, and the shell's empty list reads.
  The two local-auth writes are real enough to drive the forms: `POST
  /auth/login` accepts exactly `fixture@gaia.local` / `fixture-password`, and
  `POST /auth/signup` answers `registration_closed` for `@closed.test` and
  `invite_invalid` for `invite: "expired"`. A success sets one fixed
  `gaia_session` cookie; `/user/me` then answers even in the `signed_out`
  identity, which is how the verifier proves the cookie is the session. Any
  other route is 404 while signed in (so the React 401 interceptor never opens
  the login modal over the page) and 401 while signed out. One token stays
  fixed: the card id `0effec7a0000000000000001`, user id
  `0effec7a00000000000000a1`.
- `pnpm exec next dev --port 4740` with `NEXT_DIST_DIR=.next-effect-fixture`,
  `NEXT_PUBLIC_GAIA_SELFHOST=true`, `TZ=UTC`, and
  `NEXT_PUBLIC_API_BASE_URL=http://localhost:9740/api/v1/`. The dedicated dist
  dir is what lets a second dev server run beside a human's `mise dev`; `TZ=UTC`
  makes SSR's `getTimeOfDay()` pick the same wallpaper the UTC-pinned browser
  does. Restart the web process after editing `packages/effect-ui`: Turbopack's
  HMR can leave two `effect` module instances and the auth chunks then throw
  `Class extends value ... is not a constructor`.

## Route table

Both captures use one Playwright context at the same viewport. The React and
Effect URLs are the same page with `?effect=1`.

| Route | React | Effect | Selector | `waitFor` | Fixture state |
|---|---|---|---|---|---|
| Login | `/login` | `/login?effect=1` | `div.relative.z-10.w-full.max-w-md` | `input[autocomplete="email"]` | unseeded (no redirect on auth pages) |
| Signup | `/signup` | `/signup?effect=1` | `div.relative.z-10.w-full.max-w-md` | `input[autocomplete="email"]` | member signup (`has_admin_account`, open policy) |
| Desktop login | `/desktop-login?server=choose` | `/desktop-login?server=choose&effect=1` | `div.flex.min-h-screen.w-full.items-center.justify-center.bg-black` | `text=Welcome to GAIA Desktop` | Electron init script |
| Onboarding | `/onboarding` | `/onboarding?effect=1` | `#main-content` | `text=So, what do you do for work?` | unseeded user + intro-seen init script |
| Profile | `/profile/0effec7a0000000000000001` | `...?effect=1` | `div.flex.min-h-screen.flex-col.items-center.justify-center.bg-black` | `text=Quietly relentless.` | fixture card |

Before any page script:

```js
// Onboarding: skip the typed intro so the questions stage is the settled frame.
localStorage.setItem("gaia.onboarding.introSeen.0effec7a00000000000000a1", "1");

// Desktop login: keep React's resting screen. Without this the React page
// replaces itself with /login after one second outside Electron.
window.api = {
  isElectron: true,
  getPlatform: async () => "darwin",
  getVersion: async () => "0.0.0",
  signalReady() {},
  openExternal() {},
  onAuthRedirecting: () => () => {},
  getDesktopSettings: async () => ({ settings: { selfHostOrigin: null } }),
};
```

After load: hide `nextjs-portal` and `[id^='agentation']` (the Next dev overlay
and the annotation widget are not product UI), settle entrance animations, and
pin infinite ones to their first frame. The verifier does all of this; reuse it
as the reference when adding these routes to a shared manifest.

The two normalizations a shared `capture()` must add for these routes:

```js
// Entrance transitions settle; loops pin to the frame the port paints.
for (const animation of document.getAnimations()) {
  try {
    if (animation.effect?.getTiming().iterations === Infinity) {
      animation.pause();
      animation.currentTime = 0;
    } else {
      animation.finish();
    }
  } catch {
    animation.pause();
    animation.currentTime = 0;
  }
}
```

```js
// The holo card's sparkles are an animated GIF; serve its first frame so the
// two trees cannot land on different playback frames.
const frame = await sharp(await (await fetch(GIF_URL)).arrayBuffer(), {
  animated: false,
}).png().toBuffer();
await page.route("**/sparkles.gif", (route) =>
  route.fulfill({ status: 200, contentType: "image/png", body: frame }),
);
```

A shared manifest also needs a per-route `baseUrl` (`http://localhost:4740` for
these five) and the `maxDiffRatio` values in the table below.

## Identity

`unseeded` is the default because it is the only identity that satisfies all
five routes at once: the auth pages paint their forms, `/onboarding` sees a user
with an absent onboarding subdocument (so the guard lets it stay), and profile is
public. The real API in `AUTH_MODE=local` forces `onboarding.completed=true`
because self-host has no hosted pipeline, so this identity deliberately
simulates the hosted unseeded state on the same web build.

`FIXTURE_IDENTITY=signed_out` returns 401 from `/user/me` for the true
logged-out API state. The auth pages render identically; `/onboarding` then paints
its unauthenticated gate instead of the wizard.

## Wired auth flow

`verify-auth-flow.mjs` drives the Effect pages the way a visitor does. It
asserts the request the page sends, the session cookie, the redirect, and every
failure the page can paint:

- Login: `POST /api/v1/auth/login` with `{email, password}`, the
  `gaia_session` cookie, and a full navigation to `/c`; a 401 paints "Invalid
  email or password." and re-enables the form; Enter submits; the reveal toggle
  swaps the input type; a fast double click sends one request.
- Signup: `POST /api/v1/auth/signup` with the trimmed name and email and the
  `?invite=` token; a member lands on `/c`; a short password paints "Password
  must be at least 8 characters." and sends nothing; `invite_invalid` and
  `registration_closed` paint their own messages, the latter replacing the form
  with the notice while the route's heading stays.
- The reset-help modal opens, copies the command to the clipboard, and closes on
  Escape and on the backdrop.

The redirect is observed by fulfilling the `/c` document request with a marker
page, so the check does not depend on the app shell. A `first_account` signup
goes to `/setup`; that path is covered by the package story test because the
fixture always has an admin.

## Verified result

`node scripts/effect-ui/verify-auth-fixture.mjs` at 1440x900 and 390x844,
differing-pixel ratio (channel sum > 24) over the clipped content region:

| Route | Desktop | Mobile | Limit | Cause of residual |
|---|---|---|---|---|
| login | 0.364% | 0.585% | 0.6% | Wordmark: `next/image`'s 128x37 resample vs the source file |
| signup | 0.359% | 0.583% | 0.6% | same |
| desktop-login | 0.443% | 0.345% | 0.5% | Dock banner: `next/image` resample vs the source file |
| onboarding | 0.024% | 0.000% | 0.2% | animation tail (none on mobile) |
| profile | 0.000% | 0.000% | 0.2% | none |

All layouts are aligned; the auth limits cover image resampling only. The port
cannot reproduce the optimizer's bytes without a host-specific `/_next/image`
URL, which `packages/effect-ui` deliberately avoids (it also runs under Vite).

Two real parity gaps were found and fixed while establishing this:

- **Onboarding chips** were 4px narrow each because HeroUI pads a chip label
  (`pl-1`) when the chip carries a start icon. `OnboardingPage.ts` now carries
  that class; the right-aligned rows land where React's do.
- **Auth wordmark** made the glass card 0.31px taller than React's at 1x, which
  shifted every row under it. `authShell.ts` pins the optimizer's 1x box
  (`calc(120px * 37 / 128)`) instead of the source file's ratio.

## Limits

- The fixture API is a stand-in, not the real backend. It mirrors the exact
  response shapes the five pages read, and `apps/web/src/__tests__/effect-ui-fixture-api.test.ts`
  pins that contract. Swapping in a real `AUTH_MODE=local` API would also work;
  it would need a seeded public card and would force `onboarding.completed=true`,
  which breaks the onboarding capture.
- `/desktop-login` verifies the settled resting screen with `?server=choose`,
  not the 1s non-Electron redirect or the OAuth panel.
- The holographic card's 12s sweep, sparkles and spinners are non-deterministic
  by design; both captures pin them to their first frame. The sparkles GIF is
  served as its first frame to both trees for the same reason.
- The time-of-day wallpaper is read from the clock in both trees. The web
  process runs with `TZ=UTC` and the capture context pins
  `timezoneId: "UTC"`, so SSR and the browser agree. Run the captures seconds
  apart, not across a 6:00/12:00/18:00/21:00 boundary; the verifier captures
  React then Effect back to back.
