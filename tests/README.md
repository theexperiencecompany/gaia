# Agentic end-to-end tests (`e2e`)

This suite uses [e2e](https://e2e.com) — a Playwright-shaped test runner where a
test can mix **exact locators** (deterministic, no model) with **`agent.act`
goals** (a model works out the interactions, then the actions are recorded and
replayed).

The split matters:

| Kind | API | Model? | Role |
| --- | --- | --- | --- |
| Locator | `screen.*`, `expect` | never | the CI gate |
| Agent goal | `agent.act` | first run, then replay | authoring and self-healing |
| Agent judgment | `agent.assert`, `waitFor`, `extract` | always | local checks, not the gate |

**CI runs the deterministic suite and the committed agent recording** (`--strict-cache`). A recorded `agent.act` step replays with zero model calls; a stale recording fails loudly instead of calling a model. Author new agent flows locally with a model, commit the recording from `.e2e/cache`, and CI replays it. That is the same deterministic release gate as the Playwright suite, with the option to let an agent absorb UI churn while you write the test.

## Run it

Start the dev stack first, exactly like the Playwright suite:

```bash
mise dev --sim     # deterministic scripted LLM, fast, no model cost
# or
mise dev --agent   # dev auth bypass + the real app LLM
```

Then:

```bash
mise run e2e:agentic          # the deterministic gate (the agent flow replays)
mise run e2e:agentic:agent    # record or refresh the agent flow's cache
pnpm exec e2e run tests/smoke.e2e.ts
pnpm exec e2e list
pnpm exec e2e explore 'explore /todos like a first-time user'
```

The suite reads `.env.worktree`, so it talks to this worktree's web and API
ports. Every test creates the data it needs through the shared fixtures, so
there is no seed step beyond the dev user the stack mints.

`SEED_POSTMARKS=0` is required locally: the dev seed's 12 postmarks create a
short link, which 503s without the R2 link bucket.

## The model: OpenCode Go, OpenAI-compatible

`tests/support/model.ts` points a normal `@ai-sdk/openai-compatible` model at
OpenCode Go's chat-completions endpoint:

```
https://opencode.ai/inference/go/openai/v1
```

It adds the two things Go asks for — a client `User-Agent` and a stable
`x-opencode-session` per worker — and reads:

| Variable | Meaning |
| --- | --- |
| `OPENCODE_API_KEY` | OpenCode Console personal or service-account key (required for agent steps) |
| `OPENCODE_MODEL` | model id, default `deepseek-v4.1-flash` (`curl https://opencode.ai/inference/go/v1/models`) |
| `OPENCODE_GO_BASE_URL` | override the endpoint |

Put the key in `.env.e2e.local` (gitignored) or the shell. Without it, the
config falls back to `e2e login opencode-console`'s stored session
(`go/<model>`), so `pnpm exec e2e login opencode-console` also works. No
OpenRouter or Vercel AI Gateway involved.

`deepseek-v4.1-flash` refuses forced tool choice; e2e falls back to `auto`
automatically (see the upstream models page). Any Go model with tool calls
works; `gpt-6-luna` and `kimi-k3` are good alternatives.

## Recording a replay

1. `mise dev --sim` (or `--agent`).
2. `mise run e2e:agentic:agent` — the step runs live, the test ends with a
   locator assertion, and the actions are written to `.e2e/cache/`.
3. `pnpm exec e2e cache ls`, review the recording (typed values are stored
   verbatim), then commit `.e2e/cache/`.
4. CI replays it under `--strict-cache`: zero model calls, and a stale
   recording fails loudly instead of silently calling a model.

Keep agent steps narrow. Do not put the dialog open or the submit inside
`agent.act`: the open hides the list, and the changing "N tasks" label becomes a
strict end anchor that can never replay. The recording should end on a stable
screen. A recording that captures a transient toast or a count hands off on
replay (`end-mismatch`); split the goal instead of widening the cache.

## Layout

```
e2e.config.ts            targets, model, timeouts (one worker: shared dev user)
tests/smoke.e2e.ts       locator-only app shell, routes + HTTP status, viewport
tests/todos.e2e.ts       seeded list, delete with neighbor, filtered views
tests/fixtures.e2e.ts    proves the shared todo fixture
tests/screen-*.e2e.ts    the chat timeline family (E2E_SIM=1)
tests/flows/*.e2e.ts     workflows, calendar, settings
tests/agent/*.e2e.ts     the agent-authored flow and its committed replay
tests/support/           fixtures, chat harness, timeline, model
e2e.{parity,worker,visual,selfhost}.config.ts  the specialized stacks
```

## CI

`.github/workflows/e2e-agentic.yml` boots the sim stack with
`scripts/ci/sim-stack.sh` (`E2E_SIM=1`), installs e2e's
pinned Chromium, and runs `pnpm exec e2e run --strict-cache`. It needs no
model secret: the committed agent recording replays with zero calls. Reports
land in `.e2e/report.json`, `.e2e/junit.xml`, `.e2e/report.html`, and
`.e2e/results/`.

## Migrating the Playwright suite

The bar is quality, not coverage. A test earns a place only if it pins a
user-visible regression or a release-critical flow. Both suites run side by
side (`@e2e-dev/web` brings its own `playwright-core`; the file patterns never
collide), so a spec moves only after it is green in Playwright.

| Playwright config | Tests | Decision |
| --- | ---: | --- |
| `playwright.config.ts` (dev stack) | 52 | **moved**: 32 screen + 12 shell/todos + 5 flows; 2 stale specs deleted |
| `playwright.selfhost.config.ts` | 7 | stays: `gaia up` infrastructure journey |
| `playwright.worker.config.ts` | 3 | stays: built-worker output |
| `playwright.visual.config.ts` | 20 | stays: pixel baselines on the built worker |
| `playwright.parity.config.ts` | 1 | stays: computed-style snapshot |

Dev-stack breakdown and status on this branch:

| Spec | Tests | Status | Decision |
| --- | ---: | --- | --- |
| `app-shell.spec.ts` | 6 | green | **moved** to `tests/smoke.e2e.ts` |
| `smoke.spec.ts` | 3 | green | **moved** (`/c`, composer); the scripted chat is covered by `screen-over-time.e2e.ts` |
| `todos.spec.ts` | 3 | green | **moved**: create-render-delete through the shared fixture, plus `/todos/completed` and `/todos/today` |
| `harness.spec.ts` | 6 | green | **moved**: the 5 timing rules live in `conversationObservation.test.ts` (vitest); the DOM-only bubble helper test was dropped because the screen suite reads real bubbles |
| `connect-link.spec.ts` | 1 | **red today** (preview returns `invalid_or_expired_link`) | **deleted**: stale. The single-use code rule is covered by `test_connect_link_service.py`; the page needs a valid-code fixture before it earns an e2e test |
| `integration-tool-chips.spec.ts` | 1 | **red today** | **deleted**: stale. It asserts v2 computed styles that the v3 chip migration replaced; the parity harness owns style drift |
| `screen-over-time.spec.ts` | 22 | sim stack | **moved**: `tests/screen-over-time.e2e.ts`, 22/22 in 4m20s |
| `screen-during-work.spec.ts` | 4 | sim stack | **moved**: `tests/screen-during-work.e2e.ts`, 4/4 in 1m39s |
| `screen-surfaces.spec.ts` | 6 | sim stack | **moved**: `tests/screen-surfaces.e2e.ts`, 6/6 in 1m30s |

What does not move, and why:

- **Visual baselines and parity**: e2e has `toHaveScreenshot`, but these are
  computed-style and pixel checks against a built Cloudflare worker, not user
  flows. Moving them buys nothing.
- **Self-host and worker journeys**: they test packaging and infrastructure,
  which is a different harness and a different failure mode.
- **Harness helpers**: pure DOM logic belongs in vitest, where it runs in
  milliseconds.
- **Red specs**: never port a test that fails today; porting hides the bug.

## New flows (no Playwright equivalent)

These earn their place by pinning a real regression, not by mirroring a route.

| Flow | Test | Why it matters |
| --- | --- | --- |
| Workflows | create, wait for the card, reload, assert it survives; cleanup | the create path and list persistence |
| Workflows | run a one-step workflow, assert the scripted reply and title in chat | the run hand-off into chat |
| Settings | toggle an experimental flag, reload, assert it stuck; restore | settings persistence |
| Onboarding | mint a fresh user, answer the three questions, poll the saved profile; delete the user | the onboarding answers reach the server |
| Briefings | open the newest brief from the archive, then its `/brief/<id>` page | the flagship brief archive and shareable page |
| Instructions | save a custom instruction, reload, assert it stuck; restore | instructions shape every reply |
| Memory | add a memory, reload, assert it stuck, then forget it | GAIA's core promise is that it remembers |
| Calendar | **blocked**: the app calls `notFound()`, `/calendar` is a 404 | remove from `MAIN_ROUTES`; add a test when the page ships |
| Checkout | **blocked**: `GET /payments/plans` returns `[]`, no Dodo keys | add a completion test when billing is enabled |

The sim stub cannot satisfy `GeneratedWorkflow.steps`, so the create test pins
create and persistence only, not step generation.

## Cost and time (measured on a warm stack)

| Run | Time | Model cost |
| --- | --- | --- |
| 10 deterministic tests | 13.4 s | $0 |
| First cold run (Next compiles) | 71.9 s | $0 |
| One `agent.act` step (4 model calls, 38.3k tokens, 87% prompt-cached) | 8.3 s | ≈ $0.001 |
| Same coverage in Playwright (12 tests) | 25.7 s + global setup | $0 |
| CI job (install + services + sim-stack boot + suite) | ≈ 6 min | $0 |

`deepseek-v4.1-flash` prices: $0.15/M input, $0.003/M cached input, $0.60/M
output. The weekday 2x window is 01:00–04:00 and 06:00–10:00 UTC.

