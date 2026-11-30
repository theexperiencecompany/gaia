# Effect UI scripts

## Demo data

`seed-demo.mjs` fills every data-backed app route for a dev user.

```bash
cd apps/web
API_PORT=8740 DEV_USER=effect-ui@gaia.local \
  node scripts/effect-ui/seed-demo.mjs
```

It creates, through the public API and the dev-only seed hooks:

- 2 projects with stable names and ids
- 14 todos covering every priority, label, due, completed, tracked, subtask,
  link, and workflow-linked state
- 2 workflows, one active and one waiting on integrations
- 3 conversations with messages, stars, and pinned messages
- 6 delivered notifications, one of them read
- a public holo card at `/profile/<user id>`

The seed is idempotent. A rerun replaces only rows it owns: projects by
canonical name, workflows by canonical title, conversations by the
`demo-seed-<user id>-` id prefix, todos by the `demo-seed` references marker,
and notifications by `original_request.metadata.demo_seed_key`. Other rows are
left alone.

`--json` prints the summary, and the summary is also written to
`.context/effect-ui-demo.json` with the concrete project, workflow,
conversation, and profile routes.

## Manifest

`demo-data.mjs` is the single source for the fixtures. Import it in a harness:

```js
import { demoManifest, demoCoverage, DEMO_ROUTES } from "./demo-data.mjs";
import { seedDemo } from "./seed-demo.mjs";

const summary = await seedDemo({ apiBaseUrl, email, writeSummary: false });
const manifest = demoManifest();
const coverage = demoCoverage(manifest);
```

`demoCoverage` returns the rows each route needs, so a harness can assert that
`DEMO_ROUTES` still has data instead of hard-coding titles.

## Todos route parity

`verify-todos-routes.mjs` seeds the demo user, then compares the shell header
and the content region of the React and Effect branches at desktop and mobile
widths for `/todos/completed` and `/todos/project/[id]`.

```bash
cd apps/web
WEB_PORT=3740 API_PORT=8740 DEV_USER=effect-ui@gaia.local \
  node scripts/effect-ui/verify-todos-routes.mjs
```

Proofs land in `.context/proofs/effect-ui-todos/`. The header must match pixel
for pixel; the content region allows 0.2% for font antialiasing and scrollbars.

## Auth / onboarding fixture

The normal dev stack bypasses auth, so the signed-out and unseeded states need
a separate fixture pair. It does not change product code.

```bash
bash scripts/effect-ui/fixture-stack.sh          # web :4740, API :9740
node scripts/effect-ui/verify-auth-fixture.mjs   # screenshots + ratios
bash scripts/effect-ui/fixture-stack.sh --stop
```

`FIXTURE.md` lists the identity, selectors and thresholds. Proofs land in
`.context/proofs/effect-ui-auth/`.

## Screenshots

```bash
cd apps/web
SEED_DEMO=1 DEV_USER=effect-ui@gaia.local WEB_PORT=3740 API_PORT=8740 \
  node scripts/effect-ui/screenshot-gallery.mjs
```

This captures React and Effect at desktop and mobile for every runnable route
and writes `.context/screenshots/index.html` plus `contact-sheet.jpg`. Use
`SCREENSHOT_ROUTES=/todos,/dashboard` for a subset.

## SSR proof

`ssr-proof.mjs` renders `/todos` with the real server bridge, checks the first
response contains the rows and request cookie, hydrates with zero warnings, and
proves the list is not fetched twice. See `SSR.md`.

## Gate

```bash
pnpm --filter gaia verify:effect-ui
```

Runs package typecheck/tests, web typecheck, manifest freshness, score, desktop +
mobile parity, and Playwright/axe. Auth runs through the fixture command above.
