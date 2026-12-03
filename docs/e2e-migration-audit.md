# E2E migration audit

Read-only audit of the Playwright to `e2e` migration in this worktree. No test was run and no existing file was edited.

## Snapshot

- Commit `6b6e4722bb93c4105714bc7309fc8fe29c3f1a14`, branch `feat/e2e-agentic-testing`.
- Working tree dirty, 39 entries at `2026-12-03T11:23:34Z`, including uncommitted ports for the screen, worker, visual, parity, selfhost, and flow suites.
- Concurrent agents were writing to this worktree during the audit (new spec files appeared between 11:10Z and 11:23Z). Findings separate **HEAD** (committed, reviewable) from **worktree** (uncommitted, in flight).
- Evidence read: `.e2e/report.json`, `.e2e/report.html`, `.e2e/junit.xml`, `.e2e/cache/`, the specs and helpers, all Playwright configs, `ci.yml`, `e2e-agentic.yml`, `selfhost-e2e.yml`, `mise.toml`, `apps/web/project.json`, and `git log`/`git diff` against `origin/master`.
- Headline findings re-checked at `2026-12-03T11:30Z`; still true.

## Verdict

**Partial at HEAD. Partial and currently unsound in the worktree.**

At HEAD, three master tests have neither a replacement nor an accurate documented reason. The new suite has 11 tests, 10 of which are locator-only, and local pass evidence exists for 11 of 11 only across separate runs. Nothing has run in CI.

In the worktree, ports now exist for every suite, but the gate as wired would silently skip 32 of the 101 discovered tests (`E2E_SIM` is never set in CI) and would sweep 72 worker, visual, selfhost, and parity cases into the dev-stack run through the default config glob. The separate `e2e.*.config.ts` files are invoked nowhere. The Playwright originals are all still present, so the migration is additive rather than a move.

Not blocked. The remaining work is mechanical, but the gate cannot be trusted until it is done and one CI run is green.

---

## 1. Playwright inventory on `origin/master`

`apps/web/playwright.config.ts` (dev stack) has 52 test declarations. The other four configs are separate lanes.

| Spec | Cases | Status at HEAD | Replacement at HEAD | Replacement in worktree | Evidence |
| --- | ---: | --- | --- | --- | --- |
| `e2e/app-shell.spec.ts` | 6 | Ported, weakened | `tests/smoke.e2e.ts` (7 cases: `/c` composer, phone viewport, 5 routes) | same | smoke 7/7 passed locally at 16:39 IST, artifact since overwritten |
| `e2e/smoke.spec.ts` | 3 | Partially ported | composer and seeded list ported. The scripted chat reply has no replacement. | chat reply covered by `tests/screen-over-time.e2e.ts` | composer exercised in the 16:39 run |
| `e2e/todos.spec.ts` | 3 | Partially ported | 3 of 5 seeded todos ported. `/todos/completed` and `/todos/today` have no replacement. | same, plus a new delete flow | todos 3/3 passed at HEAD (report.html, 11:04Z) |
| `e2e/harness.spec.ts` | 6 | Moved to vitest, partial | 5 timing rules in `apps/web/src/features/chat/utils/conversationObservation.test.ts`. The DOM bubble test was dropped. | same | UNVERIFIED. No vitest report on disk. |
| `e2e/connect-link.spec.ts` | 1 | Deleted, documented | `apps/web/src/__tests__/connect-link-page.test.tsx` already covers the cookie, preview, and Continue POST at vitest tier | no e2e | test existed before this branch (`4c4f8331b6`) |
| `e2e/integration-tool-chips.spec.ts` | 1 | Deleted, documented | parity harness covers the bare `Chip` primitive, not the integration sidebar's composed chip | no e2e | partial only |
| `e2e/screen-over-time.spec.ts` | 22 | Still Playwright | none | `tests/screen-over-time.e2e.ts` (22), uncommitted | UNVERIFIED |
| `e2e/screen-during-work.spec.ts` | 4 | Still Playwright | none | `tests/screen-during-work.e2e.ts` (4), uncommitted | UNVERIFIED |
| `e2e/screen-surfaces.spec.ts` | 6 | Still Playwright | none | `tests/screen-surfaces.e2e.ts` (6), uncommitted | UNVERIFIED |
| `e2e/selfhost/selfhost-journey.spec.ts` | 7 | Still Playwright | none, intentionally out of scope | `tests/selfhost/selfhost-journey.e2e.ts` (1 setup + 6), uncommitted | UNVERIFIED, not wired |
| `e2e/worker/worker.spec.ts` | 25 | Still Playwright | none, intentionally out of scope | `tests/worker/*.e2e.ts` (2 + 23), uncommitted | UNVERIFIED, not wired |
| `e2e/visual/pages.spec.ts` | 20 declarations, 40 cases across 2 projects | Still Playwright | none, intentionally out of scope | `tests/visual/pages.e2e.ts` (20 per target), uncommitted | UNVERIFIED, not wired |
| `e2e/primitive-parity/primitive-parity.spec.ts` | 1 | Still Playwright | none, intentionally out of scope | `tests/primitive-parity/primitive-parity.e2e.ts`, uncommitted | UNVERIFIED, not wired |

Counting notes:

- The dev-stack total is 52 declarations, matching the README. The worker row is wrong in the README. It says 3 (`tests/README.md:120`); the spec is 2 hydration tests plus a 23-route loop (`apps/web/e2e/worker/worker.spec.ts`).
- The visual row counts 20 declarations but 40 executed cases because the config has desktop and mobile projects.

What the migration gets right at HEAD:

- `tests/todos.e2e.ts` passes 3/3 at HEAD. The embedded HTML report records commit `6b6e4722`, three selected, three passed.
- `tests/agent/todos.agent.e2e.ts` replayed from cache in 2.5s with no model call at 11:23Z (`report.json`, `junit.xml`). The recording is staged in `.e2e/cache/e043309d…json`.
- `tests/smoke.e2e.ts` passed 7/7 locally at 11:08Z. The artifact was overwritten by the later agent run, so this is observed, not reproducible from the tree.
- The suite is locator-only in CI by tag, and `retries: 0` matches the Playwright gate.

---

## 2. Remaining `@playwright/test` references

| File | Ref | Owner | In scope |
| --- | --- | --- | --- |
| `apps/web/package.json:182` | dependency `^1.62.1` | web | Yes, still needed by the remaining configs |
| `apps/web/playwright.config.ts:1` | defineConfig | web | Yes, source of the migration |
| `apps/web/playwright.parity.config.ts:1` | defineConfig | web | No, separate lane |
| `apps/web/playwright.selfhost.config.ts:1` | defineConfig | web | No, separate lane |
| `apps/web/playwright.visual.config.ts:1` | defineConfig | web | No, separate lane |
| `apps/web/playwright.worker.config.ts:1` | defineConfig | web | No, separate lane |
| `apps/web/e2e/tsconfig.json:5` | `types` | web | No, types the Playwright directory |
| `apps/web/e2e/harness.ts:13` | import | web | Yes, helper for the screen specs |
| `apps/web/e2e/screen-flows.ts:7` | import | web | Yes |
| `apps/web/e2e/screen-timeline.ts:14` | import | web | Yes |
| `apps/web/e2e/screen-over-time.spec.ts:1` | import | web | Yes |
| `apps/web/e2e/screen-during-work.spec.ts:1` | import | web | Yes |
| `apps/web/e2e/screen-surfaces.spec.ts:1` | import | web | Yes |
| `apps/web/e2e/selfhost/selfhost-journey.spec.ts:17` | import | web | No |
| `apps/web/e2e/worker/worker.spec.ts:1` | import | web | No |
| `apps/web/e2e/visual/pages.spec.ts:3` | import | web | No |
| `apps/web/e2e/primitive-parity/primitive-parity.spec.ts:3` | import | web | No |
| `apps/web/e2e/primitive-parity/capture.ts:1` | import type | web | No |
| `config/knip.config.ts:215` | allowlist comment | repo tooling | No |
| `.agents/skills/testing-strategies/SKILL.md:143` | example import | agent docs | No |
| `pnpm-lock.yaml` | 24 matches | lockfile | No |
| `.nx/workspace-data/*` | generated graph | nx | No |
| `.venv/**/playwright/**` | Python package | Python toolchain | Unrelated to `@playwright/test` |

Call sites that still invoke Playwright, and therefore still need to exist until the matching e2e lane is wired:

| Call site | What it runs |
| --- | --- |
| `apps/web/project.json:100` | `pnpm exec playwright test` (whole dev suite) |
| `apps/web/project.json:108` | `E2E_SIM=1 pnpm exec playwright test e2e/screen-` |
| `mise.toml:271` | `e2e:web` to the nx target |
| `mise.toml:275` | `e2e:web:screen` to the nx target |
| `.github/workflows/ci.yml:1148` | `web-e2e-screen`, merge queue, master, dispatch only |
| `.github/workflows/selfhost-e2e.yml:69` | `playwright.selfhost.config.ts` |
| `scripts/ci/smoke-worker.sh` | `playwright.worker.config.ts` and `playwright.visual.config.ts` |
| `mise.toml:244` | `web:primitive-parity` |

The new `e2e.visual.config.ts`, `e2e.worker.config.ts`, `e2e.parity.config.ts`, and `e2e.selfhost.config.ts` are referenced by nothing. `grep -rn "e2e\.\(visual\|worker\|parity\|selfhost\)\.config"` outside `node_modules` returns only their own files.

---

## 3. Coverage diff

### Behaviours with no test at any tier

1. `/todos/completed` mounts without a redirect and renders the completed list. Master test: `apps/web/e2e/todos.spec.ts` "completed view mounts without a login redirect". `grep -rn "todos/completed"` across `tests/`, `apps/web/e2e/`, and `apps/web/src/**/*.test.*` returns source files only.
2. `/todos/today` mounts without a redirect and renders today's list. Master test: "today view mounts without a login redirect". Same result, no test anywhere.
3. The integration sidebar's composed `.chip` style. Master test: `apps/web/e2e/integration-tool-chips.spec.ts`. The parity port captures `chip: { root: "css::scope > *", text: "text:Chip" }` in `tests/support/parity-parts.ts:52,131`, which is the primitive fixture, not the integration sidebar. No test reads the composed chip.

### Behaviours whose coverage got weaker

| Behaviour | Master | Now | Gap |
| --- | --- | --- | --- |
| Main route serves a working page | `app-shell.spec.ts` asserted `response.status() < 400` plus URL plus body | `tests/smoke.e2e.ts:51` asserts URL only | A 500 or error-boundary render at the same URL passes. `app.open` discards the response (`@e2e-dev/web` `surface.js:577`). |
| Every seeded todo renders | `todos.spec.ts` looped `1..SEED_TODOS` (5 by default) | `tests/todos.e2e.ts:5` hardcodes 3 titles | Items 4 and 5, and any truncation after 3, are invisible. CI seeds 5 (`e2e-agentic.yml:74`). |
| Scripted chat reply through the real agent graph | `smoke.spec.ts` "renders the scripted chat reply" | No replacement at HEAD. Worktree `screen-over-time` covers it, but skips in CI. | The PR gate has no chat round-trip. |
| Screen flows (32 cases) | `screen-*.spec.ts` ran in `web-e2e-screen` (merge queue, master) | Worktree ports exist, gated on `E2E_SIM` | CI never sets `E2E_SIM`, so all 32 skip. |
| Worker, visual, parity, selfhost (72 cases) | Separate Playwright lanes, all wired | Worktree ports exist, wired nowhere | Not run by any workflow or mise task. |

### Behaviours added beyond master

The worktree also adds coverage master did not have: todo delete with a neighbor assertion (`tests/todos.e2e.ts`), onboarding answers persisted (`tests/flows/onboarding.e2e.ts`), experimental flag survives reload (`tests/flows/settings.e2e.ts`), workflow create and run (`tests/flows/workflows.e2e.ts`), and a `todo` fixture that creates and cleans up through the API (`tests/support/fixtures.ts`). These are uncommitted and unverified.

---

## 4. Quality review of the ported tests

Strengths:

- One behaviour per test in the screen ports. Names describe the regression, not the implementation.
- Arrange, act, assert is explicit. Fixtures own setup and teardown.
- Locators are semantic by default (`getByRole`, `getByText`, `getByPlaceholder`). No test-id carpet bombing.
- No `waitForTimeout` in the flow specs. Waits are `expect.poll` or locator waits.
- No secrets in the suite. `tests/support/model.ts` reads `OPENCODE_API_KEY` from env and never logs it. `.env*` is gitignored (`.gitignore:8-9`). The replay cache stores `{{param:/title}}`, not the typed title.
- The mutating tests clean up: the `todo` fixture deletes both records (`tests/support/fixtures.ts`), the settings test restores the flag, the workflow tests delete the workflow and conversation, the onboarding test deletes its fresh user.

Violations and defects, with file and line:

1. **`tests/smoke.e2e.ts:51` is a shallow port.** The route tests assert only `toHaveURL`. The master test asserted HTTP status and body. A 500 page at `/settings` passes this test. This is the clearest quality regression in the migration.
2. **`tests/todos.e2e.ts:5` hardcodes three seeded titles.** CI seeds five (`e2e-agentic.yml:74`) and the harness already exposes `SEED_TODOS` (`tests/support/harness.ts:55`). The master test iterated the configured count. The port silently shrank coverage and will drift if the seed changes.
3. **The heavy suites silently skip in CI.** `tests/screen-over-time.e2e.ts:57`, `tests/screen-during-work.e2e.ts:38,151`, and `tests/screen-surfaces.e2e.ts:76` use `skip: SIM_ENABLED`. `SIM_ENABLED` is false unless `E2E_SIM` is set (`tests/support/harness.ts:72-74`). The lane's env (`e2e-agentic.yml:30-36`) sets `CI`, `E2E_TELEMETRY_DISABLED`, `SEED_POSTMARKS`, and `SIM_STACK_LOGS`, but not `E2E_SIM`. A green lane would report 32 skipped tests as success.
4. **`e2e.config.ts:20` still matches every suite.** `tests: ["tests/**/*.e2e.ts"]` includes `tests/visual`, `tests/worker`, `tests/selfhost`, and `tests/primitive-parity`. The separate configs narrow the globs (`e2e.visual.config.ts:34`, `e2e.worker.config.ts:21`, `e2e.primitive-parity` at `e2e.parity.config.ts:25`, `e2e.selfhost.config.ts:16`) but nothing invokes them. The 11:23Z report discovered all 101 cases under the default config.
5. **`e2e-agentic.yml:87` still excludes the agent test while the replay cache is staged.** The command is `--exclude-tag agent --strict-cache`. The README says CI replays the recording (`.e2e/cache`), and the cache is now tracked, but the test never runs. Either drop the exclusion or drop the replay claim.
6. **Fixed sleeps remain in the visual and parity ports.** `tests/primitive-parity/primitive-parity.e2e.ts:54,69,81,88` and `tests/support/visual-page.ts:140`. These mirror the Playwright originals' transition and scroll settling. They are defensible for pixel work, but they are the only sleeps in the suite and violate a strict no-sleep rule.
7. **Two locator escape hatches.** `tests/flows/workflows.e2e.ts` uses `browser.locator('[contenteditable="true"]')` because the Tiptap editor has no accessible name. `tests/screen-over-time.e2e.ts:433` uses an XPath to find the failed reply's Retry button. Both are commented and narrow, but they are not named locators.
8. **Cross-project imports from app source.** `tests/screen-over-time.e2e.ts:3` and `tests/screen-during-work.e2e.ts:3` import `../apps/web/src/features/chat/constants/approvalCopy`. The tests now depend on app internals and sit outside every tsconfig.
9. **No typecheck for `tests/` or the root configs.** `apps/web/tsconfig.json:38` includes the old `e2e` directory. No tsconfig includes `tests/**` or `e2e*.config.ts`, and no nx target does. The release gate is lint-checked but not type-checked.
10. **Duplicate timing logic.** `apps/web/src/features/chat/utils/conversationObservation.ts:15,31,40` is a verbatim copy of `apps/web/e2e/harness.ts:321,338,348`. The vitest test covers the copy; the Playwright screen suite still uses the original. Nothing imports the copy except its test.
11. **Dead helper exports after the deletions.** `apps/web/e2e/harness.ts:57` (`FIRST_SEEDED_TODO`), `:69-71` (`SCRIPTED_REPLY`, `SCRIPTED_CHAT_MESSAGE`), `:201` (`listBubbles`), and `:227` (`botBubbleParts`) have no remaining caller. The comment at `:46` still refers to "the smoke spec".
12. **Three page loads for one behaviour.** `tests/todos.e2e.ts:8-16` opens `/todos` three times to assert three titles. The master test did one load and one loop. This triples the slowest part of the file for no extra coverage.
13. **README claims that are false at HEAD.** `tests/README.md:129` says the sim-chat test "stays" while `smoke.spec.ts` is deleted. `:130` says the filtered-view tests "move next" while `todos.spec.ts` is deleted. `:120` says the worker config has 3 tests; it has 25. `:134-136` says the screen specs are "later" while ports exist in the worktree.

What is clean: the agent test's replay is deterministic (2.5s, no model call), the flow fixtures use the API with the browser's cookies and clean up, and the screen ports preserve the original assertions one for one.

---

## 5. Five highest-value missing flows

1. **Chat round-trip in the PR gate.** Send a scripted message, assert the assistant reply appears. Why: this is the product's core path (composer, transport, agent graph, streaming bubble). The ported `screen-over-time` covers it deeply but skips because CI never sets `E2E_SIM`. A composer or transport regression currently passes the lane with 32 skips.
2. **Main-route health, not just the URL.** Assert a 2xx response or a route-specific element for `/todos`, `/calendar`, `/workflows`, `/integrations`, `/settings`. Why: `smoke.e2e.ts:51` passes on a 500 or an error boundary at the same URL. The master `app-shell` test existed specifically to catch guard, paywall, and onboarding regressions on every route.
3. **The completed and today todo views.** Open `/todos/completed` and `/todos/today`, assert they mount and render the right subset. Why: no test at any tier today. The views own separate queries and a guard; a regression there ships silently. Pair it with completing a todo, which is also untested.
4. **Connect-link page flow with a valid code.** Open `/connect/<code>`, assert the preview, assert no POST on open, then Continue posts once. Why: link previews must not spend a single-use code. The Playwright test was deleted. The vitest page test covers the component and route handler separately, not the Next routing, cookie, and form wiring together.
5. **Approval decision and expiry in the PR gate.** Approve a tool call, assert the card resolves and the tool runs once; deny and assert it never runs; let one expire and assert the screen updates. Why: HIL approvals gate side-effecting tools. The ports exist but skip with the rest of the screen suite. This is the highest-risk flow behind the `E2E_SIM` defect.

The integration chip style is the next tier down. It is a visual regression, not a user-blocking flow, and the parity harness covers the primitive it is built from.

---

## 6. Verdict and evidence

**Partial.**

Evidence for what is proven:

- `tests/todos.e2e.ts`: 3 selected, 3 passed, embedded report at commit `6b6e4722` (`.e2e/report.html`, 11:04:25Z).
- `tests/agent/todos.agent.e2e.ts`: 1 passed, 2.541s, zero model calls, replay from `.e2e/cache/e043309d…json` (`.e2e/report.json` and `.e2e/junit.xml`, 11:23:07Z).
- `tests/smoke.e2e.ts`: 7 passed at 11:08:51Z. Observed in `report.json` before the 11:23Z run overwrote it. Not reproducible from the current tree.
- The other 90 discovered cases have no passing evidence.

Evidence that the migration is not complete:

- No CI run exists for the branch. `gh api repos/theexperiencecompany/gaia/actions/runs?branch=feat/e2e-agentic-testing` returns nothing and there is no PR. The workflow was `pull_request` at HEAD; in the worktree it is `workflow_call` and `ci.yml:1283` calls it, but it has still never executed.
- At HEAD, three master behaviours have no replacement and no accurate reason: the scripted chat reply, `/todos/completed`, and `/todos/today`. The README claims the first "stays" and the others "move next" while deleting the specs.
- The worktree closes the chat gap with `tests/screen-over-time.e2e.ts`, but the gate skips it. `E2E_SIM` is absent from `e2e-agentic.yml:30-36`; `SIM_ENABLED` is false by default at `tests/support/harness.ts:72-74`.
- The default config discovers all 101 cases (`e2e.config.ts:20`), including the 72 worker, visual, selfhost, and parity cases that need separate targets. The four `e2e.*.config.ts` files are invoked by nothing.
- All 13 Playwright specs remain in `apps/web/e2e/`. Nothing was deleted in the worktree, so both suites will run until the originals are retired.
- The committed README's migration table is stale and, for the worker count, numerically wrong (`tests/README.md:120`).

What would make it complete:

1. Commit the ports and set `E2E_SIM=1` in the lane, so the 32 screen cases actually run.
2. Give the default config an explicit dev-stack glob and invoke the four separate configs from their own lanes, or delete those configs and keep the Playwright lanes.
3. Add the two filtered-todo-view tests and assert route health (response status or a route element), not just the URL.
4. Delete the Playwright dev-stack specs once their e2e ports are green, and update the README table to match.
5. Either remove `--exclude-tag agent` now that the replay cache is tracked, or delete the replay claim from the README and docs.
6. Get one green `e2e-agentic` run on a PR, then treat the gate as real.

Until items 1 and 6 are done, a green `e2e-agentic` check means "the eight locator tests that were not skipped passed", not "the web app's user flows work".

## Evidence index

| Artifact | What it proves |
| --- | --- |
| `.e2e/report.json` (11:23:07Z) | 101 discovered, 1 selected and passed (agent replay), 100 skipped by the tag filter |
| `.e2e/report.html` (11:04:25Z) | 3 todos selected, 3 passed, commit `6b6e4722`, dirty |
| `.e2e/junit.xml` (11:23Z) | 1 agent test, 0 failures, 2.541s |
| `.e2e/cache/e043309d…json` | Staged replay for "the agent adds a todo", parameterized title |
| `git log origin/master..HEAD` | 4 migration commits, none touching the screen suites |
| `git status --porcelain` (11:23Z) | 39 uncommitted entries, including all screen, worker, visual, parity, selfhost, and flow ports |
