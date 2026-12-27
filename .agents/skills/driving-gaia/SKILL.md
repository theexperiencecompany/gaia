---
name: driving-gaia
description: Operate the running GAIA app as an agent — boot the right stack, authenticate with zero login via the dev bypass, drive the REST/SSE API and bots directly, script the LLM deterministically, and verify outcomes in Postgres instead of trusting stdout. The cookbook for end-to-end testing a change against a live stack.
---

# Driving GAIA

You need to see a change *actually work* — not lint-clean, not "reads correct", but run against a live stack. This skill is the one-way-to-do-each-thing cookbook: boot the right stack, become a user with no login, drive the surface (API / browser / bot), and confirm the data landed.

Every command, port, path, and payload below is verified against source. When a shape is unclear, open the linked file — do not guess. To debug a run that misbehaves, see the `reading-gaia-logs` skill.

---

## 1. Boot the stack — pick one

One command per intent. Each starts infra in Docker (`nx run docker:docker:up`, idempotent) and the app natively unless noted.

**Everything in this skill needs the dev auth bypass (zero login, §2), enabled by the `--agent` / `--sim` flags.** Plain `mise dev` (no flag) is the *human* path — real WorkOS login, no bypass — so don't use it bare for agent driving. `--agent` and `--sim` compose onto both the native (`dev`) and dockered (`dev:vm`) runtimes; both fail loudly under `ENV=production` (§2).

| You need… | Command | Why |
|---|---|---|
| **Agent driving, real LLM** (API + web natively, zero login) | `mise dev --agent` | Dev auth bypass ON — every request is `DEV_USER` (default `delivered+dev@resend.dev`, from `mise.toml` [env]), no WorkOS. Hot reload, API on host `:8000`. The default for this skill. JuiceFS-dependent paths raise `JuiceFSUnavailable` here — expected, not a bug. |
| **Deterministic, credential-free** — scripted LLM, no OpenRouter cost | `mise dev --sim` | The sim stack (`scripts/dev/sim-stack.sh up`): stub, API (which runs the ARQ queues in-process) and web, all with the bypass and the scripted LLM (`tools/llm-stub`), detached. Returns once `/health/ready` answers, the API's queue worker has registered and `DEV_USER` is minted **with Pro** (no paywall). `mise run sim:status` (pids, ports, log paths), `mise run sim:logs api`, `mise run sim:down` (`--purge` drops this worktree's database). Model replies come from directives in the chat message (§3). |
| **JuiceFS paths** — workspace v2, file uploads, artifact streaming, sandbox file ops | `mise dev:vm --agent` | Runs the API in a container with the FUSE mount; web stays native. `--agent` (or `--sim`, reaching the host stub via `host.docker.internal`) turns on the bypass; plain `mise dev:vm` is real login. Use the moment you hit `JuiceFSUnavailable`. |
| **Real login flow** (human testing, no bypass) | `mise dev` | Same native stack, no flag — the real WorkOS login, for testing signup/auth as an actual user. Not for agent driving. |

Every bypass command authenticates as `DEV_USER` (default `delivered+dev@resend.dev`, defined once in `mise.toml` [env] — a Resend test address, because dev shares the production Resend account and a fake domain hard-bounces); set `DEV_USER=delivered+<label>@resend.dev` to be someone else (it also becomes the `mise seed` target — §2).

Single API only: `mise dev:api`. Web only: `mise dev:web`. (See `mise tasks` for the full list.)

**Config in a fresh worktree.** It has no `apps/api/.env`. `mise dev --sim` boots anyway, on the fixture keys in `scripts/ci/lib/fixture-env.sh` (each set only when your environment and `apps/api/.env` have none). For real integrations, team members boot with Infisical, `mise infisical -- dev --sim`: what this shell and `.env.worktree` set wins over Infisical, so the worktree keeps its own ports, database and Redis. A script that imports `app.*` outside mise has no `ENV` and stops with `InfisicalConfigError: ENV is not set`, never falling through to production; run it through mise (`mise exec -- uv run ...`) so `.env.worktree` supplies `ENV=development`.

**Logs.** Under `--sim` each process writes its own log in `.sim-stack/` (`stub.log`, `api.log`, `web.log`); a process that dies during boot stops the whole stack and prints its last 40 lines.

### No Docker daemon? (cloud sandboxes, CI runners, dev containers)

Every command above starts infra with `nx run docker:docker:up`, which needs a
Docker daemon. Cloud sandboxes usually have none, and `mise dev` then fails on
missing services rather than on anything you changed. Bring the same backing
services up natively instead:

```bash
sudo ./scripts/dev/sandbox-services.sh up      # redis, rabbitmq, postgres
./scripts/dev/sandbox-services.sh seed         # the rows the API refuses to boot without
./scripts/dev/sandbox-services.sh status
source scripts/dev/sandbox-env.sh              # no .env in a fresh sandbox; also exports DEV_USER from mise.toml
cd apps/api && uv run uvicorn app.main:app --port 8000
```

Then mint the bypass user — **without it every request 401s** with
`Dev bypass target has no user`:

```bash
curl -X POST localhost:8000/api/v1/dev/users \
  -H 'content-type: application/json' -d "{\"email\":\"$DEV_USER\",\"name\":\"Dev User\"}"
```

Two things that will cost you an hour if you don't know them, both encoded in
those scripts: RabbitMQ must run as the `rabbitmq` user, not root; and
`LOG_FORMAT=json` makes `configure_file_logging()` a no-op, so logs go to
stdout and `apps/api/logs/` stays empty — that is correct behavior, not a
broken sink (see `reading-gaia-logs`).

**Worktrees are isolated.** In a linked worktree run `mise run wt:env` once: it writes `.env.worktree` with a slot no other worktree holds, so this worktree gets its own ports (API, web, stub, bots), its own Postgres database (`POSTGRES_URL=.../gaia_wt<offset>`), a private Redis (ARQ queue, streams, worker health key) and its own RabbitMQ vhost. mise loads it for every task. Without it, dev processes in a linked worktree refuse to start and say so, instead of falling back to `:8000` and the shared `postgres` database. Two sim stacks in two worktrees run side by side. `mise dev` preflights the ports and names the process holding a taken one. Full workflow: **`parallel-worktrees` skill**.

**WorkOS keys.** `DevelopmentSettings` still requires `WORKOS_API_KEY` / `WORKOS_CLIENT_ID` / `WORKOS_COOKIE_PASSWORD` even under the bypass (WorkOS is never called). Dummy values are fine locally; missing ones fail startup.

---

## 2. Become a user — the dev auth bypass (zero login)

The bypass is enabled by the `--agent` / `--sim` flag, not by editing `.env`. `mise dev --agent`, `mise dev --sim`, and `mise dev:vm --agent` (or `--sim`) each export `DEV_AUTH_BYPASS_EMAIL=$DEV_USER` for the API process. Every API request then authenticates as that user — no WorkOS, no cookies, no login flow (`apps/api/app/api/v1/middleware/auth.py`, `_dispatch_dev_bypass`). The web app gets this worktree's API URL from `.env.worktree` (`NEXT_PUBLIC_API_BASE_URL`) and is authenticated on page load. Development only: the flags run `scripts/dev/assert-not-prod.sh` and abort if `ENV=production`, and `get_settings()` refuses to boot with the var set in prod regardless.

`apps/api/.env` keeps `DEV_AUTH_BYPASS_EMAIL` **commented out** on purpose so plain `mise dev` is a real login flow — enable the bypass through the `--agent`/`--sim` flag (pass `DEV_USER=<email>` to change the identity), don't hardcode it back into `.env`.

The user must already exist. The dev router (`/api/v1/dev/*`) mints and seeds them — it is mounted **only** when `ENV=development` **and** `DEV_AUTH_BYPASS_EMAIL` is set (`app/core/app_factory.py:139`), and 404s otherwise. Because the bypass is on under `--agent`/`--sim`, the router is mounted there; it is itself exempt from the bypass, so you can mint the first user before any user exists. (Under a bare `mise dev` the bypass is off, so `/dev/*` 404s — add `--agent` or `--sim` to reach it.)

### One command: `mise seed`

`mise seed` is a thin curl wrapper over the two endpoints below — it `POST`s `/dev/users` then `/dev/seed` against the running API. This is the canonical bootstrap:

```bash
mise seed                                   # delivered+dev@resend.dev with Pro, 5 to-dos + 2 conversations
DEV_USER=delivered+alice@resend.dev SEED_TASKS=3 mise seed
DEV_USER=delivered+free@resend.dev SEED_PRO=false mise seed   # a new free user, to see the paywall
```

To act as a non-default user, boot with the **same** `DEV_USER` you seeded (`DEV_USER=delivered+alice@resend.dev mise dev --agent`) — that email becomes both the seed target and the server's bypass identity. For a one-off different user against an already-running server, use the `X-Dev-User` header instead (below) — that is how to act as the free user above. `SEED_PRO=false` never removes a subscription, so it must name a user that was never minted with Pro (not the default `delivered+dev@resend.dev`, which `mise dev --sim` already made Pro).

### The endpoints directly (`X-Dev-User` for multi-user)

Source of truth: `app/api/v1/endpoints/dev.py`, `app/services/dev_service.py`, `app/schemas/dev_schemas.py`.

```bash
API=http://localhost:${API_PORT:-8000}/api/v1

# Mint — idempotent find-or-create via the real signup path (store_user_info).
curl -sfS -X POST "$API/dev/users" -H 'content-type: application/json' \
  -d '{"email":"delivered+alice@resend.dev","name":"Alice"}'
# → {"id":"<user_id>","email":"delivered+alice@resend.dev","name":"Alice"}

# Seed — real service calls (create_task, create_conversation_service,
# PlatformLinkService.link_account); also marks onboarding complete so specs
# land on the app shell, not onboarding. platform_links ∈ discord|slack|telegram|whatsapp.
curl -sfS -X POST "$API/dev/seed" -H 'content-type: application/json' \
  -d '{"email":"delivered+alice@resend.dev","tasks":5,"conversations":2,"platform_links":["telegram"]}'
# → {"email":...,"user_id":...,"tasks_created":5,"conversations_created":2,"platforms_linked":["telegram"]}

# Delete — teardown (removes user + owned tasks/conversations).
curl -sfS -X DELETE "$API/dev/users/delivered+alice@resend.dev"
```

**Impersonation.** With the bypass active, send `X-Dev-User: <email>` on any request to authenticate as that user instead of `DEV_AUTH_BYPASS_EMAIL` — one running server acts as many users, no restart. An email that resolves to no user **fails loud with 401**: `No GAIA user exists for '<email>' — mint it via POST /api/v1/dev/users`. Mint it (or drop the header) — never work around the 401.

---

## 3. Script the LLM deterministically (`--sim`)

Under `mise dev --sim` (one switch: `GAIA_SIM_MODE=1`, read by settings — every LLM factory resolves to the stub; real keys in `.env` stay untouched and unused), the model is replaced by `tools/llm-stub` — an OpenRouter-wire-compatible server that scripts from the **newest user message carrying directives** (the graph appends context slots as trailing user messages; the stub skips them) and emits them in order (`tools/llm-stub/directives.py`, `wire.py`). No scenario files, no cost, fully deterministic.

**When to use sim mode** — verifying plumbing, not intelligence: does a tool call flow comms → executor → real tool → Postgres; does the SSE stream shape render; does a bot/Playwright flow work end to end; any test that must pass identically every run with no credentials.
**When NOT to use it** — anything judging real model behavior: prompt changes, tool-selection quality, response tone/format, memory extraction quality, model regressions. The stub does exactly what the directive says and nothing else, so "the agent chose the right tool" is meaningless under sim. Use `mise dev --agent` with real keys for those, and expect nondeterminism.

```text
[[tool:<name> <json-args>]]   one scripted tool call — repeatable, ordered
[[say:<text>]]                the final assistant reply — at most one, terminal
[[fail:<message>]]            break the final call after streaming the say text
[[wait:<ms>]]                 hold the next step (tool call or reply) this long
[[pace:<ms>]]                 stream the say text one word per chunk, this far apart
```

- A message with **no** directives → the canned reply `ok (llm-stub)`.
- Only agent turns (streamed, with tools) run your script. Background calls (memory extraction, follow-up actions, titles, compaction) get a neutral, schema-valid answer (`tools/llm-stub/background.py`), so a scripted tool runs once per turn and those helpers log no errors.
- The stub is stateless: each call it counts the tool-call turns already in the request and emits the next pending directive, then the `say` text once all tools are consumed.
- **Malformed directive JSON → HTTP 500** echoing the bad directive (fail loud) — e.g. `[[tool:foo {bad}]]`. Fix the JSON; don't retry blindly.
- GAIA's two-agent front door is handled automatically: a directive naming an executor-only tool becomes one `call_executor` hand-off that replays the whole script to the executor. Keep one script to one agent level (don't mix comms-only tools like `add_memory` with executor tools).
- The bigtool executor is also handled automatically: a scripted tool that isn't bound yet triggers a `retrieve_tools(exact_tool_names=[...])` call first — invisible to your script; the stub's stdout logs every request (`[llm-stub] roles=[...] directives=N script_msg=...`) when you need to debug a run.
- **Nesting works.** A tool directive's args end where its JSON value ends, not at the first `]]`, so args may contain a literal `]]` — including a whole nested directive, at any depth. That is how you script a hand-off: `[[tool:handoff {"subagent_id":"gmail","task":"[[tool:GMAIL_FETCH_MESSAGES {\"max_results\":3}]]"}]]`. JSON-encode the args (`json.dumps`) and the escaping takes care of itself.
- **Limitation:** a `[[say:…]]` body is plain text and ends at the first `]]`, so say text cannot contain that sequence. Put nested scripts in tool args.
- **A directive opened but never closed → HTTP 500**, not a silent fall-through to the canned reply.
- **Timing.** A wait belongs to the next tool directive after it, or to the reply when no tool follows; waits add up; a non-integer or negative count → HTTP 500. Each tier waits only on steps it emits itself: comms forwards executor tools at once and the executor waits on them, so `[[tool:create_tasks {"tasks":[{"title":"a"}]}]] [[wait:10000]] [[tool:create_tasks {"tasks":[{"title":"b"}]}]] [[say:Done]]` gets a quick reply and keeps background work running ~10s between the two to-dos — the window to send a second message into. A wait before the say is honoured by every tier that says it. `[[wait:3000]] [[say:hi]]` holds the first model output; `[[pace:200]] [[say:a long reply]]` streams it slowly for a mid-text send.
- **Results are re-voiced.** A result payload (`<executor_result>`, `<executor_error>`, `<browser_*>`) handed to a tier after its newest script is answered with its own text, so a background run's result bubble reads the executor's say text.

Example message that files a to-do then replies: `add a to-do [[tool:create_tasks {"tasks":[{"title":"buy milk"}]}]] [[say:Added it.]]`

Stub knobs: `LLM_STUB_PORT` (default 9797) / `LLM_STUB_HOST` (default 127.0.0.1) on the stub process; `OPENROUTER_BASE_URL` on the API to point at a non-default stub address. The stub's own unit tests: `uv run --frozen --isolated --only-group harness pytest tools/llm-stub -q`.

---

## 4. Drive the REST/SSE API directly

All routes under `/api/v1`. Under the bypass, add `-H 'X-Dev-User: <email>'` to act as a specific seeded user; omit it to be `DEV_AUTH_BYPASS_EMAIL`.

**Chat (send a message, follow its events).** `POST /api/v1/conversations/{id}/messages` (`app/api/v1/endpoints/conversations.py`). Body is `SendMessageRequest` (`app/models/conversation_send_models.py`): a client-minted `message_id` (a resend is a no-op) and `text`; the conversation id is client-minted too and is created on its first message. It returns 202 with the message's `seq`; the reply arrives on the conversation's events stream and **persists to Postgres whether or not anyone is listening**.

```bash
CONV=$(uuidgen)
curl -s -X POST "http://localhost:${API_PORT:-8000}/api/v1/conversations/$CONV/messages" \
  -H 'content-type: application/json' -H 'X-Dev-User: delivered+alice@resend.dev' \
  -d "{\"message_id\":\"$(uuidgen)\",\"text\":\"[[say:hello from sim]]\"}"
curl -sN "http://localhost:${API_PORT:-8000}/api/v1/conversations/$CONV/events?after=0" \
  -H 'X-Dev-User: delivered+alice@resend.dev'
# SSE `data:` lines are ConversationEvent frames: a `screen`, then `screen_insert`/`screen_patch`
# items and reply deltas. The reply is done once its item carries an `outcome`.
```

- Resume: `after=<seq>`, the `head` of the last item frame read, opens on only what changed since.
- Stop: `POST /api/v1/conversations/{id}/stop`.

**Tasks.** `GET /api/v1/tasks` (list), `POST /api/v1/tasks` (create; `"assignee":"gaia"` for one GAIA does), `POST /api/v1/tasks/{id}/runs` (run it now) (`app/api/v1/endpoints/tasks.py`):

```bash
curl -sfS "http://localhost:${API_PORT:-8000}/api/v1/tasks" -H 'X-Dev-User: delivered+alice@resend.dev'
curl -sfS -X POST "http://localhost:${API_PORT:-8000}/api/v1/tasks" \
  -H 'content-type: application/json' -H 'X-Dev-User: delivered+alice@resend.dev' \
  -d '{"title":"from curl"}'
```

**Verify it landed — check Postgres, not stdout.** The API's database is the one `POSTGRES_URL` names: `gaia_wt<offset>` in a linked worktree (`.env.worktree`), `postgres` in the main checkout (`apps/api/.env`). The dev compose runs it in the `postgres` container and the host has no `psql`, so query through the container. Resolve the user id from the mint/seed response, then:

```bash
# this shell may not have .env.worktree loaded (mise loads it only for tasks)
[ -f .env.worktree ] && set -a && . ./.env.worktree && set +a
DB="${POSTGRES_URL##*/}"; DB="${DB:-postgres}"
docker exec postgres psql -U postgres -d "$DB" -Atc \
  "select count(*) from tasks where user_id = '<USER_ID>'"
# chat persisted → the newest conversation and its entries exist:
docker exec postgres psql -U postgres -d "$DB" -c \
  "select id, description, created_at from conversations where user_id = '<USER_ID>' order by created_at desc limit 1"
docker exec postgres psql -U postgres -d "$DB" -c \
  "select count(*) from conversation_entries where user_id = '<USER_ID>'"
```

Tables and columns are in `apps/api/app/db/tables/`; in a native sandbox (no Docker) run the same SQL with `psql "$POSTGRES_URL"`.

---

## 5. Drive the executor in isolation

The full chain is comms → executor. §4's send always enters at comms; this dev-only route (same mount gate as the rest of `/dev`, §2) enters at the executor, so you can test it without scripting the comms hop above it. Integrations, including MCP servers, are activated inside the executor with `activate_integration`; there is no per-integration subagent to enter. Responses are plain JSON — the agent's final message — not SSE.

```bash
# run the EXECUTOR directly (skips comms entirely)
curl -sfS -X POST "http://localhost:${API_PORT:-8000}/api/v1/dev/executor" \
  -H 'content-type: application/json' \
  -d '{"email":"delivered+dev@resend.dev","task":"[[tool:create_tasks {\"tasks\":[{\"title\":\"direct\"}]}]] [[say:Done.]]"}'
```

- Runs reuse the exact production preparation (`prepare_executor_execution`), so a direct run cannot drift from what comms hands the executor.
- Response `{user_id, conversation_id, thread_id, agent, message}` — `message` is the final text to assert on; verify side effects in Postgres (§4).
- Multi-turn: pass the returned `conversation_id` back on the next call — the derived agent thread is reused, so the executor keeps its history.
- Sim directives (§3) work unchanged in `task`; under `--sim` the executor's `retrieve_tools` hop is handled automatically, same as via chat.
- Failures are loud: unknown email → 404 naming the mint fix.

---

## 6. Drive the browser

Every page load is already authenticated (§2), so there is no login step — just navigate and act.

**Interactive / exploratory → agent-browser.** Install with `npm i -g agent-browser && agent-browser install` — a Rust CDP daemon + MCP server with accessibility-tree snapshots, stable element refs (`@e1`), and persistent encrypted profiles. Snapshot → act on the stable element ref → assert. Run `mise dev --agent` (or `--sim`), open `http://localhost:${WEB_PORT:-3000}` (your worktree's `WEB_PORT`), and verify against a snapshot/screenshot before claiming a UI change works. (chrome-devtools MCP is the alternative when you need console/network introspection.)

**Repeatable / scripted → e2e.** The suite lives at the repo root (`e2e.config.ts`, `tests/**/*.e2e.ts`); read `.agents/skills/e2e/SKILL.md` before writing one. Start the stack in another terminal (`mise dev --sim`, or `mise dev --agent` for a real LLM) — the task does not boot it.

```bash
mise e2e:agentic          # the whole e2e suite against the running stack
mise e2e:web:screen       # the chat-timeline screen family (needs the ARQ worker)
pnpm exec e2e run tests/flows/<journey>.e2e.ts
```

- The dev user is `DEV_USER`; the CI lane mints and seeds it through the dev API. Locally, `mise dev --sim` seeds it. Do not run `mise seed` for the CI lane.
- Chat-timeline tests are tagged `screen` and run on the merge queue, not the PR lane. User flows are `agent.act` steps that replay from the committed `.e2e/cache`; neither CI nor a local run calls the model. After changing a flow's UI, record that one test with `mise e2e:record <file>:<line>` (capped per day) and commit the cache.
- Selfhost journeys are `tests/selfhost/` with `e2e.selfhost.config.ts`; the built-worker smoke is `e2e.worker.config.ts`. Ports honor `WEB_PORT` / `API_PORT`.

---

## 7. Drive bot conversations (`gaia-sim`)

`gaia-sim` (package `@gaia/bot-harness`, `apps/bots/harness`) is a fifth `BaseBotAdapter` that runs the **real** shared bot pipeline against the running API while emulating a platform's real limits/converters, and writes a JSONL transcript you assert on. It exercises platform-link, streaming, splitting, and formatting paths without a real Telegram/Slack/WhatsApp connection.

Run it via the nx `sim` target (or `pnpm --filter @gaia/bot-harness dev`). The one-shot `send` mints + links the dev user for you (`POST /api/v1/dev/users` + `/dev/seed`) — no separate `mise seed` needed — then injects the message as `dev-<platform>-<userId>`:

```bash
# one-shot: mint+link the dev user, inject one message emulating a platform,
# print the JSONL transcript (and write it to --out)
pnpm nx run bot-harness:sim -- send --emulate telegram --user "$DEV_USER" --out t.jsonl "remind me tomorrow"

# multi-turn YAML scenario with transcript assertions (exits non-zero on failure)
pnpm nx run bot-harness:sim -- run apps/bots/harness/scenarios/plain-reply.yaml --out run.jsonl
```

**For real behaviour, use real Telegram.** `gaia-sim` proves plumbing; to see what a person sees with the real model, run the local API, the ARQ worker and the real dev bot (`scripts/dev/infisical-run.sh pnpm --dir apps/bots/telegram exec tsx src/index.ts`, one instance at a time or Telegram answers 409), then message it from a real account. On the founder's Mac that is `uv run --with telethon python ~/.local/share/gaia-tg/tgsend.py send "..."` / `replies --wait 60` / `last 10` (its README says how it logs in; it only talks to the dev bot). Start each test with `/new`: memory from an earlier run on the same user changes the answer.

Flags (see `apps/bots/harness/src/cli.ts`):
- `send`: `--emulate <discord|slack|telegram|whatsapp>` (required), `--user <email>` (required), `--out <file>` (optional), `--api <url>` (optional; default `$GAIA_API_URL` → `http://localhost:${API_PORT:-8000}`), `--channel <id>` (optional). The message is the trailing positional arg.
- `run <scenario.yaml>`: `--out <file>`, `--api <url>`. Scenario schema lives in `apps/bots/harness/src/scenario.types.ts`; starters are in `apps/bots/harness/scenarios/` (`plain-reply.yaml`, `tool-call.yaml`, `multi-turn.yaml`).

Details:
- `--emulate <platform>` pulls that platform's real `PLATFORM_LIMITS` / `STREAMING_DEFAULTS` / markdown converter from `libs/shared/ts/src/bots/` — the only residual is a conformance-locked `supportsEdit` map (`apps/bots/harness/src/emulation.ts`).
- Requires the same `apps/bots/.env` a real bot uses (`GAIA_API_URL`, `GAIA_BOT_API_KEY`, `FRONTEND_URL`, `BOT_LOG_HASH_SECRET`) and a running API (real LLM, or the `--sim` stub via §3). Set `RABBITMQ_URL` to record proactive `outbound-delivery` events through the real outbound consumer (a loud warning prints when it is unset).
- Transcript is JSONL events (`inbound`, `send`, `edit`, `typing`, `ephemeral`, `rich`, `split`, `outbound-delivery`, `reaction`) with final rendered payloads — assert on that, not on logs. Types: `apps/bots/harness/src/transcript.types.ts`.
- A scenario turn is one `send` or a `burst` of messages at `afterMs` gaps, sent without waiting for each other's replies; every platform posts each one at once and the turn ends once the conversation is idle with every reply shown. Inbound events are recorded on arrival. Order assertions: `delivered` (every message's final text in first-appearance order, proactive deliveries included), `bubbles` (the same without proactive deliveries) and `reactedTo` (which inbound positions got a reaction). Example: `scenarios/burst-during-work.yaml`.
- A golden conformance suite (`apps/bots/__tests__/harness/conformance.test.ts`, wired into `mise test:bots`) drives the harness and the real adapter with only the SDK faked and fails CI if their output diverges. WhatsApp webhook replay lives in `apps/bots/__tests__/whatsapp/webhook-replay.e2e.test.ts`. See `apps/bots/CLAUDE.md`.

---

## 8. When something misbehaves

Read logs with the **`reading-gaia-logs`** skill (wide events, where logs land per mode, Loki/LogQL, LangGraph/Langfuse, bot logs). Common surfaces you'll hit while driving:

| Symptom | Meaning | Fix |
|---|---|---|
| `401 … mint it via POST /api/v1/dev/users` | The bypass/`X-Dev-User` email has no user (fail-loud, by design). | Mint it (§2) or drop the `X-Dev-User` header. |
| Dev routes 404 (or the web app shows a login screen) | Bypass off — you booted a bare `mise dev` (real login), or `ENV != development`. | Add the flag: `mise dev --agent` / `--sim` (or `mise dev:vm --agent`). |
| Boot aborts: "refusing to enable the dev auth bypass / sim mode with ENV=production" | You passed `--agent`/`--sim` with `ENV=production` (`scripts/dev/assert-not-prod.sh`, by design). | Set `ENV=development` for local driving, or drop the flag. |
| `JuiceFSUnavailable` on a native boot (`mise dev --agent` / `--sim` / bare `dev`) | Native host has no FUSE mount — expected for workspace v2 / file / artifact / sandbox paths. | Switch to `mise dev:vm` (add `--agent` for zero login). Never stub/silence the mount check. |
| Stub returns HTTP 500 echoing a directive | Malformed `[[tool:… <json>]]` args (or a literal `]]` inside them). | Fix the JSON in the message (§3). |
| Telegram `409 Conflict` | Same bot token running twice (dev + Docker, or two worktrees). | Run one instance only — see `parallel-worktrees` + `apps/bots/CLAUDE.md`. |

---

## 9. The full testing map

Every way to test or simulate GAIA, in one table — this skill covers the live-stack rows in depth; the others are pointers so nothing is invisible.

| Surface | Command | Docs |
|---|---|---|
| Chat via comms (full chain) | `curl POST /api/v1/conversations/{id}/messages` + `/events` (§4) | this skill |
| Executor directly | `curl POST /api/v1/dev/executor` (§5) | this skill |
| Browser (scripted) | `mise e2e:agentic` (§6) | this skill, `tests/` |
| Bots (emulated platforms) | `pnpm nx run bot-harness:sim -- send\|run` (§7) | this skill, `apps/bots/CLAUDE.md` |
| Deterministic LLM | `mise dev --sim` → directives (§3) | this skill, `tools/llm-stub/` |
| Python unit (mocked infra) | `mise test:python:unit` | `apps/api/CLAUDE.md` |
| Python full suite vs live services | `mise test:python:real` (local) / CI `test-python` | `apps/api/CLAUDE.md`, `.github/CLAUDE.md` |
| Python e2e tier (incl. device-bridge black box) | `nx run api:test:e2e` | `apps/api/tests/CLAUDE.md` |
| TypeScript tests | `mise test` / `mise test:bots` / `mise test:cli` | `apps/bots/CLAUDE.md` |
| LLM stub's own tests | `uv run --no-project --with pytest pytest tools/llm-stub -q` (§3) | this skill |
| Parallel branches | `wt switch -c …` + per-worktree ports | `parallel-worktrees` skill |
