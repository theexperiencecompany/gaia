# Effect UI migration program

The React app is the host until a route passes every gate. Each route gets an
`?effect=1` preview, not a parallel URL.

## Non-negotiables

- Copy GAIA's DOM and Tailwind classes. A new design is a failed port.
- One Effect UI root per route. Multiple roots duplicate the query cache.
- Page chrome may stay React; Effect UI owns the content until the host cutover.
- No React, HeroUI, Radix, or `next/*` imports under `packages/effect-ui/src`.
- No edits to `packages/effect-ui/src/index.ts`, `package.json`, `next.config.mjs`,
  `globals.css`, `EffectRoot.tsx`, or `Api.ts` from a route worker. Use subpath imports.
- `?effect=1` is gated by `EFFECT_UI_ENABLED`; the React fallback stays live.

## Route gate

1. Pixel diff against the React route: `<= 0.2%`, target `0.000%`.
2. Playwright route render + axe on the Effect root (color-contrast baseline allowed).
3. Story/Scene tests for the query and the main interaction.
4. Full web typecheck.
5. Delete the React branch only after 1–4 pass.

## Waves

| Wave | Routes | State |
|---|---|---|
| 0 | scaffold, todos | done |
| 1 | notifications, settings/account, pins | done |
| 2 | todos filters/meta, settings/preferences, integrations, workflows | done |
| 3 | mail, workflows detail, remaining settings, onboarding | previews built |
| 4 | chat, marketing/SEO, host cutover | chat + full marketing surface; client-only Vite host |

Current verified: **79 of 87 routes (90.8%)**; the other **8 are non-page
contracts** (three Electron-only windows, `/calendar` and `/setup` 404s,
`/settings` and `/redirect` redirects, and `/workflows/[id]`, which React
redirects to the list modal). `apps/web/scripts/effect-ui/verified-routes.json`
is the source of truth. Every browser page that renders UI is verified.

Proof beyond the main pixel gate:
- auth + onboarding: `node scripts/effect-ui/verify-auth-fixture.mjs` (10/10)
- mail, payment, profile, members/voice/experimental:
  `node scripts/effect-ui/visual-parity-fixtures.mjs` (22/22)
- chat landing + transcript: `node scripts/effect-ui/chat-parity.mjs` (10/10)
- todos completed/project: `node scripts/effect-ui/verify-todos-routes.mjs`
- SSR: `node scripts/effect-ui/ssr-proof.mjs` (13/13)

## Fixture parity

Six previews that the shared gate cannot reach are measured by a second,
fixture-driven harness. It does not touch `visual-parity.mjs` or
`verified-routes.json`; it writes its own proof set.

Run from `apps/web` against `mise dev --agent` on the worktree's ports:

```bash
WEB_PORT=3740 API_PORT=8740 node scripts/effect-ui/visual-parity-fixtures.mjs
```

`VISUAL_CASE=<case>` runs one case, `VISUAL_VIEWPORT=desktop|mobile` one
viewport, `PROOF_DIR` changes the output directory. Proofs default to
`.context/proofs/effect-ui-fixtures/<case>-<viewport>-{react,effect,diff}.png`.
Exit code 1 when a case exceeds its limit (default 0.2%, reader 0.3%).

Cases and their content selectors:

| Case | Fixture | Selector | States |
|---|---|---|---|
| `mail-list` | mocked Gmail, frozen clock | `div.h-screen.px-5 div.relative.h-full.w-full` | 20-email page, five day groups, unread/starred |
| `mail-selection` | same | same | first row selected, bulk toolbar |
| `mail-reader` | same | `[data-vaul-drawer]` | thread card, reply buttons, shadow-root body |
| `mail-pagination` | page 2 after `scrollTop = scrollHeight` | content root | 25 rows, `nextPageToken` exhausted |
| `payment-verifying` | mocked `/payments/verify-payment` held | full page | spinner frozen at frame 0 |
| `payment-success` | mocked user + active subscription | full page | welcome card + printed receipt |
| `payment-error` | same, five-minute retry budget accelerated 60x | full page | "Payment not completed" |
| `profile` | real Mongo card for `effect-ui-profile@gaia.local` | `div.flex.min-h-screen...bg-black` | HoloCard + share button |
| `settings-members` | mocked admin `/user/me` + `/members` | settings content column | registration toggle, invite, three people |
| `settings-voice` | mocked `/voice/voices`, flags blocked | same | six rows, starred/selected, multi-language chip |
| `settings-experimental` | mocked `/features` | same | on, off and unavailable switches |

Fixture notes:

- The Gmail mock serves `/gmail/messages` (two pages), `/gmail/thread/*`,
  `/gmail/message/*` and an empty importance-summaries payload. The clock is
  pinned to `2026-12-01T15:30:00Z` so `formatTime` and the day groups match.
- The profile card is seeded by `mongosh` into the worktree's Mongo; the seed
  tries the `gaia` and `GAIA` databases and updates whichever holds the minted
  user (`MONGODB_URI` overrides the default `mongodb://localhost:27017`). The
  card owner is a dedicated `effect-ui-profile@gaia.local` user so a concurrent
  e2e reset of `effect-ui@gaia.local` cannot delete it mid-capture.
- Every API origin is rewritten to `API_PORT`, because the Next dev server may
  have booted against another worktree's API or none at all.
- Shell chrome that varies by session is hidden in both captures: Next dev
  overlays, sileo toasts, the first-steps panel, the annotation toolbar, the
  animated GitHub star counter, and the sparkles GIF on the profile card.
- The payment error case divides page timers by 60 so the real retry policy
  (2.5s/4s/5.5s gaps over a five-minute budget) reaches its final frame.

Remaining gaps in the measured routes, all paint-only or React-only surface:

- Mail reader: the AI-analysis card (`useEmailSummary`), the TipTap reply
  composer, and HeroUI tooltips are not ported. The header and per-message
  Reply buttons are painted, as in React.
- Payment success: the receipt is rendered at its settled `complete` stage; the
  paper-feed animation, confetti burst, Dodo checkout retry, and the
  remembered-checkout preview plan are not ported. The receipt logo uses the raw
  asset, so its 20px resampling differs by 333 pixels (0.013% desktop, 0.041%
  mobile).
- Profile: the share button copies and toasts in React; this port paints it.
  `document.title` stays with Next's route metadata.
- Members: Remove has no confirmation dialog; the React dialog is still the only
  implementation. Invite creation/revocation and policy saves run end to end.
- Voices: the country/gender filters are native `<select>` overlays, so the
  opened list is the browser's picker rather than HeroUI's popover. The
  language tooltip and toast feedback stay React-only.

The full gate is `pnpm --filter gaia verify:effect-ui` against a live dev stack.
It runs package typecheck/tests, web typecheck, manifest freshness, score, desktop +
mobile visual parity, and the Playwright/axe suite.
