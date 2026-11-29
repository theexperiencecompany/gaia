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

Current verified: 64 of 87 routes (73.6%). 77 routes have an Effect branch; the
remaining previews are app/auth/chat/mail/onboarding routes that need a fixture,
a non-bypass auth stack, or an OpenUI renderer. `apps/web/scripts/effect-ui/verified-routes.json`
is the source of truth; a branch that is not listed is a preview, not a migration.

The full gate is `pnpm --filter gaia verify:effect-ui` against a live dev stack.
It runs package typecheck/tests, web typecheck, manifest freshness, score, desktop +
mobile visual parity, and the Playwright/axe suite.
