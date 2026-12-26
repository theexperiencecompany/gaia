---
name: formal-verification
description: >
  GAIA's model checks: TLA+ models of the backend's stateful protocols (tla-py, checked by TLC
  and replayed on the real code), TLA-ts models of web, bot and shared TypeScript, CrossHair
  properties of pure functions, and tla-go models of the CI pipeline, all under verification/. Use when changing code where two
  things can run at once or a step can fail halfway (claims, locks, dedupe, retries, webhooks,
  reminders, payments, approvals, bot delivery, streams), when changing a deploy, a concurrency
  group or a script that cancels or re-runs CI, when a protocol-models, formal-ts,
  python-contracts or ci-pipeline check goes red, when writing a new check from verification/rules/, or for
  "model check", "TLA+", "tla-py", "TLA-ts", "verify this race", "can this run twice".
---

# Formal verification in GAIA

A unit test runs one ordering of events. A model check runs every ordering of a few actors'
steps, with a crash or timeout injected at every step, and proves a rule holds in all of them,
or prints the shortest sequence of steps that breaks it.

## What lives where

| Path | What it is | CI check (job) |
|---|---|---|
| `verification/rules/<area>.yaml` | The catalogue of what "correct" means: one plain-sentence rule per entry, with where it is promised, the code that keeps it, harm and status. Field reference at the top of each file. | none (data) |
| `verification/python-protocols/<area>/` | One backend protocol: `model.py`, `mutants.py`, `conformance.py`. | `protocol-models` (verify-python) |
| `verification/python-protocols/awaiting_founder/<area>/` | A model that fails on a known bug, plus `repro.py`. Not run by CI. | none |
| `verification/python-protocols/harness/` | Scheduler, gated Redis, TLC runner, trace extraction, mutant patching. | — |
| `verification/python-contracts/<area>/*_props.py` | CrossHair properties of pure functions (money, timezones, ids, limits). | `python-contracts` (verify-contracts) |
| `verification/typescript/<area>/*.tla.ts` | TLA-ts models of web, bots and `libs/shared/ts`. | `formal-ts` (ts-build-test) |
| `verification/ci-pipeline/` | Our workflow files and CI scripts, run in every order of merges, pushes, cancels and re-runs (tla-go). | `ci-pipeline` (verify-python, not on PR pushes) |

Tools: [tla-py](https://github.com/theexperiencecompany/tla-py) (PyPI `tla-python`, pinned in
`apps/api/pyproject.toml`'s `verification` group; docs at tla-py.com),
[TLA-ts](https://www.tla-ts.com/llms.txt) (npm `tla`), CrossHair, [tla-go](https://github.com/theexperiencecompany/tla-go) (pinned in
`verification/ci-pipeline/go.mod`).

## The three files of a protocol check

Copy `python-protocols/effect_claims/` as the template.

1. **`model.py`, the flow and the rule.** Plain Python that tla-py translates to TLA+.
   - Module-level data is the state. Use small fixed domains: two actors (`Literal["r1", "r2"]`), a handful of phases.
   - Each public function is one atomic step of the real code. Each step is one `await` in the real code: a Redis command, a SQL statement, a commit, a call out.
   - The docstring maps every step to its `file:line`. Include a `crash` action, because a process can die at any await.
   - Each zero-argument function returning `bool` is an invariant: the rule, in code.
   - State in the docstring what is deliberately not modelled (a TTL, a lock that serialises runs).
2. **`mutants.py`, proof the check can fail.** Each `Mutant(change, text, becomes, breaks)` rewrites one line of the model to break one rule. `check.py` fails unless TLC reports exactly that invariant. Write one mutant per invariant at minimum. A check never seen red is not a result.
3. **`conformance.py`, proof the model is the real code.** `replay(behaviour)` runs the real GAIA functions under the harness scheduler and must take the same steps in the same order the model did, for every behaviour TLC explored. Real code runs for real. Only the seams are stubbed (`resolve_tool`, an LLM call, an HTTP client), and each stub parks at a gate so the model's step lands where the real `await` is.

### Redis, Postgres and other dependencies

- **Redis:** `harness.stores.gated_redis(scheduler)` gives the code a fakeredis whose every command parks as a step named `redis.<command>`. Its contents are part of the checked state and are reset between replays.
- **Postgres:** `harness/postgres.py` gates the three calls every repository statement and unit-of-work end goes through (`execute`, `commit`, `rollback`), as steps named like `pg.insert processed_webhooks` / `pg.commit`.
  - It runs against a real migrated Postgres (the test-services lane), so locking is Postgres's own.
  - A waiter shows as `blocked: <operation>`.
  - The injected faults are a killed backend before a statement and a timeout after it.
  - Its docstring is the how-to; `payments_webhook_claim` is the worked example.
- **Inputs (HTTP, LLM, Composio, the clock):** these need no fake. Stub the call at its seam and make each outcome (success, failure, timeout) a choice in the model. Only a dependency that holds shared state needs a stand-in.

## Writing a new check

1. Pick a rule from `verification/rules/` with `status: unchecked`. If the rule you need isn't there, add it, with a `source` that shows the code or a doc promises it. Never model a guess.
2. Read the real code path end to end and list every `await` between the actors' first and last step. That list is the model's actions.
3. Write `model.py`, then run `--area <name>`. If the model fails on today's code, you found a bug or a wrong model. Prove which with `repro.py` against the real functions before saying "bug".
4. Write the mutants and see each one caught.
5. Write `conformance.py` and see it pass. Then break the real code once, for example by dropping `nx=True` from the claim, and see conformance fail. Revert the break.
6. Keep each model under ~30 s. Shrink domains (fewer actors, fewer outcomes) before adding time.
7. Set the rule's `status` in its YAML, and add any new `apps/api` input files to the target's inputs if they aren't covered.

**A real bug** goes to `awaiting_founder/<area>/` as the failing model plus `repro.py`, with the printed repro output in the PR. Report it to the founder. Never fix product code from a model finding without the founder's go: the fix needs its own PR with a failing-then-passing test. That test is usually this model, moved out of `awaiting_founder/`.

**CrossHair** (pure functions: no I/O, no time): a `*_props.py` file of plain functions with `assert` postconditions over typed arguments. Prove it can fail by mutating the product function once, temporarily.

**TLA-ts** (TypeScript): models are `*.tla.ts` files importing the real module.
- It cannot load logic that lives inside React hooks, or modules that import sockets, `fs`, axios or `http2`.
- The fix is a product change: extract the pure logic, or inject the dependency. That needs the founder's go.
- Never copy the logic into the model.

## Running

```bash
# Python protocols: one area, or all (Java comes from mise.toml via `mise install`; TLC is fetched and cached)
uv run --frozen --package gaia --group verification python verification/python-protocols/check.py --area effect_claims
pnpm nx run verification-python-protocols:check
pnpm nx run verification-python-contracts:check
pnpm nx run verification-typescript:check
```

A bare `check.py` checks everything. The two Python nx targets narrow to the change
(`--changed-for`), a local run against `origin/master` included:

- `protocol-models` replays every area on the real code, and runs TLC only for areas whose
  `model.py` or `mutants.py` changed; any other change under `verification/`, to a lockfile or
  to config runs TLC for all.
- `python-contracts` checks only the property files whose import closure (read from the AST)
  holds a changed file.

These are heavy: TLC starts JVMs (up to 4 at once, `-Xmx1g` each), and the replays import the
whole app. Run them on the M4 or the home server, never on the laptop (see `remote-heavy-runs`).

**Cost on 4 cores of the home server (2026-12-22, loaded machine):**
- `protocol-models`: 1 m 30 s to 3 m for every area, 50 s to 1 m 40 s when no model changed.
- `python-contracts`: 2 m 20 s to 2 m 40 s for every file, 35 s to 1 m 20 s narrowed.
- `formal-ts`: about 2 m 40 s on a 4-core runner beside the TypeScript tests (2026-12-23), one model per core.

Each runs only when nx says its inputs changed, inside a job that already runs, so it adds little wall time. One area takes about 40 s and about 600 MB of Python memory on the M4.

## When your change turns a check red

`check.py` prints one block per failure. There are three shapes:

```text
BAD effect_claims conformance: 236 behaviours on the real code
FAILED effect_claims / conformance
after step 1, start('r1', 'account_refused'): r1's next step: model has 'redis.set_nx', the real code has 'redis.set'
behaviour:
  1. start('r1', 'account_refused')
  2. crash('r1',)
  ...
```

- **conformance (shown above):** your code no longer takes the steps the model describes. That output came from removing `nx=True` from `EffectClaim.take`. Either your change broke the protocol, so revert or fix it, or the protocol changed on purpose. In that case, update `model.py` to the new steps and rerun. TLC then decides whether the rule still holds.
- **model violated:** TLC prints the shortest step sequence that breaks the invariant. Read it as a story: which actor did what, in what order, and where it crashed. That sequence is the bug.
- **mutant not caught:** the model got weaker. An invariant no longer guards what it claims. Fix the model, never the mutant.

Never weaken an invariant, delete a mutant or move a model to `awaiting_founder/` to get green. Changing what "correct" means is the founder's decision.

## CI pipeline

`verification/ci-pipeline/` reads the real `.github/workflows/*.yml` (`gha/`: needs, `if`,
concurrency groups, reusable workflows, cancels, re-runs) and runs the real `runner.py`,
`deploy.sh` and `changes.sh`, one GitHub request at a time against a simulated GitHub (`api/`).
Two models decide what happens around them:

| Model | Rules |
|---|---|
| `deploys/` | The newest merge ships or its run says it did not; production never goes back, is never cut off mid-write and is never written without a green gate; no deploy of a commit master has left; no red run without a failed check |
| `verdicts/` | Every PR's newest commit and every batch in the queue gets a green gate for the base it lands on; CI's own scripts never crash |

```bash
python3 verification/ci-pipeline/check.py            # what CI runs, about 2 min on 4 cores; needs Go
python3 verification/ci-pipeline/check.py --history  # 9 past incidents, each on the commit before its fix
python3 verification/ci-pipeline/check.py --long     # today's pipeline, 20 min a search
```

- **`FAILED deploys …`:** read the printed steps as a story. Either your change has that bug, or the model doesn't know something you changed. A job that is new, renamed or gated on a new `detect` output is taught in `slow`, `step` or `detect` in `deploys.go`.
- **`MISSED …`:** the bug was put back and no rule noticed. The model went blind; fix the model, never drop the entry.
- **"no longer contains …":** the line `check.py` undoes has moved. Point the entry in `BUGS` at whatever prevents that bug now.
- **A new CI incident:** add it to `BUGS` (undo its fix) and see it caught before the fix lands.
- **The simulated GitHub is where false alarms come from.** Before calling a finding a bug, check the behaviour it needs against the live API or in `gaia-mq-sandbox`, and note the evidence beside it (`// Live:`).

The merge queue has its own models beside its code, in the gitea-mq fork's `verify/`.

## Scanning GAIA for bugs (one agent per folder)

Follow tla-py's method, https://tla-py.com/finding-bugs/, exactly.
GAIA adds four things:

- **Boot the app offline.** Start every model with
  `sys.path.insert(0, "apps/api")` then `import tests.offline_env`, before importing `app.*`.
- **Command:** from the repo root,
  `LOG_LEVEL=ERROR uv run -q --frozen --package gaia --group verification tla-py --engine python <model.py>`.
- **Where it runs:** the M4 or the home server, in a worktree of your own:
  `git worktree add --detach ~/disc-<name> origin/master`. Never on the laptop. Remove the
  worktree when you're done.
- **Known bugs** are in the founder's findings list. Check it before reporting, so nothing is
  reported twice.

Write the findings to a file and send them to the founder. Never fix or commit from a scan.
