# effect-ui-migration

Outcome: One draft PR moves GAIA's web UI to Effect UI with a repeatable visual + Playwright + Story/Scene gate. 79 routes are pixel-verified; the other 8 are non-page contracts (redirects, 404s, Electron-only).
Status: in-progress (branch-complete, verification blocked on fixtures for the rest)
Branch: feat/effect-ui-migration
Worktree: /Users/aryan/Projects/worktrees.noindex/gaia/feat-effect-ui-migration
Ports: web=3740 api=8740
PR: https://github.com/theexperiencecompany/gaia/pull/2002

Proof: .context/proofs/effect-ui-visual/*-{react,effect,diff}.png
- Main visual gate: 79 routes, desktop 1440x900 + mobile 390x844.
- Auth/onboarding fixture: 10/10; mail/payment/profile/settings fixtures: 22/22; chat: 10/10; SSR: 13/13.
- E2E: 65/65 passed (`apps/web/e2e/effect-ui`, 4 workers).
- Story/Scene: 374/374 across 38 files.
- Typecheck: package + full web app.
- Score: 79/87 verified (90.8%), 80 Effect branches, zero React imports under packages/effect-ui/src; 8 non-page contracts documented.
- Dependency gate: manypkg + syncpack pass.
- Host: apps/web-effect builds (Vite 7 client-only); Next SSR cutover is parked.

## Done and proven
- Effect UI package + Next bridge; lazy route chunks; dev-only `?effect=1` gate.
- 79 routes verified, all real browser pages; the remaining 8 are N/A contracts.
- Verified: todos (+today/upcoming/priority/label/completed/project), notifications, pins, settings
  (account/preferences/usage/linked accounts), integrations, workflows, about,
  features, blog, privacy, terms, faq, manifesto, thanks, compare/alternatives/
  personas/marketplace/use-cases hubs and details, learn/automate pages, long-tail
  AI pages, auth link/approve utilities, contact, file-icons, blog detail, pricing,
  feature detail (email), download/cli/bots/brand.
- One-command gate: `pnpm --filter gaia verify:effect-ui`.
- Route manifest 87 pages / 81 runnable / 6 explicit skips; `--check` freshness gate.
- CI: typecheck, tests, host build, manifest freshness, score; manual e2e + visual.

## Doing
- Non-page contracts: `/desktop-popup`, `/desktop-popup/feed`, `/wake-listener`,
  `/calendar` (404), `/setup` (404), `/settings` (redirect), `/redirect` (redirect),
  `/workflows/[id]` (redirect to list modal). Covered by `na.spec.ts`.
- The main visual gate covers static/marketing/app pages; auth, mail/payment/profile/
  settings fixtures and chat have their own measured harnesses.
- Host cutover: replace the Next bridge with Vite SSR (`HtmlServerVite`) and port the
  shell/auth/i18n. `HtmlServerVite` requires Vite 8; the repo pins Vite 7. SSR inside
  Next is proven for `/todos` and is the recommended next host step.

## Blocked
- Effect UI is public preview / not npm; snapshot pinned at 82a1750.
- Chat OpenUI transcript, tool cards, attachments, voice, artifacts are React-only.
- Mail needs a Gmail fixture; onboarding needs an unseeded user; signed-in
  login/signup/desktop-login need a stack without dev auth bypass.
- Workflows detail has no React detail route (it redirects to the list modal).
- Settings members/voice/experimental need role/data fixtures; voice flags differ.
- Usage charts are rebuilt; hover/tooltips and the token rotation are not ported.
- i18n and marketing SSR/SEO remain; marketing previews are client-only.
- `apps/web-effect` is client-only because Vite 8 conflicts with the repo's Vite 7.

## Parked
- Migrating the Next shell itself; all routes still render the React shell/nav/footer.
- Deleting the React branch for each route (only after the host cutover).
