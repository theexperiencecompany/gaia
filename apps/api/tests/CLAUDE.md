# API Test Conventions

One doc, read before writing any test. Enforcement lives in the lints and `tests/meta/` invariants — this is the *why*, not the full rulebook.

**What we coded should work — prove it.**

## Tiers

| Tier | Where | Needs to run | Add a test there when |
|---|---|---|---|
| Unit | `tests/unit/` (mirrors `app/`) | nothing — mocked, hermetic, no I/O | new service fn → `unit/services/`; new endpoint → `unit/api/` |
| Integration | `tests/integration/` | nothing — real production code, mocked infra | wiring between components, full request cycle |
| Chromium render | `tests/integration/render/` | Playwright's Chromium shell (`playwright install chromium-headless-shell`; the integration slice installs it) | what a server-side render (edition image, PDF) draws, through the process browser its conftest shares across the package |
| Real-infra | `tests/integration/real/` (incl. `real/memory/`) | Docker + `USE_REAL_SERVICES=1` — the `real_services` mark (`tests/real_services.py`) fails a test when opted in but Postgres/Redis is unreachable, and otherwise skips it with one summary line | behavior only provable against real Postgres/Redis |
| Browser stack | `tests/integration/real/browser/` | the real-infra services plus Chrome (`CHROMIUM_BIN` or `google-chrome`), `OBSCURA_BIN` and the self-host Caddy (`CADDY_BIN` or `caddy`); a missing binary fails, never skips | a browser promise a user sees end to end: one answer, a stop, a handoff, a secret kept, an engine or worker death |
| Contracts | `tests/contracts/` (Postgres repositories in `tests/contracts/postgres/`) | real Postgres + Redis | repository contract changes (never mocks) |
| E2E | `tests/e2e/` | real compiled graphs + fake LLM (`_harness/`), offline | user journey through the compiled graph |
| Stress | `tests/stress/` | none — in-process fakes, no sleeps | race/retry/idempotency invariants |
| Meta | `tests/meta/` | nothing | import fences, architecture invariants |
| Live opt-in | `tests/composio/`, `tests/model_onboarding/`, `tests/connector_runners/` | real credentials | composio creds; model capability checks (bills tokens); connector runners on real E2B and local docker |

A bug ships a failing-then-passing test in the *natural* file for the tier that catches it, named `test_<subject>_<issue>.py` (e.g. `test_run_stop_4921.py`).

## Quality bar

1. **Can it fail?** If deleting a line of product code can't make it red, it's theater.
2. **Behavior, not implementation.** Assert outcomes and contract, never internal call order.
3. **Includes the failure path.** The error branch is behavior too.
4. **Not a duplicate.** If a tier already proves it, extend there — don't re-prove it in a new file.
5. **No theater.** Never mock the thing under test — mock its seams (repositories, clients). A caller mocking a service means that service's logic has never run: un-mock it instead. Call it the way the app does: `inspect.unwrap(fn)` or `fn.__wrapped__` also skips the mutation run's copy, so every mutant in it survives (for a `@Cacheable` function, use the `fake_redis` fixture).
6. **Deterministic.** No real sleeps, no wall-clock races, no machine-speed dependence.
   The one exception is the browser stack, where real processes and a real engine do
   the work: it waits only by polling a condition against a deadline that fails with
   what it waited for (`_stack/` and the scenarios' `_until`), never a fixed sleep.
7. **No LLM-prose asserts.** Assert on structure, tool calls, and state — never on generated sentence text.

## Run it

| What | Command |
|---|---|
| Hermetic default (no Docker, no network) | `nx test api` — every tier that runs offline; real-infra/contracts/HIL skip at collection |
| Real-infra tier (docker compose up + opt-in) | `nx run api:test:real` — `tests/integration/real/` + contracts + HIL e2e |
| Specialized | `nx run api:test:stress` · `nx run api:test:meta` · `nx run api:test:composio` |

`mise run test:python:hermetic` and `mise run test:python:real` mirror the two
tiers. Fast-suite invariant: the hermetic default must finish within the budget
of the CI `test-python` `unit` slice (~4 min); never slow it down — real-infra
behavior belongs in `test:real`, not in the default run.

## Structure

- **AAA**: arrange, act, assert — one behavior per test, in one paragraph.
- **Naming**: mirror the module under test; bug regressions carry the issue number.
- **Bug regressions carry `@pytest.mark.regression`.** CI re-runs the marked
  tests a PR *adds* against the base revision and fails if any of them PASSES
  there — a test that is green without its fix does not pin the bug it claims
  to. Mark only the tests that go red without the fix, not the whole file; the
  gap-fill tests alongside them legitimately pass on base. Once merged, a marked
  test stays marked and is not re-proven by later PRs that touch the file.
- **The mark needs a module that exists on base.** The lane counts an ERROR as
  "did not prove anything", not as proof — a test that never reached its
  assertions shows the harness broke, not that the bug is caught. So the mark
  works when only a *symbol* is new (the `AttributeError` fires inside the test
  body and registers as a FAILURE), and breaks when the whole *module* is new
  (the file cannot be imported on base, so it fails at collection and the lane
  rejects it). Tests for a brand-new module are gap-fill: leave them unmarked.
  The two cases look identical until CI fails, so check with
  `git cat-file -e origin/master:<path>` before reaching for the mark.
  The harness is different: the lane runs this branch's `tests/` tree, but a
  conftest, `tests/helpers.py` or `tests/factories.py` importing a name new on
  this branch is replaced there by the base's own version. A marked test that
  needs a fixture only the new version has then errors. Reproduce the lane with
  `bash scripts/ci/pytest.sh regression-proof origin/master` before pushing a mark.
- **Hermetic paths**: never hardcode `~` or absolute paths — the `_hermetic_environment` fence owns env (it blanks real credentials at session start); any env a test needs is provisioned by fixtures, not read from the developer's machine.
- **Fixtures catalog** — search before you build:
  - `tests/conftest.py` — env fence, `client` / `unauthed_client` (ASGITransport), `fake_user` / `fake_user_2`, `fake_redis` (per-test fakeredis behind `redis_cache`; any tier whose code path touches Redis without a real-services fixture)
  - `tests/helpers.py` — `create_fake_llm`, `create_fake_llm_with_tool_calls`, auth middlewares, `worker_redis_url` / `worker_database_url`
  - `tests/_harness/worker_redis.py` — `worker_redis`, the async Redis client on this worker's database and Pub/Sub channels; `WorkerRedis.wait_for_listener`, for before a publish
  - `tests/_harness/waits.py` — every way to wait: `until` (poll something outside the loop, with what never came and what was last seen), `quiet` (every other task has run as far as it can), `never` (a provider that hangs), `listened`. The one file that sleeps: `tests/meta/test_no_fixed_sleeps.py` refuses a sleep anywhere else
  - `tests/_harness/loop_clock.py` — `LoopClock`, an event-loop clock only the test moves, for a deadline that must pass at a chosen moment
  - `tests/factories.py` — `make_user`, `make_conversation`, `make_state`, `make_config`
  - `tests/integration_account_factories.py` — `make_integration_account`, `make_integration_record` (kept apart for the same reason; `tests/factories.py` is imported by every unit conftest)
  - `tests/browser_factories.py` — `element`, `form`, `refusal_info` (kept apart likewise, so a base revision without this browser stack can still collect the unit tree)
  - `tests/unit/conftest.py` — `mock_redis`
  - `tests/e2e/_harness/graph_run.py` — `RecordingFakeModel` (`last_chat_messages`, `chat_messages_log`), `CallAllToolsModel`, `comms_graph` / `executor_graph`, `run_graph`, `GraphRun`
  - `tests/integration/real/db_fixtures.py` — `redis_url`, `postgres_url`, `pg_engine`, `real_redis`, `checkpointer_manager`, `pg_checkpointer`, `memory_saver` (registered for the integration, e2e and contract suites). Asking for a store puts the test behind the `real_services` gate
  - `tests/integration/real/conftest.py` — `conversation_owners` (the Postgres users rows behind the conversations a test seeds; each owner's conversations, entries and approvals are deleted after the test) and `make_conversation` (a head plus logged messages)
  - `tests/contracts/postgres/conftest.py` — `pg_engine` (a migrated database emptied per test), `make_user`, `conversation` (a head owned by `UID`) and `log` (the stored conversation log on a fake clock)
- **Copy-from-me scaffolds** live in `tests/_template/` (`_service_example.py`, `_endpoint_example.py`) — underscore-prefixed so pytest never collects them; copy and rename.

## Beside other workers

CI runs four workers at once on one Postgres, one Redis and four loaded vCPUs. A test that
passes alone and fails there has one of these causes, and the harness owns the fix for each:

- **A store another worker uses.** Each worker has its own Postgres database, Redis database
  and Pub/Sub channels, and the app's settings and `os.environ` name them. Never read
  `DATABASE_URL` or `REDIS_URL` in a test (`tests/meta/test_worker_isolation.py` refuses it). A
  test that asked for no Postgres and reaches one fails on `..._test_asked_for_no_postgres_...`.
- **Schema work inside a test.** A worker's database is migrated once, as a release does it,
  LangGraph's tables included. Concurrent index builds wait for every open transaction, so DDL
  beside other tests hangs.
- **A wall-clock budget on a loaded machine.** `unhurried_context` lifts the prompt sections'
  budgets on the tiers with real stores. For a deadline under test, move a `LoopClock`; never
  shorten the deadline and hope the work comes first.
- **Reading before the work is done.** Await the task, the event or the drain
  (`drain_background_runs`, `rig.settle`), or wait with `tests/_harness/waits.py`; a sleep is a guess
  about the machine, and `tests/meta/test_no_fixed_sleeps.py` refuses it.

## Environment & hermeticity

The `_hermetic_environment` session fixture (root `conftest.py`) guarantees no
test can use a real credential: it blanks every env var matching
`(API_KEY|TOKEN|SECRET|_KEY|_SECRET)` at session start — a developer's `.env`
or shell can never leak a live key into a test run, so the suite is
deterministic and can never bill a real API.

Exceptions are explicit declarations, never accidents:

- The harness's own fake values (`WORKOS_API_KEY`, `MCP_ENCRYPTION_KEY`,
  `AGENT_SECRET`) survive by allowlist.
- A live-credential tier declares the keys it legitimately needs by setting
  `HERMETIC_ALLOW_KEYS` (comma-separated) in its conftest at import time —
  e.g. `tests/composio/conftest.py` declares `COMPOSIO_KEY,
  COMPOSIO_WEBHOOK_SECRET`; `tests/model_onboarding/conftest.py` declares
  `OPENROUTER_API_KEY`. Nothing else survives the fence.

Never hardcode real secrets in tests; never read a `~` path (the fence owns
env, fixtures own paths). If a test needs a key, declare it via
`HERMETIC_ALLOW_KEYS` in the tier's conftest — with a comment saying why the
live value is genuinely required.

## Browser automation

Gates, in order: the unit tests of the browser (`tests/unit/services/browser/` and
`tests/unit/browser_host/`), and the browser stack (`tests/integration/real/browser/`, the
`browser` CI slice; `mise test:python:browser`), whose user scenarios are
`test_scenarios_signin.py`, `test_scenarios_tasks.py` and `test_scenarios_stops.py`, and
whose safety promises past them are `test_live_browser.py` and `test_cdp_gate.py`. The stack
runs the API as a process (the executor and its browser tools run there), a Chrome and an
Obscura host (the API's own, so every scenario drives Obscura), each browser_python cell
through the real sandbox runner and browser-use on this machine in place of E2B
(`_stack/sandbox.py`), one fake model server that scripts the executor's calls, and a
two-origin fixture site the hosts may reach through `BROWSER_HOST_ALLOW_PRIVATE_ORIGINS`
(refused in production), puts the self-host Caddyfile in front of the API so a user's live
view and links work only where a deployed proxy forwards them, and judges each scenario on
the Telegram user's transcript as the bot delivered it. Its models are scripted, so it
proves plumbing and promises, never model judgement: the page check's judge answers every
held step as harmless there. `mise eval:browser` runs the same scenarios on the real
models, billed and opt-in, never a CI gate.

Unit tests here carry invariants and regressions only: an owner-checked lease, a final
step refused until approved, a secret typed only on its site, the handoff timeout
message. What a journey proves end to end gets no second unit copy, and a test pinning a
call sequence, a poll count or a line of copy is deleted rather than maintained.

A green suite is not the finish line for a browser change: the browser stack proves the
product's promises with scripted models, and only a real chat on a real platform shows
what real models make of real sites and how cards, shots and handoffs read to a person.
