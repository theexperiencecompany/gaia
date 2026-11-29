# Effect UI quality scorecard

This is the working scorecard from the independent architecture, code-quality,
and design audits. It is deliberately stricter than the route score: a route
can be pixel-verified while a control is still painted or a page is still
client-only.

## Current scores

| Area | Score | Main reason |
|---|---:|---|
| State correctness | 8.5 / 10 | Typed models/messages/queries/commands; no hooks; exhaustive update. |
| Testability | 7.5 / 10 | 374 fast tests, but no shared harness and some class-string assertions. |
| Type safety | 8.5 / 10 | Zero `any`/ts-ignore; two casts at the Next seam. |
| File hierarchy | 7 / 10 | `pages/<feature>/<Name>Page.ts` is consistent; 8 files exceed 1,200 lines and `pages/app` is a junk drawer. |
| Duplication | 4 / 10 | 5.33% changed-line duplication (3% limit); 48.5% of marketing prose is copied from React; 69 adapters/23 branch files. |
| Design consistency | 7 / 10 | Static parity is excellent; state/motion/tablet/i18n and color-contrast are not verified. |
| Architecture fit | 6 / 10 | Strong for data screens, weak for SEO/marketing/rich media; two renderers and two caches. |
| Migration strategy | 5 / 10 | Incremental and reversible, but client-only branch, no deletion, and the core app routes are last. |
| SSR / SEO | 4 / 10 | 68 `ssr:false` mounts; marketing HTML is blank until JS. |
| Functionality | 4 / 10 | Many verified pages still have painted controls (pricing checkout, auth, contact Turnstile, downloads, settings actions). |
| Accessibility | 5 / 10 | Effect roots are mostly axe-clean; shell violations and color contrast are excluded. |
| Observability / errors | 2 / 10 | No Effect root error boundary, no retry/401/timeout contract, no analytics in ports. |
| Tech-choice confidence | 3 / 10 | `@effect/ui@0.0.0` snapshot, no npm/release, no charts/i18n/OpenUI/image stack. |

**Overall production architecture: 4 / 10. Migration scaffold: 7 / 10.**
The individual ports are often 8/10 craft; the system around them is not.

## P0 before calling a route migrated

1. A route is not migrated while core controls are painted-only. Add functional
   Playwright coverage for each verified route's primary interaction.
2. Marketing pages need server HTML. Use `HtmlServer.renderToHtml` +
   `HtmlHydrate` inside Next first; `HtmlServerVite`/Vite 8 is not required for
   the SSR spike.
3. `?effect=1` must not force dynamic rendering in production builds. Move the
   preview gate to middleware or a preview build.
4. The gate must assert the Effect root mounted and must not rewrite row
   geometry. `verified-routes.json` must be written by the runtime gate, not by
   hand.
5. One API/session contract: headers (`x-timezone`, desktop, request-origin),
   timeout, abort, 401, retry, structured errors, one `/user/me` query.
6. Fix the `/todos` header count/data-plane split (the shell reads React Query,
   the page reads Effect Query).
7. Pin or vendor `@effect/ui`; record an upgrade contract and kill criteria.

## P1

- Split files over 1,200 lines (onboarding, dashboard, home, usage,
  marketplace detail, home demos, marketplace, mail).
- One adapter/branch factory and one route inventory; remove 69 near-identical
  adapters and 1,112-line marketing branch.
- One icon generator and one `Glyph` type; remove 470 inline paths and 968 KB
  of duplicated icon data.
- Type `EffectRoot` without casts; add a root error boundary and telemetry.
- Move shared pricing/date/URL-safety/SSE logic into `libs/shared` and import
  from both runtimes.
- Use `@effect/ui-kit` or remove it; do not hand-build accessible controls.
- Add color contrast to axe and fix one token/recipe source.
- Add locale-aware links and run the gate in a non-English locale.

## Current verified-route policy

A route in `apps/web/scripts/effect-ui/verified-routes.json` means:

- desktop + mobile content-region pixel diff is under the route threshold;
- Playwright renders the Effect root and axe (minus the documented contrast
  baseline) passes;
- Story/Scene tests cover the query/model.

It does **not** yet mean every button is wired, the page is server-rendered, or
the route works on a locale other than English. The route report and PR body say
this explicitly.

## 10/10 exit criteria

- One host, one runtime for each route, one query cache.
- SSR HTML contains the page content; zero hydration warnings; SEO/head parity.
- No painted-only controls on verified routes; interaction E2E per route.
- `pnpm quality:all` green, including file sizes, duplication, doc comments,
  types-location, circular imports.
- `@effect/ui` released/pinned with an upgrade contract, or a documented fork.
- The React twin is deleted in the same PR that verifies a route.
- A kill criterion is written and measured, not inferred from sunk cost.
