# CLAUDE.md

GAIA is a proactive personal AI assistant — full-stack Nx monorepo with a Next.js frontend, FastAPI/LangGraph backend, React Native mobile app, Electron desktop app, and Discord/Slack/Telegram bots.

## Engineering Discipline

- Use best practices and write clean, idiomatic code every time. No shortcuts, no half-measures.
- **Never ship workarounds, patches, or band-aid fixes. Always choose the cleanest, most correct approach — every single time.** When you find a bug, fix it at the root, not at the symptom. If two code paths diverge and one is broken, unify them rather than patching the broken one in place. Surgical-but-duplicative is not "safer" — it is how the bug got there. Surface the tradeoff, then take the clean path.
- Do not override or work around the architecture. Never disable lint rules, add blanket `# noqa` / `// biome-ignore` / `# type: ignore`, or bypass CI to force something through. Linting, type-checking, and CI are guardrails that exist for a reason. Fix the cause, not the symptom.
- Match the conventions of the surrounding code. Prefer the existing pattern over inventing a new one.
- **Fail loud — never swallow errors or add silent fallbacks.** No `try: ... except: return None`, no broad `except` that hides the failure, no default value slipped in to make a symptom disappear. A masked error is a bug that resurfaces somewhere worse, later. Let errors propagate to where they can be handled meaningfully; only catch what you can genuinely recover from.
- **No fake, stub, or placeholder implementations.** Don't write code that *looks* done but isn't — hardcoded "sample" responses, mock data left in a real path, `# TODO: implement` stubs that return a fake success, functions that pretend to work. If something genuinely can't be finished now, say so explicitly instead of shipping a hollow shell.

### Verify, Never Assume

This applies to **everything** — coding, debugging, answering questions, deciding what to do next. Not just while writing code. Any claim you make or act on must be grounded in evidence, not assumption.

- **Never make things up.** Do not invent file paths, function names, API signatures, config keys, env vars, library behavior, return shapes, or facts about how the system behaves. If you have not seen it in this codebase or confirmed it from docs, you do not know it — go find it.
- **Reading code is not validation.** This code is intricate — control flow, async timing, middleware, config, env, and cross-app interactions mean the static text rarely tells the whole story. Reading tells you what the code *looks like* it does; only **running it** tells you what it *actually* does. To truly confirm behavior, execute it: run the function/endpoint, write a throwaway script, add a log and trigger the path, check the real DB/response. Treat "I read it and it should work" as a hypothesis, not a conclusion.
- **Don't generalize from a small sample.** Seeing one usage does not tell you the pattern; seeing one caller does not tell you all callers. Before changing shared code, find *every* call site, *every* implementation of an interface, and the *actual* runtime path — don't assume the first example is representative.
- **When debugging, prove the root cause before fixing.** Don't assume what's broken from a symptom or a guess — reproduce it, instrument it, observe the actual failure. A fix built on an unverified theory usually just moves the bug.
- **Before calling a failure pre-existing or flaky, run the same check against `origin/master` and quote the result** (the command and its output, or the master run id where the same lane fails). No quoted master result, no "pre-existing".
- **State confidence honestly.** If something is unverified, say so and verify it before relying on it. Never present an assumption as a fact. A confident wrong answer is worse than "let me check."
- **Understand before you change or delete.** Don't modify, refactor, or remove code whose purpose you haven't confirmed (Chesterton's fence) — the weird-looking line is often load-bearing. If you don't know why it's there, find out before touching it.
- **Don't claim done without proof.** Never say "it works," "tests pass," or "this is fixed" unless you actually ran it and saw the result. Report outcomes faithfully — if a step was skipped or something failed, say so with the output. "Done" means verified, not "should be done."
- **Name what the test did NOT exercise, as loudly as what it did.** A test of a simulation, translation, or proxy proves only that proxy — a fixture tests the fixture's assumptions, a unit test of extracted output proves the extraction, not the real engine. Before calling something verified, say exactly where the run stops being faithful to reality ("verified against a local webhook sink, not Slack"; "fired with synthetic series, not the real app's metrics"; "passed under `act`, not a real runner"). Then reach the highest-fidelity test that is feasible: run the real component, the real integration, the real delivery — first, not after being asked. Every silent-failure bug in a monitoring/alerting system survives precisely because its test stopped short of the real path.
- **A green test suite is not proof that the feature works.** Passing tests, lint, and type-check only prove the checks you happened to write did not fail. They do not prove the thing actually works — tests exercise the paths you already thought of, with fakes standing in for the parts most likely to break, in a process that never boots the way production does. Plenty of shipped bugs had a fully green suite. **After the work is done, drive it manually the way a real human user would**: boot the stack, hit the real endpoint, click through the real UI, send the real message, then go look at the real artifact it produced — the response body, the database row, the log file, the queue. Do this *in addition to* the suite, never instead of it, and never treat "all tests pass" as the finish line. If you cannot drive it manually, say so explicitly rather than implying it was verified.

- If after genuine investigation something is still ambiguous, stop and ask — do not paper over the gap with a guess.

### Maintainability & Tech Debt

Optimize for the next engineer who has to read, extend, or debug this code six months from now — not for getting it working today. Code is read far more often than it is written. The "best approach" is the one that is easiest to understand, change, and delete later, not the one that is fastest to type now.

- **Debt is not a shipping option.** We do not knowingly add debt to get something out the door — shortcuts taken to ship are exactly the ones that never get paid back. Every change should leave the area as clean as or cleaner than you found it. Do the correct thing now; there is no "fix it later."
- **Never use workarounds.** A workaround is debt that pays off horribly in the future — it hides the real problem, drifts out of sync, and turns one bug into three. Fix the root cause, not the symptom. If the clean fix is bigger than expected, surface that and do it properly rather than band-aiding around it.
- **Never write the same code twice — and "same" means similar, not identical.** This is about intent, not matching lines. Copy-pasted logic drifts (one copy gets fixed, the other rots into a bug), but the deeper rule is that there should be **one canonical way to do a thing** in this codebase. Two functions that solve the same problem differently, three slightly different date formatters, parallel helpers that overlap — that is duplication even when no two lines match, and it forces every reader to learn which variant to trust. Before writing a utility/type/hook/service, search for one that already does it (see `.claude/rules/general.md` DRY); if you find a near-equivalent, use or extend it instead of adding a rival. If you spot two ways to do one thing while working, converge them on the best one. Surgical-but-duplicative is how the bug got there.
- **Abstractions are also debt.** A premature or wrong abstraction is more expensive than duplication, because everyone is forced to route through it. Don't abstract single-use code or speculative "flexibility." Abstract only when the third real case appears and the shape is clear.
- **Don't create functions you don't need — and don't inline logic that needs a name.** This cuts both ways. A one-liner wrapped in its own function, called once, just adds indirection and complexity for no benefit — inline it. But when a block is complex, repeated, or doing something whose intent isn't obvious from the code, pull it into a well-named function — the name *is* the documentation and the seam for testing. The test is value, not line count: extract when it removes complexity or duplication, not as a reflex.
- **Name the future cost of the approach you pick.** When choosing between approaches, weigh: How hard is this to scan and understand cold? How many places change when requirements shift? How coupled is it to things that will move? How hard is it to test and to delete? Prefer the option that is boring, local, and obvious over the one that is clever, sprawling, or magical.
- **Smaller blast radius, clearer boundaries.** Keep modules single-responsibility, keep functions small enough to hold in your head, keep coupling low. A file that does two things is two files. High cohesion + low coupling is what keeps the codebase changeable as it grows.
- **Tech debt compounds silently.** Each shortcut makes the next change a little harder, until a feature that should take a day takes a week. Treat "it works but it's ugly/duplicated/hacky" as unfinished, not done. Working and maintainable are different bars — we hold the second one.
- **Keep diffs minimal and reviewable.** No drive-by reformatting, no reordering imports the formatter didn't ask for, no unrelated "while I'm here" changes. Every line in the diff should trace to the task — noise hides the real change from reviewers and pollutes the history.
- **When you spot debt adjacent to your change, surface it.** Fix it if it's in scope and cheap; otherwise call it out explicitly so it's a decision, not an accident.
- **Never defer cleanup to a "separate PR" — that PR never comes.** Scoping dead code, a duplicate implementation, or a known workaround out of the current change so some future PR can handle it is exactly how debt becomes permanent: the follow-up is never prioritized and the mess compounds. If your change touches an area that contains dead code, a duplicated implementation, or a stub, clean it up in the *same* PR — the context is loaded and the cost is never lower than right now. If a cleanup is genuinely too large to fold in, do not bury it in a commit message, a `# TODO`, or a PR description as "out of scope, follow-up later": announce it **loudly and explicitly to the user** and let them make the call out loud. Silent deferral is not a decision, it is how it never happens.

### Debt Guardrails — so it never piles up again

One review of the briefing stack found about 150 issues: two copies of one pipeline, constants hand-synced across Python, web, the Worker and the CLI, queries with no index, tests that only proved their fixtures, silent fallbacks, and a ratchet baseline that grew. Each one was cheap to prevent and expensive to find later. Four rules prevent them:

- **Design note before a feature.** Before building a feature (not a bug fix), write a short note in `.agents/plans/<feature>.md`: where each new concept lives, the single owner of each rule (one module, read by every surface: API, web, bots, voice, CLI, self-host), and the lifecycle table for each stateful thing (create, change, delete, fail, retry, pause, resume, plus timezone, plan change, and account or chat deletion). If two places need one rule, the note names the owner and how the other reads it (an OpenAPI field, a generated type, a config value), never a second copy.
- **Search before you build, then extend; never add a rival.** The rule is `.claude/rules/general.md`, "DRY — Search Before You Build".
- **Run the `debt-review` skill** (`.agents/skills/debt-review/`) when a PR is code-ready, when a stack reaches about 3 PRs, and before any handoff. Fix its findings in the same PR or stack, or raise each one to the founder by name. Never drop one silently.
- **Ratchet baselines never grow without the founder's explicit approval.** This covers `scripts/ci/baselines/*`, `tools/lints/*_baseline.txt`, `apps/api/tests/meta/*_baseline.txt` and the `*ALLOWLIST*` literals in `tools/lints/`. The `baseline-growth` check fails a PR that adds an entry or loosens a bound, unless the change writes `# growth approved by <login> on YYYY-MM-DD: <reason>` directly above it. Write that line only after the founder has approved that growth in words. Never write it to get a PR green. Shrinking a baseline needs no approval.

### Agent Guidelines (Karpathy-inspired)

Behavioral guidelines to reduce common LLM coding mistakes. Bias toward caution over speed; for trivial tasks, use judgment. Source: https://github.com/multica-ai/andrej-karpathy-skills

**1. Think Before Coding.** Don't assume. Don't hide confusion. Surface tradeoffs.
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them, don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

**2. Simplicity First.** Minimum code that solves the problem, nothing speculative.
- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it. Ask: "Would a senior engineer say this is overcomplicated?"

**3. Surgical Changes.** Touch only what you must. Clean up only your own mess.
- Don't "improve" adjacent code, comments, or formatting. Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- Remove imports/variables/functions that YOUR changes made unused. Delete pre-existing dead code when you spot it.
- The test: every changed line should trace directly to the user's request.

**4. Goal-Driven Execution.** Define success criteria. Loop until verified.
- Turn vague tasks into verifiable goals before starting.
- For multi-step tasks, state a brief plan with a verify check per step.
- Strong success criteria let you loop independently; weak criteria ("make it work") require constant clarification.
- GAIA caveat: do not write tests as the verification unless explicitly asked (see Testing). Use `nx lint` / `nx type-check` or a manual run as the verify step instead.

## mise

`mise` is the task runner and tool version manager for this repo. It manages Node, Python, uv, and nx versions, and defines all development tasks.

```bash
mise tasks          # List all available tasks with descriptions
mise run <task>     # Run a task (e.g. mise run lint, mise run dev)
mise //apps/api:lint  # Run a task in a sub-project from the root
mise infisical <task>  # Team members: run any task with Infisical secrets injected (e.g. mise infisical dev:full)
```

Pre-commit hooks are managed via **prek** (installed by mise). Install once with `mise run pre-commit:install`. Hooks run automatically on `git commit` — to run manually: `mise run pre-commit`.

## Key Commands

```bash
# Install JS dependencies
pnpm install

# Sync Python dependencies
nx run api:sync
nx run voice-agent:sync

# Run apps
nx dev web          # Next.js (Turbopack)
nx dev api          # FastAPI (hot reload, port 8000)
nx dev desktop      # Electron against the local Next.js dev server
nx dev mobile       # React Native (Expo)
nx dev voice-agent  # LiveKit voice worker

# Docker (from infra/docker/)
docker compose up -d                       # infra only
docker compose --profile backend up -d    # + API
docker compose --profile all up -d        # everything

# Quality (run after changes — see After Major Changes below)
nx run-many -t lint
nx run-many -t type-check
nx run-many -t format

# Build
nx build web
nx build api

# API tests
cd apps/api && uv run pytest
```

### Project Management

```bash
# Clean build artifacts
nx clean web
nx clean api

# Run multiple targets in parallel (max 3 by default)
nx run-many -t build lint type-check

# View task graph
nx graph
```

## Architecture

### Agent System

The full agent architecture — comms → executor → subagents, bots, voice, skills, memory, notifications, workflows, todos, sandbox, MCP — is documented in **[`ARCHITECTURE.md`](./ARCHITECTURE.md)** at the repo root. **Read it before touching any agent code**; it lists every authoritative file path so you don't have to re-derive the system per session.

Quick map:
- **Comms agent** (user-facing, no work tools) → `apps/api/app/agents/core/graph_builder/build_graph.py` (`build_comms_*`)
- **Executor agent** (worker tier, all tools) → same file (`build_executor_*`) + `apps/api/app/agents/tools/executor_tool.py`
- **Subagents** (per-user MCP workers + spawned isolation) → `apps/api/app/agents/core/subagents/` + `apps/api/app/config/oauth_config.py`
- **Bots** → `apps/bots/{telegram,whatsapp,discord,slack}/` + `libs/shared/ts/src/bots/`
- **Voice** → `apps/voice-agent/src/agent.py`
- **Skills** → `apps/api/app/agents/skills/`
- **Memory** → `apps/api/app/memory/` + `apps/api/app/agents/memory/`
- **Workflows / Notifications / Todos / Sandbox** → `apps/api/app/services/{workflow,notification,*,sandbox}/` + `apps/api/app/agents/tools/`

### Frontend (Web/Desktop)

**State Management**: Uses Zustand for global state. Each feature can have its own store in `src/stores/` or `src/features/{feature}/stores/`.

**Styling**: TailwindCSS with custom configuration. Uses Biome for linting/formatting instead of ESLint/Prettier.

**Desktop App**: The Electron app loads GAIA Cloud (heygaia.io) or a self-hosted server in its windows; it bundles no web build.

### Backend (API)

**Database Setup**: The API depends on PostgreSQL, Redis and RabbitMQ. Use Docker Compose for local development.

**Background Tasks**: Uses ARQ (Redis-based task queue) for async job processing. The jobs run inside the API process, so `nx dev api` serves them too.

**Dependency Management**: Uses `uv` for Python package management. Run `nx run api:sync` to install dependencies.

### Mobile App

**Not under active development.** Don't change, audit, report on or mention `apps/mobile` unless the founder raises it. Leave it out of scope, findings and summaries.

Similar structure to web app with React Native components. Uses React Navigation for routing.

### Shared Libraries

**Python Shared (`libs/shared/`)**: Common utilities used across Python apps (API, voice-agent, bots). Includes logging, config, and Pydantic models.

**Install**: The `gaia-shared` package is automatically available to Python apps via workspace dependencies.

## Product Analytics (PostHog)

**Every user-facing feature ships an event.** A feature nobody can measure is a feature nobody can tell is working — treat a missing capture the same as a missing log line, not as a nice-to-have. Add it in the same change as the feature.

**Naming is `domain:action`**, lowercase, snake_case within each half — `chat:message_submitted`, `workflow:created`, `bot:file_uploaded`. Never invent a name inline: every event is one Pydantic model in the **event catalog**, `libs/shared/py/analytics/catalog/` (one module per domain). The model names the event, its owning surface (`ServerEvent` / `WebEvent` / `BotEvent` / `VoiceEvent`) and its properties; a free-text `str` property cannot be defined. `mise analytics:types` generates the TypeScript names and props (`libs/shared/ts/src/analytics/generated/`), and CI fails on drift. Only the owning surface's capture accepts an event, so one action has one emitter by construction.

| Surface | Capture |
|---|---|
| API (Python) | `capture(UserId(...), CatalogEvent(...))` — `app/services/analytics_service.py` |
| Web (React) | `track("domain:action", { ...props })` — `apps/web/src/lib/analytics.ts` |
| Bots (Node) | `Analytics.capture(analyticsId, "bot:...", { ...props })` — `libs/shared/ts/src/analytics/` |
| Voice / other Python services | `PostHogAnalytics.capture(UserId(...), CatalogEvent(...))` — `libs/shared/py/analytics/` |

### Identity — one person, one profile

`distinct_id` is **always GAIA's stable user id** (the `users` row id, 24-hex ObjectId format). Never an email, never a platform handle, never a WorkOS id. Any other key creates a second profile for the same human, and cross-surface funnels silently stop joining — the failure is invisible in code review and only shows up as wrong numbers.

- Every capture takes an `AnalyticsId`: a `UserId` (constructible only from a valid 24-hex ObjectId-format id) or a `PlatformIdentity` (`<platform>:<id>`, unlinked bot users only). A raw string, an email or `"system"` fails at type-check and at runtime. There is no context-inherited capture: OAuth callbacks, bot routes, webhooks and ARQ jobs once landed on anonymous profiles that way.
- Bots resolve the linked GAIA id via `BaseBotAdapter.resolveDistinctId` and fall back to `"<platform>:<platformUserId>"` only while the account is unlinked; linking emits an `alias` so the pre-link history merges rather than stranding a ghost profile.

### Attribution, dedupe and active users

- **Every server and voice event carries `actor` (`user`/`agent`), `trigger` (`interactive`/`schedule`/`integration_trigger`/`webhook`/`system`) and `surface` (`web`/`desktop`/`bot`/`voice`/`worker`).** Capture stamps them from the `AnalyticsContext` contextvar (`libs/shared/py/analytics/context.py`) and raises when none is bound. Emitters never pass them. The context is bound once per entry point: the HTTP middleware, the ARQ envelope (jobs carry it in their payload), the scheduler and trigger dispatch, the workflow fire, the agent run tree (stamped on the configurable) and the voice worker. A new entry point binds its own.
- **A re-sendable fact takes a `Dedupe(key, occurred_at)`**: PostHog merges rows only when uuid, event, timestamp and distinct_id all match, so both come from the fact, never `now()`. An event whose catalog model sets `at_most_once_ttl` goes through a Redis `SET NX` gate.
- **`user:active` is the one active-user signal, and it means the user used GAIA.** Capture emits it on a user's first event of the IST day that is in `ACTIVE_USE_EVENTS` (`libs/shared/py/analytics/activity.py`: a chat message on any surface, or a workflow the user ran), never on signup, onboarding, page loads, paywall hits or settings changes. Never emit it by hand. The "Active user (human)" action in `config/posthog/actions.json` lists the same events, and a test keeps them equal.

### Properties — no PII

Event properties are counts, enums, durations, booleans and ids — never message text, filenames, email addresses, transcripts, or raw platform identifiers. Log the *shape* of what happened, not its content. Bot logs additionally hash identifiers via `hashLogIdentifier`; PostHog gets neither the raw nor the hash.

### Where to capture

Capture **after the operation succeeds**, not before it starts — an event emitted on entry counts attempts as successes. Failure is its own event with a `reason`, not a missing one. Prefer the server: a client-side capture is lost to ad blockers, so anything the backend already sees belongs there.

**One user action, one event name, emitted from exactly one place — and that place is the server.** No exceptions. If the backend sees the action at all, the backend owns the event: it fires after the work actually succeeded, it sees the authoritative result, and no ad blocker can drop it. A client emitter for the same action fires on click — before the request resolves — so it counts attempts, failures and abandoned actions as successes, and it double-counts everything it *does* get right.

This was learned the expensive way. Twenty-four event names were being emitted from both the web app and the API at once, so twenty-four metrics read roughly double, and nothing failed to make that visible. `chat:message_sent` was the same mistake with a second name on it: every field it carried — tool, workflow, calendar event, reply, file count — already arrives in the request the server handles, so it was one message counted twice.

The client only emits what the server genuinely cannot see: UI interactions that never reach the backend at all. When you find yourself wanting a client event for something the server also handles, add the property to the server's event instead.

### Verifying — three commands, three questions

| Command | Answers | Needs |
|---|---|---|
| `mise analytics:check` | Do the live dashboards, project filters and actions still match the catalog and `config/posthog/`? (CI lane) | `POSTHOG_PERSONAL_API_KEY` |
| `mise analytics:e2e` | Does each journey (onboarding, paywall, signed Dodo webhook, web chat, workflow, briefing schedule, artifact, link share, gaia-sim bot message) emit exactly its events, once, on the GAIA user id, with valid properties, attribution and `$session_id`? Boots a sim stack against the **gaia-test** project (`config/posthog/e2e.json`), never prod. Every journey runs on the scripted `tools/llm-stub`, `create_artifact`'s Responses API call included, so none needs a real model | `POSTHOG_E2E_PROJECT_TOKEN`, `POSTHOG_E2E_PERSONAL_API_KEY` |
| `mise analytics:reconcile` | Do prod numbers match Postgres (signups, messages per source, billing transitions, support requests, LLM cost, active subscribers)? | `POSTHOG_PERSONAL_API_KEY`, read-only `ANALYTICS_POSTGRES_URL` |

A new user-facing event gets an `Expect` in its journey in `apps/api/scripts/analytics_ops/e2e.py`. Backfills (`mise analytics:backfill <command>`) are dry runs unless `--apply`; `merge-email-persons` is irreversible, so it runs `--pilot 5` before `--apply`.

## Design System

The full design system is documented in **[`DESIGN.md`](./DESIGN.md)** at the repo root. It covers:
- Color tokens, zinc scale, semantic status colors, dark/light CSS variables
- Typography (Inter, PP Editorial New, Anonymous Pro) and heading scale
- Spacing, border radius decision table, shadows
- Icon library usage (`@icons` — never raw SVGs)
- Animation tokens, Framer Motion conventions, easing functions
- Toast/notification system (Sileo — never sonner or react-hot-toast)
- Chat bubble architecture and the TextBubble/TOOL_RENDERERS system
- **Chat tool card styling contract** (outer `rounded-2xl bg-zinc-800 p-4`, inner `rounded-2xl bg-zinc-900 p-3`, no borders)
- Adding new tool cards vs OpenUI primitives (decision tree)
- Copy-paste card template and pre-commit checklist

**Design rules** are in `apps/web/CLAUDE.md` (behavioral, loads when working in web) and `DESIGN.md` (tokens + full system).
**Chat bubble & tool-card design rules** are in `apps/web/src/features/chat/components/bubbles/bot/CLAUDE.md`.
**OpenUI system guide** (generic LLM-emitted components) is in `apps/web/src/config/openui/CLAUDE.md`.
**Visual style guide** (rendered as interactive docs) is in `docs/design-system.mdx` — sourced from `DESIGN.md`.

### Component Library — Never Build From Scratch

**Never create custom button, input, spinner, tooltip, modal, or other UI primitive components from scratch.** Always use HeroUI first:

- `<Button>` — never `<button>`. HeroUI v3 (`@heroui/react`): `variant`, `size`, `isPending`, `isIconOnly`, `onPress`; icons are children.
- `<Input>` / `<Textarea>` — never raw `<input>` / `<textarea>`
- `<Spinner>` / `<Skeleton>` — never custom loaders or icon-based spinners
- `<Tooltip>`, `<Popover>`, `<Modal>`, `<Dropdown>` — never custom implementations
- `<Link>` — never `<a>` tags (use HeroUI or Next.js Link)
- `<Chip>` — for status badges and tags
- `<Separator>` — never `<hr>`

If HeroUI doesn't cover the use case, reach for Shadcn/Radix. Only build a custom component when no library equivalent exists.

## Code Style

### TypeScript/JavaScript

- Package manager is **pnpm** — never use npm or yarn
- **Biome** for linting/formatting — not ESLint/Prettier
- **No inline imports** — all imports at the top of the file
- **Never use `any`** — always provide proper type definitions
- **Before creating a new type, search `src/types/` first** — do not duplicate existing types
- Path alias `@/` maps to `src/` in web/desktop
- **Never use Unicode/text symbols as UI elements** — no `→`, `↗`, `←`, `↑`, `↓`, `•`, `✓`, `×`, or any other Unicode symbol characters in rendered JSX. Always use icon components from `@icons` instead. This applies everywhere: demo components, cards, labels, badges, list items.

### Python

- **No inline imports** — all imports at the top of the file
- **Full type annotations required** on all functions and methods (enforced by mypy)
- **Ruff** for linting/formatting — not black/flake8/isort

Monorepo-wide rules live in `.claude/rules/general.md` (DRY, dead code, constants, feature-based org) and load every session.

Area-specific rules live in nested `CLAUDE.md` files that load automatically when you work in that part of the tree (path-scoped `.claude/rules` frontmatter does NOT auto-attach in this setup — nested CLAUDE.md does):
- **Frontend** (TS/React, Zustand, HeroUI, API layer, design): `apps/web/CLAUDE.md`
- **Backend** (Python, FastAPI route contract, services, Pydantic): `apps/api/CLAUDE.md`
- **Voice agent** (Python, LiveKit worker): `apps/voice-agent/CLAUDE.md`
- **Bots** (TypeScript): `apps/bots/CLAUDE.md`
- **Self-host CLI + installer** (`gaia up`, install.sh, CLI interface guidelines): `packages/cli/CLAUDE.md`
- **Docker / self-host compose** (selfhost compose, Caddyfile, deploy templates): `infra/docker/CLAUDE.md`
- **Desktop** (Electron): `apps/desktop/CLAUDE.md`
- **CI scripts** (one script per concept, verdicts): `scripts/ci/CLAUDE.md`
- **Docs site** (Mintlify): `docs/CLAUDE.md`
- **Observability** (Grafana alert rules, Slack/email alerting, runbooks): `infra/docker/observability/CLAUDE.md` — the rest of the prod observability config lives in the private `gaia-infra` repo
- **SEO** (marketing pages, metadata, schemas, sitemaps): `apps/web/src/app/[locale]/(landing)/CLAUDE.md`
- **OpenUI system** (LLM-emitted generic components): `apps/web/src/config/openui/CLAUDE.md`
- **Chat bubbles & tool cards**: `apps/web/src/features/chat/components/bubbles/bot/CLAUDE.md`
- **Design tokens & system**: `DESIGN.md`

## Working Style

### Subagents & Parallelism

**Always spawn subagents wherever possible** — for research, exploration, or independent tasks, use the Agent tool with specialized subagents in parallel. Don't do sequentially what can be done concurrently.

**One writer per working tree, and commit only between phases.** The commit
hooks (`prek`) stash every unstaged change in the tree before running and
restore them afterwards — that is how hooks see exactly the staged snapshot,
and prek has no option to skip it. Under a live edit that rewind-and-reapply
drops or duplicates hunks, and a whole-file `git checkout --` / `git restore` /
`git stash` by any agent wipes every other agent's uncommitted work outright
(both happened in one session: ~280 lines of workflow edits lost, three agents'
changes gone from one file). So:

- Agents that edit files run in their own worktree (`isolation: worktree` on
  the Agent tool) and their work is merged back — or, if several must share
  one checkout, they use targeted edits only and never a whole-file restore or
  rewrite of a file another agent touches.
- The orchestrator commits in a phase: only when every agent that edits the
  tree has reported idle, never on the assumption that one is done. Confirm
  with `ListAgents` (state `idle`) before any git command that touches the
  working tree; a mid-commit `F821` that changes between hook runs means a file
  is still moving.

### Deep Exploration

When investigating a bug, feature, or unfamiliar area of the codebase:

- **Never assume the root cause** — trace the actual code path. Read the relevant files, follow imports, and verify your hypothesis before proposing a fix.
- **Explore deeply** — use the `Explore` subagent for broad codebase discovery. For complex multi-file investigations, spawn multiple subagents to explore different layers in parallel.
- **Explore the intricacies** — check edge cases, related config, middleware, environment variables, and cross-app interactions. Do not stop at the surface.
- **Use relevant skills** — before starting any significant task, check if a skill applies (`writing-plans`, `accurate-testing`, `logging-best-practices`, `copywriting`, etc.) and invoke it via the `Skill` tool.

### Reporting Issues

When asked to find bugs or issues in the code, **only report problems that a real user would actually encounter**:

- Focus on broken UI, wrong data, missing functionality, bad UX flows, and visual bugs.
- **Do NOT flag theoretical race conditions or extreme timing edge cases.** If an issue requires contriving a microsecond-level timing scenario to reproduce, it is not a real issue.
- Ask yourself: "Would a QA tester find this bug in normal usage?" If not, don't report it.
- Prioritize: functional bugs > UX issues > visual inconsistencies > code quality. Skip hypothetical concerns.

### Task Tracking

**Always create todos for multi-step work** — use TaskCreate at the start of any non-trivial task. Update status (`in_progress` → `completed`) as you go. Never leave tasks stale.

### Planning

- **Plans must go in `.agents/plans/`** — never create plan files anywhere else. This directory is gitignored.
- **Plans must be comprehensive** — include architecture decisions, step-by-step implementation, edge cases, and rollback considerations before writing any code.
- **Plans contain only final decisions** — never include thought process, reasoning, pros/cons debates, or "why I chose X over Y" commentary. A plan is a spec, not a journal. If it reads like someone thinking out loud, rewrite it.
- Use the `writing-plans` skill before starting any significant implementation.

### Testing

**Running tests locally: one file at a time, never with xdist.** The nx suite targets run with `-n 4`, and every xdist worker is a full import of the app with its own memory; a single agent running a few suites in parallel has taken a 24 GB laptop down. Always run `mise test:one <test file> [more files]`, from the repo root or inside `apps/api`, with paths relative to where you ran it (`apps/api/tests/…` and `scripts/ci/tests/…` from the root, `tests/…` from `apps/api`) — it is `uv run --group backend --group dev pytest -p no:xdist -q` (the groups CI installs, so it works in a fresh worktree) with `pytest.ini`'s real `addopts` intact. Do **not** pass `-o addopts=""`: that drops `--strict-markers` and the `-m` deselection, so an unregistered marker or a `composio` test passes locally and fails collection in CI (this shipped). Run files back to back in one command rather than in separate concurrent calls, never start a second test, type-check or mutation process while one is running, and count subagents' tool runs as load. Full suites and the coverage lanes are CI's job (`mise ci:local --only <lane>` for one lane).

Tests are first-class: every new feature/refactor ships a test at the right tier; every bug ships a failing-then-passing test (see `apps/api/tests/CLAUDE.md` for which tier).

**The bug loop — every bug ships a failing-then-passing test, no exceptions.** The moment a real issue is found (by you, by the user, in review, or in production), stop and run this loop before fixing anything:

1. **Ask why the suite missed it.** Name the specific gap — no test covered this path at all, a test covered it but asserted too weakly, the boundary was never exercised, or the test mocked away the very code that broke. That answer determines what to write and often exposes neighbouring blind spots.
2. **Write the test that reproduces it, and watch it FAIL.** A test written after the fix, never observed red, proves nothing — it only asserts what the code now happens to do. Red first is the whole point.
3. **Pick the tier that actually catches it** — unit for logic and boundaries, integration for wiring between layers, e2e for user-visible behaviour through the real stack. When a bug spans layers, add one at each tier: the unit test pins the logic, the e2e test proves the user-facing symptom is gone. Prefer more tiers over fewer.
4. **Fix the root cause**, then confirm the test goes green.
5. **Never weaken the test to get green.** If it still fails, the fix is wrong or incomplete. Softening an assertion, `skip`ping, or `xfail`ing a real failure suppresses the bug instead of fixing it.

A bug that ships without a failing-then-passing test is a bug that will come back, and the second time nobody will remember why the code looked like that. See the `accurate-testing` skill for the mutation check that proves a test can actually fail.

**E2E is a scarce resource: quality over quantity.** The e2e suite (`e2e.config.ts`, `tests/**/*.e2e.ts`) is for user-visible behaviour that has actually broken or would cost a release — not a mirror of every route. Port a Playwright spec only after it passes on `master`, and port only the assertions that catch a regression. Do not port harness/helper tests (they belong in vitest), screenshot baselines, build-output checks, or infrastructure journeys; those keep their own harness. A slow e2e test that can never fail is worse than no test: it pays a stack boot and teaches people to ignore red. Every added test names the bug or release risk it pins in its title or comment.

### After Major Changes

One-shot gate mirror: `mise ci:local` runs the CI checks this change reaches, the same nx tasks CI runs and the same way (per-check results, logs in `verify-logs/`). Iterate with `mise ci:local --only <check,…>`, go full with `mise ci:local --all --with-heavy`, machine-readable via `--json`, `--list` for every check. The checks a workflow step runs (trivy, the PostHog ones) are CI's alone. For PR review state: `mise pr:comments` (read-only; unresolved threads + exact resolve/reply syntax). Before handing over several PRs to merge, `mise pr:conflicts [PR…]` replays the merge queue for each one and each pair and names the files that would eject one, with the order to queue them; two parallel PRs that touch the same file get stacked with `gh stack` instead. When a PR is red, `mise ci:remote [branch|PR#]` is the only command you need: it prints the PR header (mergeable, review decision, unresolved threads, check counts), then for every non-green lane the failure itself — the lane's `verdict-*` artifact when it uploaded one (artifacts are readable while the run is still in progress; job logs are not), else the job log windowed on the last `##[error]` with timestamp prefixes and ANSI stripped — then the `gh stack`, warning when a PR's GitHub base differs from its stack parent. A red mutation shard additionally gets its `mutation-log-N` record read, so each failing module reads either `survivors: <file>:<line> — <change>` or, where mutmut produced no state, whether tests were being killed at the per-test cap (safe to re-run), the runner ran out of threads, processes, memory or file handles (re-run once; a repeat means the tests leak that resource) or the suite simply failed in the mutation workdir (a re-run will not help); `--rerun-timeouts` re-runs the failed jobs only in the first case. Run on the box it also prints one line of `runner.py health`, which says whether the queue is a thrashing box or a full GitHub listener pool. `--verbose` for full finding detail and passing lanes, `--json` to parse it, `--watch` to poll (`--fail-fast` stops at the first red check that blocks merge), `--no-stack` to skip the stack section, and `--stack` for the stack alone — one line per PR with its head sha, mergeable/mergeStateStatus, unresolved threads, check counts, failing lane names and the latest Greptile score next to the commit it actually reviewed.

**CI is one pass at the end, never a wait between rounds of work.**

- Local checks are never skipped, only serialized. Before every push, run once locally, one at a time, the lanes the diff can break: the touched test files (`mise test:one`), the lint and type lanes for the changed languages, `mise mutation:one <changed modules>`, and any queue-only lane the diff reaches (see "Before the merge queue" below). Push when they are green.
- Size the checks to the change, not to fear: the lanes the diff reaches, not a broad sweep "to be safe". A docs-only change runs nothing.
- One heavy command at a time across all agents (a single `nx run-many` with its own `--parallel` counts as one). Check the load first; if another agent is running tests, a type-check or a build, wait for it instead of stacking a second one.
- Never wait on or poll remote CI between rounds of work. Push and keep going. Read remote CI once, after all the work is done. If it is red, reproduce every failing lane locally, fix them in one batch and push once more. A second red round means finding out why the local pass missed it.
- A CI infrastructure failure (a runner image, an outage, a lane killed at the per-test cap) gets a re-run, not a code change.
- Brief subagents with this rule, explicitly: the lanes they run before they push, one at a time. Never tell one to run none, except for a docs-only change. They push and report; they never watch CI.

**Fix the tool, not just the task.** When tooling gets in the way (a gate that misreports, a script that dies with a raw traceback, a watcher that trips on a superseded run, a fresh worktree that cannot run checks, a hook whose error names no fix), fix the tool at the root instead of routing around it: every papercut you route around costs the next agent the same time. The fix goes in its own PR off `master`, with a test where the tool has a test home. Only a genuinely large fix may wait, and then it is announced loudly to the user, never left in a commit message.

**Before the merge queue: one local pass of the full tier, once.** The queue runs lanes a PR push never does (the integration, bridge and browser pytest slices, regression-proof against the base, mutation on the changed modules, semgrep, trivy, the sim-stack e2e suites (web-e2e-screen, bot-harness-e2e), and the self-host end to end), and it tests your branch merged onto the newest master. A red lane there ejects the PR and costs an hour-long queue round; four such rounds once cost a day. So run that tier yourself once, when the work is finished and right before you enqueue, on top of the per-push checks above.

- Run `git fetch origin`, then merge `origin/master`. The queue tests the merge against the newest master, so test that merge.
- Run only the full-tier lanes the diff reaches, one heavy process at a time: the affected integration and e2e files with real services (`mise test:one:services <files>`, which runs them against this machine's own test-services lane; `test-services.sh up` then `mise test:one` does not, because mise re-applies `.env.worktree` over the exported endpoints), `mise ci:local --only regression-proof` when the diff adds `@pytest.mark.regression` tests, `mise mutation:one <changed modules>`, `mise ci:local --only semgrep` (CI's pinned image, rules and target through `audit.sh semgrep`; needs Docker, works from any worktree, fails on zero files scanned) when Python under `apps/api/app` changed, and the self-host end to end (the Self-host smoke workflow's script) when `apps/web/Dockerfile`, `apps/api/Dockerfile`, `packages/cli/selfhost/`, `infra/docker/` or API startup and settings changed.
- Whatever cannot run here (it needs sudo, a hosted-only service, or hours), name it in the PR body as untested locally. The queue is then its first real test, and that is a known risk, not a surprise.
- After an ejection, read it with `mise ci:status <PR>`, reproduce every red lane locally, fix them all, rerun this same pass, and only then re-queue. Re-queue without a code change only for a proven infrastructure fault (a runner image, an outage), never on a hunch that it was flaky. A red lane that cannot run here (the untested-locally ones named in the PR body) is validated by its hosted run: fix what reproduces locally, rerun the local pass, then re-queue, and that lane's hosted result in the queue is the proof.

**To wait on CI, run `mise ci:watch <PR|branch>` as a background run and read it when it exits.** It is `ci:remote --watch --fail-fast --max-wait 3600`: it polls for up to an hour and exits at the first red check that blocks merge (one the base's ruleset requires, or a job of that check's workflow run, like a lane `quality-gate` needs) with that check's failure printed. A red check merge does not wait for (react-doctor, SonarCloud) is printed as `[not required for merge]` and the watch keeps going. It never exits green before every check the base requires has reported (quality-gate is created only after its last lane), and after a fail-fast stop it names `mise ci:remote --watch <PR>` to collect the lanes still running, so one push fixes them all. A branch with no PR (`mise ci:watch master`) is watched at its head commit, gated by the required checks a push to it runs, until every job of its runs has finished. Once that gate has passed, a red job is the deploy's, and `--fail-fast` waits for its run to finish instead of stopping, so the rollback's outcome is in the report: `mise ci:watch master` is the one command to watch a deploy. Never hand-write a `gh` poll loop or a foreground `sleep`: the repo's PreToolUse hook (`.claude/hooks/block_ci_polling.py`) refuses `gh run watch`, `gh run list/view` or `gh pr checks` in a loop that re-reads the same CI state (a `while`/`until`, a loop that sleeps, a `for` whose `gh` call ignores its variable), and any foreground `sleep` over 30s. A `python3 -c` program or heredoc and a `for` over a fixed list of workflows are fetches, not polling.

**To read a red PR's actionable state, use `mise ci:status <PR|branch>`.** It is `ci:remote --json --compact --no-stack`: only the failing lanes, their verdict findings, the failing mutation modules and the last log lines — no passing checks, no stack, no full tail window. This is the one read for a polling or re-checking agent; never scrape `gh pr checks` or `gh run view` directly.

**Mutation survivors have one actionable command: `mise mutation:survivors <source>`.** Source is any of `shard.verdict.json`, a directory of module records, or the `shard.log` from the artifact. It prints every survivor's `file:line`, the source line, the one-line change, the **full diff**, the mapped tests and a ready-to-run `mutation.py replay` selector, or the same as JSON with `--json`. For one module on this machine, `mise mutation:one app/services/x.py` runs it and prints the same view — no lane, no log to poll. Never reverse-engineer mutmut's `.mutation-N` dirs, `mutmut-stats.json` or `xǁClassǁmethod__mutmut_N` names: the record carries all of it.

**A PR-watch notification is not automatically a task.** Wake and act only on a red required check or an unresolved review thread. "All required checks passed", a bot comment ping, or a duplicate CodeRabbit/Sonar notification with no new finding needs no tool call — reading it is the whole response.

### Verify with the CI command, not a lookalike

**Run the gate the lane actually runs.** A local command that merely resembles CI's is worse than no check, because it reports green over work CI will reject — and the rejection costs a CI round trip, a runner, and a fix cycle. `nx run-many -t lint` is the canonical example: it lints the 15 Nx projects and **no Python at all**, while ci.yml's `lint-python` job runs 14 checks over every `.py` in the repo. An agent that runs it after editing `apps/api/app/**.py` has verified nothing.

Use these, which are CI's exact commands at CI's exact pins:

```bash
mise run lint:py            # ruff check . && ruff format --check . — CI's python-ruff lane,
                            # repo-wide, so it covers scripts/ and tools/ too (nx does not)
mise run lint:py:fix        # same, autofixing
mise run lint               # nx run-many -t lint --parallel=3   (TS + the Nx projects)
mise run type-check         # nx run-many -t type-check --parallel=3
mise run format             # nx run-many -t format --parallel=3
mise ci:local --only <check> # any CI check, by name (--list prints them)
```

Why the repo-wide ruff task exists rather than relying on `nx run-many -t format`: CI formats `.` from the repo root, which includes the ~161 Python files under `scripts/`, `tools/`, `.agents/skills/`, `docs/` and `libs/wake-word/` that **belong to no Nx project**. Two of them (`scripts/ci/tests/test_workflow_suites.py`, `scripts/test/mutation_classify.py`) sat unformatted for a week and surfaced only as a red python-ruff check — the single most common CI failure in this repo's recent history.

**Before pushing, run the gates your change can break.** Cheap and specific beats a broad guess:

| Changed | Run |
|---|---|
| any `.py` | `mise run lint:py` and `mise ci:local` (it runs the mypy lanes — api, shared, voice-agent, tooling — nx says the change reaches) |
| `apps/api/app/**` | the above, plus `mise ci:local --only custom-lints,lint-imports` |
| any `.ts`/`.tsx` | `mise run lint` and `mise run type-check` |
| `apps/api` routes or models | `mise api:types` (the `api-schema` lane fails on drift) |
| new/changed dependency | `mise ci:local --only dead-code,package-hygiene` |

**`mise run ratchets` is the fast answer to the two ratchets that used to red PRs late** (`plr-complexity`, `mypy-tests`), at CI's exact commands. `plr-complexity` also runs as a commit hook (~4 s, repo-wide scan, but it only fails on a file this change touches), so a complexity violation stops at `git commit`. `mypy-tests` stays in pre-push: its first run in a fresh worktree builds mypy's cache (~3.5 min) and is not commit-hook material. Coverage is in neither — it gates in the merge queue and is not measured on PRs, so nothing local can catch it.

Commit hooks catch the fast, per-file share of this automatically (ruff, biome, mypy and the custom lints on the staged files, doc-comments, plr-complexity); bandit and `mise api:types` drift are left to the pre-push `mise ci:local` and CI, so a commit stays seconds. pip-audit is a heavy lane the default pre-push skips: CI runs it on every PR, and after a dependency change run `mise ci:local --only pip-audit` yourself — **if they are installed**. `mise run pre-commit:install` must have been run in this clone; `core.hooksPath` pointing at a shared hooks dir makes `prek install` refuse, and the symptom is that nothing local ever fails while CI keeps failing. If a local gate you expected to catch something passes cleanly, confirm the hooks exist before trusting it.

For a fast pre-push check on the lanes that are reproducible offline, `mise ci:local --all` (without `--with-heavy`) runs the fast set, which includes the API pytest suite; `--with-heavy` adds the `python-audit` and `ts-build-test` jobs. Run the heavy lanes the diff reaches (mutation, ts-tests, semgrep) once before you push, one at a time; read a red PR with `mise ci:remote` and reproduce its failing lanes locally. The full-tier pass right before you enqueue is described under "Before the merge queue" above.

## Environment Variables

Each app has its own `.env` file:

- `apps/api/.env` - Backend configuration
- `apps/web/.env.local` - Web app configuration

Refer to `.env.example` files in each directory for required variables.

## Formal Verification

`verification/` holds model checks that run every interleaving of a protocol's steps, with crashes, and replay them on the real code: claims, locks, dedupe, retries, webhooks, reminders, payments, approvals, bot delivery. Before changing code where two things can run at once or a step can fail halfway, or when `protocol-models`, `formal-ts` or `python-contracts` goes red, read the `formal-verification` skill (`.agents/skills/formal-verification/`). The rules for what "correct" means are in `verification/rules/`.

## Agent-Driven E2E Testing

To verify a change in the real running app (not just lint/type-check), operate the live stack instead of trusting stdout — use the `driving-gaia` skill (boot the stack, dev-bypass auth, drive API/browser/bots, verify in Postgres), `reading-gaia-logs` to debug a failing run, and `parallel-worktrees` to run branches in parallel.

The agentic e2e suite (`e2e.config.ts`, `tests/**/*.e2e.ts`) uses [e2e](https://e2e.com): exact locators where the mechanics matter, `agent.act` goals where the UI moves. Read `.agents/skills/e2e/SKILL.md` before writing or running one. `pnpm test:e2e` runs it against the stack those skills boot (`mise dev --sim`, or `mise dev --agent` for the real model).

**On a machine with no Docker daemon** (cloud sandbox, CI runner, dev container), `mise dev` cannot start infra. Use `scripts/dev/sandbox-services.sh` + `scripts/dev/sandbox-env.sh` to run the same backing services natively — see the "No Docker daemon?" section of `driving-gaia`. Never conclude a change works because the test suite passed; boot it and drive it.

## Docker

Dockerfiles are located in each app directory. Docker Compose configuration is in `infra/docker/`.

## Release Management

The project uses Nx release with Docker support. Release groups are configured in `nx.json`:

- **apps group**: `api`, `voice-agent` (published to ghcr.io)

Build Docker images:

```bash
nx docker:build api
nx docker:build voice-agent
```

**Self-host releases ship with the CLI.** `publish-cli.yml`, dispatched with a `cli-vX.Y.Z` (or `cli-vX.Y.Z-beta.N`) tag, attaches the self-host bundle and the `gaia connect` binaries to that GitHub Release, pins the release commit's images (`gaia`, `gaia-web`, `gaia-bot-*`) as `v<version>`, then publishes `@heygaia/cli` to npm — dist-tag `beta` for a beta, `latest` otherwise. `build.yml`'s `release_images` input publishes images from a non-master ref for a beta. `gaia up` pulls exactly the tag its CLI version names. The self-host files live in `packages/cli/selfhost/`, so a change to them is a CLI change and release-please releases it as the next CLI version.

## Markdown Files

**Never create `.md` files** outside of `.agents/plans/` (gitignored) unless explicitly asked. Do not create `REVIEW.md`, `CONSISTENCY_REPORT.md`, `ANALYSIS.md`, spec files, or any other agent-generated documentation in the source tree. Planning and review artifacts belong only in `.agents/plans/` and only when absolutely necessary.

## Git Conventions

- **Every PR carries labels and a computed readiness.** Set exactly one `ready: N%` label (20 x the ticked items of the template's "Merge readiness" checklist), exactly one `size:` label, at least one area label, plus `deploy-steps` / `user-facing` when they apply. Update the checklist and the label together at every push and handoff; `.github/workflows/pr-labels.yml` fails when they disagree. Scenarios, untick rules and commands: `.agents/skills/writing-pull-requests`, "Labels and readiness".
- **Never add Claude as a co-author in commits.** Do not include `Co-Authored-By: Claude` or any similar line in commit messages.
- **`master` is the single base branch.** All feature branches are created from and merged into `master`. There is no `develop`. When comparing branches, analyzing diffs, or creating PRs, always use `master` as the base.
- **Never merge a pull request on your own initiative.** Do not run `gh pr merge` and do not call a GitHub merge endpoint; a direct merge bypasses the queue's full tier. The one way an agent lands a PR is adding it to the merge queue, and only when the founder asks in the conversation:
  1. Run the queue's full tier locally once, on the branch merged with the newest `origin/master` (see "Before the merge queue" below): the lanes the diff reaches, via `mise ci:local --only <lanes>` and `mise test:one`.
  2. Run `mise pr:ship <PR> [<PR>…]`. It refuses a draft, unresolved threads, a title the ruleset rejects, or more than 50 files; merges `origin/master` and squashes the branch to one commit (a `gh stack` is rebased instead and only its top PR labelled); adds the `merge-queue` label for gitea-mq, force-pushes, prints the dashboard URL and exits. `gh pr merge` fails here: the queue owns the strategy.
  3. Do not wait or poll: gitea-mq waits for the PR's checks, tests it in a batch, lands it, and comments on the PR if it ejects it. Read that comment and the dashboard when asked.
- Work is **not complete until `git push` succeeds.** Always push before ending a session.
- **Stacked PRs are managed with `gh stack`, and only `gh stack` makes a stack.** Read `gh stack view --json` (never bare `gh stack view` — it opens a TUI) before assuming any PR's base; link with `gh stack link <pr> <pr> ...` bottom to top. A chain of `baseRefName`s and a hand-written "Stacked on #N" in a PR body is not a stack: GitHub shows no stack, and a PR left on `master` scopes every diff-driven gate to the whole stack (119 modules instead of 11, one CI round wasted). Retargeting a PR fires `edited`; `pr-title.yml` re-runs the head's CI run on it (`runner.py rescope`), so the lanes re-scope to the new base without a push. A stack push runs full CI on the top PR only: a lower PR whose child contains it gets a deferred run (no lanes, required `quality-gate` left "Expected", a pending `ci / stack / deferred` status), and `pr-title.yml` re-runs it in full the moment it is the top or next to merge (`runner.py restack`). The bottom PR (base `master`) always runs full.
- **Never use `git pull --rebase` or `git rebase` when pulling/merging `origin/master`.** Always use plain `git merge` — rebase inverts conflict markers (HEAD vs incoming) and causes confusion. Session close sequence (mandatory when code changed):
  ```bash
  git fetch origin
  git merge origin/master  # if syncing with master; plain merge, no rebase
  git push
  git status  # must show "up to date with origin"
  ```

## Shell Commands

Always use non-interactive flags to avoid hanging on prompts (shell aliases may add `-i` by default):

```bash
cp -f source dest      # NOT: cp source dest
mv -f source dest      # NOT: mv source dest
rm -f file             # NOT: rm file
rm -rf directory       # NOT: rm -r directory
```

**Worktree agents run every command from their own worktree, one plain command per call (`git …`, `uv run …`, `mise …`), with no `cd … &&`, no `git -C` and no `env -u` prefix.** A subagent's permission checker refuses those forms. `.claude/settings.json` blanks `GH_TOKEN` (Conductor injects its own token, which shadows your `gh` keyring login) and `VIRTUAL_ENV` (inherited from the parent checkout) for every Claude Code session, so `gh`, `git push` and `uv run` work as written. To reach a subdirectory, use the tool's own flag (`uv run --directory apps/api …`, `mise //apps/api:<task>`), not `cd`.

- **Any `python -c` that imports `app.*` boots settings** — Infisical plus ~20 startup lines. `LOG_LEVEL=ERROR` silences the lines (the "Missing configuration" entries are warnings, so `WARNING` is not enough); the secrets fetch itself still costs ~3s and is unavoidable.

## CI Parallelism & Caching — Rules

Rules for GitHub Actions, Nx affected, and Cloudflare deploys. Follow exactly — CI is the gate.

- **One workflow, one gate, three tiers.** `.github/workflows/ci.yml` ("CI") is every check, behind one required check, `quality-gate`. A PR push runs the **fast tier** (lint-node, lint-python, lint-mixed, ts-build-test, the unit-a/unit-b slices, and test-mutation on the changed modules, so a survivor surfaces before the queue would eject it); the **merge queue** (`merge_group`), dispatch and a direct master push run the **full tier** on top (integration/bridge/browser slices with regression-proof for the service-tier tests, python-audit, scan, docker-image, coverage). A master push of a SHA a green `merge_group` run already checked (`verdict.py queue-verified`, the one owner of that decision; an API error means full) runs the **verified tier**: no check lane, only what a deploy ships (build-images, web-build) and what only a master push may publish (analytics-sync), then the deploy phases. A PR enters master only through the queue, so the slow checks run once per merge, not once per push, and master deploys the commit the queue tested. `detect` decides the tier once; `pytest.sh slices` cuts the slice matrix with `CI_TIER`. On a merge group every diff is against `merge_group.base_sha` (for the second PR in the queue that is the first PR's group commit, not master) — `changes.sh base-rev` is the one place that turns a base into a revision.
- **Every check is one nx target, with its own status.** Inside lint-node, lint-python, lint-mixed, scan, python-audit and ts-build-test every check is an nx target whose `metadata.ci` names its job, check and area (`tools/ci/project.json`, or the code project's own target); `runner.py run-job <job>` runs the job's affected ones and `verdict.py post-statuses` posts each as a `ci / <area> / <check>` commit status (area: node, python, contracts, tests, security, build; skipped on a dispatch and for fork and Dependabot PRs, whose token cannot write statuses) and fails the job if any failed. Only a check an action runs or that needs a secret is a workflow step. `reuse-plan` skips a check whose last pass on the PR still holds, reading that pass from its commit status — never the jobs API, where a failed `continue-on-error` step reports `success`.
- **The gate never holds a runner waiting.** On a plain title/body edit it repeats the head SHA's last completed verdict with one read; while that SHA's run is still deciding it fails, and that run's own gate, created later, replaces it.
- **Never Nx Cloud (`NX_NO_CLOUD=true`).** There is no remote Nx cache on GitHub-hosted lanes: `.nx/cache` is local to the job. On the home box the workspace and its `.nx/cache` persist between jobs, plus the shared Nx cache service in `self-hosted-runner/nx-cache-server/` in the private `gaia-infra` repo. Where a cache IS keyed through `actions/cache` (Next.js compiler cache, uv), key on a hash — never `restore-keys` without one. `@nx/s3-cache` is NOT the off-box answer: it is deprecated for an unpatchable cache-poisoning design flaw (CVE-2025-36852), commercially licensed, and peers `nx < 23`.
- **Install through the composites, never by hand.** `./.github/actions/setup-node-pnpm` and `./.github/actions/setup-python-test-env` own every install: they cache the pnpm store / `~/.cache/uv` on GitHub-hosted runners and reuse the persistent ones on the home box. A lane that inlines its own `pnpm install` / `uv sync` bypasses both. On the box their skip trusts the dep-marker only alongside the files the tool records a finished install in (`node_modules/.modules.yaml` + `node_modules/.pnpm/lock.yaml`; `.venv/pyvenv.cfg` + `uv sync --check`), and the marker is withdrawn before the tree is touched. `tools/api-codegen` installs only where the api-schema check asks for it (`api-codegen: "true"`). `setup-uv` installs the `.python-version` interpreter before anything syncs.
- **Docker layer cache lives in GHCR (`type=registry`), per-image `:buildcache` tag.** Every `docker/build-push-action` and `nx docker:build` uses `cache-from/cache-to: type=registry,ref=ghcr.io/theexperiencecompany/<repo>:buildcache,mode=max,image-manifest=true,oci-mediatypes=true,compression=zstd`. The GHA cache service was the bottleneck, not the network: `type=gha,mode=max` export measured 449s of a 951s docker-web build (~10MB/s writes) while the actual GHCR image push was ~40s. Free on a public repo, no 10 GB eviction pressure. Never `mode=min` alone. All images (web, grafana, api, voice-agent, all five bots) use this scheme — no `type=gha` remains.
- **Parallelize Docker builds.** `api` and `voice-agent` build in a matrix, not serially.
- **Concurrency is per SHA, and superseded runs are cancelled through the API.** `ci.yml`'s group is `ci-<ref>-<sha>` (plus `-edit` for a plain title/body edit), not per PR: a per-PR group makes the new push wait for the old run to finish cancelling, and a cancelled self-hosted pytest step wedges its worker for the listener's 5-minute cancellation timeout. `select-runner` runs `runner.py cancel-superseded`, which is also what coalesces 5 rapid master merges to 1 final verification. `build.yml` keeps `cancel-in-progress: false` so a running deploy never dies. Only its deploy phase shares the per-ref group: a build phase takes a group of its own run, because a group holds one pending entry and an older run's deploy joining it cancelled the newer run's waiting build. Final SHA via `nrwl/nx-set-shas` with base = last successful master verifies the union of all 5.
- **`scripts/ci/` is one script per concept, not one file per verb.** A new CI responsibility joins the script for its concept as a subcommand (`pytest.sh slice`, `changes.sh files`, `deploy.sh retag`) and never becomes a new file. `scripts/ci/CLAUDE.md` holds the concept→script table and the conventions; read it before adding anything there.
- **Single affected detection, and it is nx.** One `detect` job asks `nx affected --explain` once (`changes.sh affected`) and publishes the affected tasks; every job runs on detect's `jobs` and runs exactly its `job_tasks` (one nx target per check, whose `inputs` are the files the check reads and whose `metadata.ci.job` names the job). Never add a path regex or a `has_*` boolean to a workflow: change the target's inputs (`.github/CLAUDE.md`, "Skipping work").
- **Use `nx affected -t <target>` with `cache: true`, not raw tools.** Lanes run `nx affected -t lint type-check build` so unaffected projects hit cache and skip. Do not call `biome`, `ruff`, or `tsc` directly outside Nx unless wrapped via `nx run-many`.
- **Keep `nx.json` inputs correct.** `api:build` (and similar) must list `pyproject.toml`, `uv.lock`, `libs/shared/py/**` etc. A missing input causes false cache hits that hide real changes.
- **Split the bottleneck by directory, not by count.** `ci.yml: test-python` is a slice matrix — `unit-a` (`tests/unit/{services,agents,storage}`) and `unit-b` (the rest of `tests/unit` + `tests/meta`), neither needing services/Node, `integration` (real/e2e/stress/integration/contracts, services + Node, minus render), `render` (the Chromium edition render tests, `tests/integration/render`, services + Chromium; split out of integration because they are CPU-bound), `bridge` (`test_device_bridge_e2e.py` alone, serial). Slices run concurrently, so wall clock is `max(slice)` not the sum. Each slice sets its own worker share; do not reintroduce `pytest-split` count-based sharding.
- **Next.js cache key is minimal.** `restore-nextjs-cache` hashes only `pnpm-lock.yaml` + `next.config.*` + `open-next.config.ts` + `wrangler.jsonc`, never `apps/web/src/**`. Hashing sources thrashes the cache every commit.
- **Emit timing summaries every lane.** Each job appends duration + cache hit/miss to `$GITHUB_STEP_SUMMARY` and uses `::group::` for install logs plus `::error file=,line=` / `::warning` annotations. No lane fails silently.
- **Cloudflare deploys only via GitHub, and there are no PR previews.** ci.yml's `web-build` job (calling `web-build.yml`'s `cf-build`) builds `pnpm --filter ./apps/web cf:build` and boots it in workerd (`scripts/ci/smoke-worker.sh`) whenever nx says `web:build` is affected, behind `quality-gate`, so a web change that would break production cannot enter master. Only a master push whose gate passed deploys (ci.yml's `deploy-web` job, calling `deploy-web.yml`), with `pnpm --filter ./apps/web exec wrangler deploy` and `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` (minimal scope: Workers Scripts Write + R2 Write/Read + Routes Write). Workers Dashboard → Settings → Builds must stay Disconnected.
- **Heavy scans run before every merge, bounded instead of deferred.** `trivy` (blocking, self-hosted DB on local disk), `pip-audit`, `semgrep` and the mutation lane run in the merge queue and on master, never on a cron nobody reads. Bound them by scope (`skip-dirs`, changed-module matrix, `max-parallel: 6` plus the host CPU governor).
- **A CVE blocks every PR.** `audit.sh pnpm`, `audit.sh pip` and trivy fail on every advisory at or above their level, on a PR, in the merge queue and on master alike, including one published overnight against what master already ships. The fix is the bump (Dependabot security updates are on and open it), or a documented allowlist entry with a reason and an expiry (`config/pnpm-audit-allowlist.json`, `config/pip-audit-allowlist.json`, `.trivyignore.yaml`) when no fixed release exists.
- **Verify with real workflow runs + charts.** After CI changes, trigger `gh workflow run <workflow> --ref <branch>` on the branch, collect `gh run list` timings, and publish before/after bars in the PR body (images on the `pr-assets` branch) or `.agents/ci-report.html` (gitignored) — never commit metrics files into the source tree. Never claim CI is faster without measured runs.

## CI Discrepancies & Conventions — What Was Fixed and How To Keep It Fixed

Audits of all 12 workflows + 4 composites (`audit-*.md` in `.agents/plans/`) found **20 discrepancies** (8 P1 pinning/caching + 12 correctness/readability drifts). Every fix below is now the convention — **follow it for every new workflow, composite, or package bump**. If you diverge, the PR must explain why.

### 1. Pinning Policy — All `uses:` Pinned to SHA

- **Every external `uses:` is SHA-pinned with a trailing `# vX.Y.Z` comment.** Tags are mutable — a moved tag changes CI without a commit (supply-chain risk, zizmor `unpinned-uses` / `artipacked`).
- Pinned examples: `docker/login-action@dbcb813823bdd20940b903addbd779551569679f # v4.6.0`, `astral-sh/setup-uv@c771a70e6277c0a99b617c7a806ffedaca235ff9 # v9.0.0`, `pnpm/action-setup@0977fd99725f1db4007ccb2928dbb4e90d06cc86 # v6.0.10`, `gitleaks/gitleaks-action@e0c47f4f8be36e29cdc102c57e68cb5cbf0e8d1e # v3.0.0`, `amannn/action-semantic-pull-request@48f256284bd46cdaab1048c3721360e808335d50 # v6.1.1`.
- **Also pin inside composites** — `setup-node-pnpm` (`actions/setup-node@820762786026740c76f36085b0efc47a31fe5020 # v7.0.1`), `restore-nextjs-cache` (`actions/cache@v6`), `setup-python-test-env` (`actions/cache/restore@v6` / `save@v6`). A pinned workflow that calls an unpinned composite is still unpinned.
- **`setup-node-pnpm` installs pnpm through corepack, not `pnpm/action-setup`.** The action bootstraps pnpm with `npm ci` against the registry, which stalled 4+ minutes on both the home box and GitHub-hosted runners (2026-09-04, four runs in one day) and tipped the 5-minute `changes` / `changelog-sync` jobs over cap before a single test ran. corepack fetches one tarball into `COREPACK_HOME` and reuses it. Do not "restore" `pnpm/action-setup` there; every workflow, the release ones included, installs through this composite, which reads the pnpm version from `package.json#packageManager`. **Shelf life:** corepack was removed from Node in v25, so Node 26+ ships no `corepack` binary (verified against 26.12.1). The node pin is 24.x precisely because of this. Moving to 26 requires replacing `corepack enable` / `corepack prepare` with `pnpm/action-setup` (or a standalone pnpm install) here and in every Dockerfile that calls corepack: `apps/web/Dockerfile`, `apps/bots/Dockerfile`, `apps/api/Dockerfile` (its artifact-validator stage) and `infra/docker/ci-base.Dockerfile` — the pnpm mirrors in `tools/lints/check_tool_pins.py`, whose test fails when a Dockerfile prepares pnpm without being one. Budget that work into the upgrade, not into a red CI run.
- Exception: **local composites** (`./.github/actions/*`) are referenced by path, not SHA — intentional, not a gap.
- **How to bump:** resolve the SHA for the tag (`gh api repos/<owner>/<repo>/git/refs/tags/<tag>` or `git ls-remote`), update SHA + comment together. Renovate/Dependabot bumps SHA+comment atomically — do not bump comment alone.

### 2. Caching Strategy — Single `hashFiles` Convention

- **One cache key fragment reused everywhere:** `hashFiles('pnpm-lock.yaml','nx.json','**/project.json')` for the infra shape. Secondary hash is source-scoped: `hashFiles('apps/**','libs/**')` (repo-wide) or `hashFiles('apps/web/**','libs/shared/ts/**')` (web-only jobs like `deploy-web.yml`). Never invent a third hashing scheme.
- **Next.js cache is minimal** — `restore-nextjs-cache` hashes only `pnpm-lock.yaml` + `next.config.*` + `open-next.config.ts` + `wrangler.jsonc`, never `apps/web/src/**`. Hashing sources thrashes the cache every commit.
- **Never Nx Cloud (`NX_NO_CLOUD=true`).** There is no remote Nx cache on GitHub-hosted lanes: `.nx/cache` is local to the job. On the home box the workspace and its `.nx/cache` persist between jobs, plus the shared Nx cache service in `self-hosted-runner/nx-cache-server/` in the private `gaia-infra` repo. Where a cache IS keyed through `actions/cache` (Next.js compiler cache, uv), key on a hash — never `restore-keys` without one.
- **Install through the composites, never by hand.** `./.github/actions/setup-node-pnpm` and `./.github/actions/setup-python-test-env` own every install: they cache the pnpm store / `~/.cache/uv` on GitHub-hosted runners and reuse the persistent ones on the home box. A lane that inlines its own `pnpm install` / `uv sync` bypasses both.
- **Docker layer cache is `type=registry` per image (`<repo>:buildcache` in GHCR), zstd-compressed.** Superseded the `type=gha,scope=<image>` scheme: the GHA cache API wrote large layers at ~10MB/s (449s of the 951s docker-web build, measured run 32599902431) while GHCR pushes the same layers in ~40s. `mode=max` preserves intermediate layers; `image-manifest=true,oci-mediatypes=true` keeps GHCR compatible; one `:buildcache` tag per image repo so parallel builds never clobber each other.
- **Do not mix `actions/cache` majors.** All workflows + composites use the same major (now `v5`/`v6` on `node24`; legacy `v4` was `node20`). Mixing `v5` vs `v6` creates separate namespaces and audit drift.

### 3. Node24 Policy — All Actions on `node24`

- **Every external action runs `node24` (verified via `action.yml` `runs.using: node24`).** No `node20`/`node16` remains.
- Upgrades that already landed: `nrwl/nx-set-shas@v4→v5`, `astral-sh/setup-uv@v5.4.2→v9.0.0` (12 occurrences), `gitleaks-action@v2→v3`, `docker/login-action@v3→v4`, `aquasecurity/trivy-action@0.35→0.36`, `actions/cache@v4→v5/v6`, `actions/upload-artifact@v4→v6/v7`, `actions/download-artifact@v4→v7`. `actions/github-script@v7→v8` where used.
- **When adding a new `uses:`:** fetch its `action.yml` via `raw.githubusercontent.com/<owner>/<repo>/<tag>/action.yml` and verify `runs.using: node24`. If it is `node20`, bump the tag until it is `node24` before merging. Pin the SHA at that tag.

### 4. Coverage — 80% Combined in the Merge Queue, Not Measured on PRs

- Coverage is its own `ci.yml: coverage` job, off the test lanes' critical path. Each `test-python` slice writes `.coverage.<slice>` with `--cov-fail-under=0` — a single slice covers a subset and must not gate. The `coverage` job downloads all six artifacts, runs `coverage combine .coverage.unit-a .coverage.unit-b .coverage.integration .coverage.render .coverage.bridge .coverage.browser`, then `coverage report --fail-under=$FAIL_UNDER`.
- **The `coverage` job runs wherever the whole suite runs (merge queue, dispatch, a direct master push); `FAIL_UNDER` is 80.** A verified master push runs no slice, so its coverage was gated in the queue on the same SHA, before the merge, and nothing sits between the tested commit and its deploy. PR lanes trace no coverage at all (`COVERAGE` is empty on `pull_request`, because the C tracer the test-impact map needs costs the lane time), so there is nothing to gate — and test-impact selection would make 80 unreachable by construction anyway. The test-impact map is recorded on the same runs, and `test_impact.py fetch` trusts green merge-queue runs as well as master pushes. 80 matches `fail_under` in `apps/api/pyproject.toml`: change both in the same PR.
- There is **no diff-cover step** in `ci.yml` — do not document or lint for one.

### 5. Trivy — Blocking, Exceptions Pinned In `.trivyignore.yaml`

- `ci.yml: scan`'s `trivy` check runs `scan-type: fs`, `severity: CRITICAL,HIGH`, `scan-ref: .`, `format: table`, `ignore-unfixed: false`, `trivyignores: .trivyignore.yaml` and **`exit-code: "1"` — any CRITICAL/HIGH vulnerability or secret reds the merge queue and master**. On the home box it sets `skip-setup-trivy: true` (the pinned binary is installed by `self-hosted-runner/setup.sh` in the private `gaia-infra` repo), keeps the vuln DB on local disk instead of `actions/cache`, and `skip-dirs` the persistent `node_modules`/`.venv`/`.nx` trees — lockfiles already carry the dependency truth. The scan job is in `quality-gate.needs`.
- **A finding is fixed, not hidden.** Bump the package (`pnpm.overrides`, `constraint-dependencies`, `go get`; see §9). Only a finding with no fixed release goes in `.trivyignore.yaml`: one entry per id, pinned to its `paths`, with a `statement` saying why it cannot reach us and an `expired_at` that brings it back for review. Vulnerability entries mirror `config/pip-audit-allowlist.json`. Like the audits, trivy reds the next PR on an advisory published against a lockfile already on master until it is fixed or allowlisted.
- **Do not set `ignore-unfixed: true`** to hide findings; fix the package or add a per-finding allowlist entry with a linked CVE and expiry, reviewed in the same PR.

### 6. Dead-Code — `wrangler` Is an Ignored Binary (Not Dead Code)

- `deploy-web.yml` switched from `cloudflare/wrangler-action@v3` to `pnpm exec wrangler deploy` (wrangler is already in `pnpm-lock.yaml` at 4.110.0; `wrangler-action` tried `npm i wrangler@3.90.0`/`pnpm add` without `-w` and failed with `ERESOLVE` / `ERR_PNPM_ADDING_TO_ROOT` in the pnpm workspace).
- `knip` then flagged `wrangler` as an unlisted binary. Fix: `config/knip.config.ts: ignoreBinaries: ["wrangler", ...]` — correct, because wrangler is a CLI invoked from CI (declared in `apps/web/package.json`, executed via `pnpm --filter ./apps/web exec`), not a runtime import. `wrangler` is already in the root-deps allowlist comment ("Binaries provided by monorepo root, mise, Nx, or pnpm scripts").
- **Do not remove `wrangler` from `ignoreBinaries`** and do not add it to `apps/web` `dependencies` to silence knip — it is a CLI invoked from CI, not a runtime import. Same rule applies to `biome`, `nx`, `uv`, `tsx`, `playwright` etc. already listed.

### 7. Web Deploy — `pnpm --filter ./apps/web exec wrangler` (Not `wrangler-action`)

- **Build:** `pnpm --filter ./apps/web cf:build` (path filter; `pnpm-workspace.yaml` globs resolve `./apps/web` — package name is `gaia` but path filter is canonical in this repo). Keep the `--filter ./apps/web` form; `pnpm --filter gaia` also works but is not the convention here.
- **Prod deploy:** `pnpm --filter ./apps/web exec wrangler deploy --config wrangler.jsonc` with `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` in `env:` (not inline `${{ }}`). Minimal token scopes: `Workers Scripts Write + R2 Write/Read + Routes Write` on `d65fe47d…`, expires 2027-08-21.
- **No PR preview deploys.** The `versions upload --preview-alias` job, its PR comment, the `Preview` environment and the fake API URL the preview bundle was built with are gone. A PR and a merge group build and smoke the bundle with the production API URL and no environment; only a master push (deploy-web.yml calling web-build.yml) takes `environment: production` and uploads the artifact `deploy-production` ships.
- **Why the `--filter`:** wrangler is a dependency of `apps/web`, and under pnpm's isolated linker a package's bins live only in that package's `node_modules/.bin` — a bare `pnpm exec wrangler` from the repo root fails with `Command "wrangler" not found`. The filtered form runs inside `apps/web`, so `--config` is relative to it.
- **Why not `wrangler-action`:** it auto-detects `pnpm` and runs `pnpm add wrangler` without `-w` in a workspace root, which fails; forcing `packageManager: npm` then fails with peer `react@19.1.0 vs 19.2.3` `ERESOLVE`. `pnpm exec wrangler` avoids both by using the already-installed binary.

### 8. Skipped / Non-Gated Lanes — Intentional, Not Forgotten

- **`ci.yml` carries NO `branches:` filter on `pull_request`.** That key matches the PR's **base**, so the old `branches: [master]` silently exempted every stacked PR: #1175 sat for three days with neither the test lanes nor the mutation gate having ever run, showing a green tick in the PR list because the only workflows that did run were the PR-title check and React Doctor. A stacked PR is the one that most needs the gate — its diff is what lands. Do not reintroduce the filter to save runner time; `push:` stays master-only, and the deploy jobs keep their own `github.ref == 'refs/heads/master'` guards, so nothing ships off a stacked branch.

- **`ci.yml: quality-gate` deliberately excludes `changelog-sync`.** That job auto-opens a fix PR (`fix/changelog-sync-<branch>`) when `docs/release-notes/` is stale — it is non-blocking by design and must not red the gate.
- **`ci.yml: scan` (semgrep + trivy) is in `quality-gate.needs`**, and both checks are blocking.
- **`ci.yml: quality-gate` needs** select-runner, detect, probe, lint-node (biome, deps, circular, file-size, types-location, doc-comments, components-per-file, package-hygiene, pnpm-audit, type-check, duplicates, and the repo-wide suppression-hygiene, tool-pins, claude-view-symlink, bot-handles, baseline-growth, gitleaks), lint-python (ruff, custom-lints, lint-imports, ignore-whys, plr-complexity, typed-boundaries, xenon, interrogate, bandit, mypy-api, mypy-shared, mypy-voice-agent, voice-tests, mypy, mypy-tests, ignore-staleness, uv-lock, regression-proof for the unit-tier tests, alert-rules), lint-mixed (api-schema, analytics-catalog, analytics-contract, api-schema-types, the observability checks, wide-event-conformance, dead-code, harness-tests, go-connect, analytics-check), lint-db (db-check, db-lint, db-schema-lint, db-splinter, db-plpgsql-check, on the services pool), python-audit (import-cost + pip-audit, its own job because both are slow), ts-build-test, scan (semgrep + trivy), obscura-bin, test-python, test-python-engines, coverage, docker-image, `selfhost-e2e` (the `gaia up` + e2e self-host journey, `selfhost-e2e.yml`: merge queue and dispatch only, when nx's `cli:selfhost-e2e` is affected; 40 min cap so it fails on its own verdict before the queue's 60-minute timeout) and `test-mutation`. `detect` plans the mutation shards (its last step); `test-mutation` (sharded, `max-parallel: 6` — equal to `MUTATION_WAVE` in `scripts/ci/mutation.py`, so a full wave starts the moment `detect` plans it: a wave of 4 held shards 5-6 back ~13 min on GitHub-hosted runners, run 40206323992; step `timeout-minutes: 30` under a job cap of 35) is the gated lane. Size the shard count by what one shard can finish, not by what one wave can start: a 110-module diff at 4 shards timed out with 25 of 28 modules done and every one clean — red on the clock, not on a survivor (run 34476365942), and PR #1799's 222 modules in 6 shards ran past the step timeout. So `plan` picks the count from the estimated cost: the fewest shards that each fit `SHARD_BUDGET_SECONDS` (420 s, so a shard ends before ts-build-test; the shard's deadline is 1680 s), at most `MAX_SHARDS` (24), never topped up to a wave: every shard pays a checkout, an install and a slot in the org's 20-job pool. Shards past the wave queue behind `max-parallel`, and each module's mutmut cap scales with its own estimate. How many shards really run at once is then the host CPU governor's call, not the matrix's: a shard takes exactly its `MUTMUT_MAX_CHILDREN` mutant workers (`nproc/2` = 8 on the home box; every vCPU on a GitHub-hosted runner, which the shard has to itself) from a `GAIA_CPU_TOKENS` pool defaulting to `nproc * 3 / 2` = 24, so three shards overlap and the rest queue. Both numbers are measured (2026-09-17): at the old `nproc-2` = 14 tokens per shard against a 16-token pool exactly ONE shard ran at a time on an idle box, and at 32 tokens four shards drove the loadavg to 34 and still tripped the per-mutant pytest timeout. See `scripts/ci/CLAUDE.md` for the full measurement trail.
- **`build.yml: docker-grafana` is not a quality gate gate** — it publishes `gaia-grafana:latest` unconditionally; the Swarm deploy pins `grafana_image_tag` only when that lane succeeded. Do not add it to `ci.yml:quality-gate`.
- **`ci.yml: trigger-build` is `always() && github.ref == 'refs/heads/master'`** — it does *not* require `quality-gate == success`. `always()` suppresses the implicit `success()` that would false-negative on skipped ancestors (e.g. `build` skips on Python-only changes); the gate's verdict is passed down as the `gate_result` input, so `deploy.sh plan` decides whether to deploy and a failed gate still fires the publish-without-deploy orphan alert instead of silently skipping. `build.yml` uses `cancel-in-progress: false` (deploys must queue, never cancel); `ci.yml` cancels superseded master runs through `runner.py cancel-superseded` (5 rapid merges coalesce to 1 final verification via `nrwl/nx-set-shas` base = last successful master), except a run whose `deploy-web` or `trigger-build` phase has started, which is never cancelled. The post-deploy SEO audits (`SEO audit (post-deploy)`, the squirrel crawl) run in their own `seo-crawl.yml` run, dispatched by deploy-web, so a crawl finding never reds the master run; IndexNow stays in deploy-web.

### 9. How To Bump Packages Safely — The `chore/pip-audit-aiohttp` Pattern

- **Python and JS bumps ship in separate PRs.** `chore/pip-audit-aiohttp` (`db481e245` → merged as `a97cfd731` into both `master` and `fix/ci-improve-all-14`) bumped `aiohttp 3.14.1→3.14.3`, `cryptography 49→50`, `pyasn1 0.6.3→0.6.4`, plus transitive `pyopenssl 26.3→26.4` and `pillow 12.2→12.3` / `click 8.3.3→8.4.2` / `json-repair 0.60.1` via `da968e1ca`. Do not re-bump Python in a JS fix PR and vice versa — mixed bumps hide the real blame and break `uv.lock` vs `pnpm-lock.yaml` bisect.
- **Python:** bump `constraint-dependencies` in root `pyproject.toml` (`aiohttp>=3.14.3`, `cryptography>=50.0.0`, `pyasn1>=0.6.4`, `pillow>=12.3.0`, etc.) **and** `apps/api/pyproject.toml` / `apps/voice-agent/pyproject.toml` in the same commit, then `uv lock` (or `uv sync`) to regenerate `uv.lock`. Verify with `uv run --frozen pytest` and `pip-audit` locally; trivy `fs` on `uv.lock` should be clean. An advisory with no upstream fix is allowlisted via `pip-audit --ignore-vuln` with a comment, not by raising `ignore-unfixed`.
- **JS (npm):** fix via `pnpm.overrides` in root `package.json` (e.g. `axios@<1.19.0: 1.19.0`, `undici@>=6<6.28: 6.28.0` + `>=7<7.29: 7.29.0`, `tar@<7.5.22: 7.5.22`, `adm-zip@<0.5.18: 0.5.18`, `brace-expansion@<5.0.9: 5.0.9`), then `pnpm install --frozen-lockfile` to update `pnpm-lock.yaml`. Prefer same-major patches (`axios 1.16→1.19` is still `1.x`, `undici` 6.27→6.28 / 7.24→7.29 are within-major, `adm-zip 0.5.10→0.5.18` is within `0.5` — do not jump `adm-zip 0.5→0.6` or `undici 7→8` in a CVE fix PR). Verify with `pnpm audit` / `trivy fs .` locally; CI `trivy-scan` must be green before merge. Open as `chore/trivy-npm-audit`, not mixed with Python.
- **After bumping:** trigger `gh workflow run ci.yml --ref <branch>` and `gh workflow run deploy-web.yml --ref <branch>`, collect `gh run list` timings, and publish before/after in the PR. Never claim "CI is faster / fixed" without measured runs.

## Common Issues

- Python deps not resolving → `nx run api:sync` or `nx run voice-agent:sync`
- Nx daemon issues → daemon is disabled (`useDaemonProcess: false` in `nx.json`)
- Web app uses `output: "standalone"` — required for the Docker image, do not remove
- Console logs are stripped in production builds (except `console.error`)


<!-- nx configuration start-->
<!-- Leave the start & end comments to automatically receive updates. -->

## General Guidelines for working with Nx

- For navigating/exploring the workspace, invoke the `nx-workspace` skill first - it has patterns for querying projects, targets, and dependencies
- When running tasks (for example build, lint, test, e2e, etc.), always prefer running the task through `nx` (i.e. `nx run`, `nx run-many`, `nx affected`) instead of using the underlying tooling directly
- Prefix nx commands with the workspace's package manager (e.g., `pnpm nx build`, `npm exec nx test`) - avoids using globally installed CLI
- You have access to the Nx MCP server and its tools, use them to help the user
- For Nx plugin best practices, check `node_modules/@nx/<plugin>/PLUGIN.md`. Not all plugins have this file - proceed without it if unavailable.
- NEVER guess CLI flags - always check nx_docs or `--help` first when unsure

## Scaffolding & Generators

- For scaffolding tasks (creating apps, libs, project structure, setup), ALWAYS invoke the `nx-generate` skill FIRST before exploring or calling MCP tools

## When to use nx_docs

- USE for: advanced config options, unfamiliar flags, migration guides, plugin configuration, edge cases
- DON'T USE for: basic generator syntax (`nx g @nx/react:app`), standard commands, things you already know
- The `nx-generate` skill handles generator discovery internally - don't call nx_docs just to look up generator syntax


<!-- nx configuration end-->

<!-- code-review-graph MCP tools -->
## MCP Tools: code-review-graph

**IMPORTANT: This project has a knowledge graph. ALWAYS use the
code-review-graph MCP tools BEFORE using Grep/Glob/Read to explore
the codebase.** The graph is faster, cheaper (fewer tokens), and gives
you structural context (callers, dependents, test coverage) that file
scanning cannot.

Fall back to Grep/Glob/Read **only** when the graph doesn't cover what you need.
