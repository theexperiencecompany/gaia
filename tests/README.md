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

**CI runs locator tests only** (`--exclude-tag agent --strict-cache`). Agent
steps are an authoring tool: run them locally with a model, commit the recording
from `.e2e/cache`, and CI replays it with zero model calls. That is the same
deterministic release gate as `apps/web/playwright.config.ts`, with the option to
let an agent absorb UI churn while you write the test.

## Run it

Start the dev stack first, exactly like the Playwright suite:

```bash
mise dev --sim     # deterministic scripted LLM, fast, no model cost
# or
mise dev --agent   # dev auth bypass + the real app LLM
```

Then:

```bash
mise run e2e:agentic          # every test (agent-tagged ones need a model)
mise run e2e:agentic:agent    # only agent-authored flows
pnpm exec e2e run tests/smoke.e2e.ts
pnpm exec e2e list
pnpm exec e2e explore 'explore /todos like a first-time user'
```

The suite reads `.env.worktree`, so it talks to this worktree's web and API
ports. Seeded data: run `SEED_TODOS=5 SEED_POSTMARKS=0 mise run seed` (the sim
stack seeds the user but not todos).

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
3. Remove the `agent` tag from the test.
4. `pnpm exec e2e cache ls`, review the recording (typed values are stored
   verbatim), then commit `.e2e/cache/`.
5. CI replays it under `--strict-cache`: zero model calls, and a stale
   recording fails loudly instead of silently calling a model.

Keep agent steps narrow (one goal, one screen). A recording that captures a
transient toast or a changing count hands off to the agent on replay
(`end-mismatch`); the fix is to split the goal, not to widen the cache.

## Layout

```
e2e.config.ts            targets, model, timeouts (one worker: shared dev user)
tests/smoke.e2e.ts       locator-only app shell + viewport
tests/todos.e2e.ts       locator-only seeded list
tests/agent/*.e2e.ts     agent-authored flows, tag: agent
tests/support/model.ts   OpenCode Go model
```

## CI

`.github/workflows/e2e-agentic.yml` boots the sim stack with
`scripts/ci/sim-stack.sh`, seeds the todo list, installs e2e's pinned Chromium,
and runs `pnpm exec e2e run --exclude-tag agent --strict-cache`. It needs no
model secret. Reports land in `.e2e/report.json`, `.e2e/junit.xml`,
`.e2e/report.html`, and `.e2e/results/`.

## Migrating the Playwright suite

The bar is quality, not coverage. A test earns a place only if it pins a
user-visible regression or a release-critical flow. Both suites run side by
side (`@e2e-dev/web` brings its own `playwright-core`; the file patterns never
collide), so a spec moves only after it is green in Playwright.

| Playwright config | Tests | Decision |
| --- | ---: | --- |
| `playwright.config.ts` (dev stack) | 52 | move the green flows; see below |
| `playwright.selfhost.config.ts` | 7 | stays: `gaia up` infrastructure journey |
| `playwright.worker.config.ts` | 3 | stays: built-worker output |
| `playwright.visual.config.ts` | 20 | stays: pixel baselines on the built worker |
| `playwright.parity.config.ts` | 1 | stays: computed-style snapshot |

Dev-stack breakdown and status on this branch:

| Spec | Tests | Status | Decision |
| --- | ---: | --- | --- |
| `app-shell.spec.ts` | 6 | green | **moved** to `tests/smoke.e2e.ts` |
| `smoke.spec.ts` | 3 | green | **moved** (`/c`, composer); the sim-chat test stays until the chat stack is ported |
| `todos.spec.ts` | 3 | green | **moved** (seeded list); the filtered-view tests move next |
| `harness.spec.ts` | 6 | green | move to **vitest**: it tests DOM helpers, not the app |
| `connect-link.spec.ts` | 1 | **red today** (preview returns `invalid_or_expired_link`) | fix the test/fixture first |
| `integration-tool-chips.spec.ts` | 1 | **red today** | fix first; it is a computed-style check, not a user flow |
| `screen-over-time.spec.ts` | 22 | heavy sim stack | later: needs the `page.evaluate` recorders ported |
| `screen-during-work.spec.ts` | 4 | heavy sim stack | later, same |
| `screen-surfaces.spec.ts` | 6 | heavy sim stack | later, same |

What does not move, and why:

- **Visual baselines and parity**: e2e has `toHaveScreenshot`, but these are
  computed-style and pixel checks against a built Cloudflare worker, not user
  flows. Moving them buys nothing.
- **Self-host and worker journeys**: they test packaging and infrastructure,
  which is a different harness and a different failure mode.
- **Harness helpers**: pure DOM logic belongs in vitest, where it runs in
  milliseconds.
- **Red specs**: never port a test that fails today; porting hides the bug.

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

