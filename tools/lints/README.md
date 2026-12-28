# Custom Python lints (`tools/lints/`)

Mechanical enforcement of the `apps/api/CLAUDE.md` rules that ruff has no rule
for. Plain-Python AST checkers, stdlib only, one file per rule plus a shared
runner. They run in the `static-python` CI job and the api pre-commit config.

```bash
# Run against the API app tree (exits non-zero on any violation or crashed rule).
# Needs Python 3.12+ (the version CI runs) and refuses to start on anything
# older — the rules parse app sources with the running interpreter's `ast`, so
# an older python crashes rules on syntax it cannot parse:
uv run --project apps/api python tools/lints/run.py apps/api/app apps/api/tests

# Unit tests:
uv run --project apps/api pytest tools/lints/test_lints.py -q
```

Each failure prints the rule, why it exists, the offending `file:line`, the exact
remediation, and a link back to the relevant section here.

## Ratchet allowlists

Every rule carries an `ALLOWLIST` of the offenders that predate it, checked into
the rule file with a per-entry reason. The list is a **ratchet**: remove an
entry when you fix its target; never add one. A new violation cannot be
allowlisted away — it must be fixed, which is the point. CI enforces it:
`scripts/ci/baselines.py growth` (the `baseline-growth` check) fails an
allowlist that gains an entry or a raised count, and the `*_baseline.txt`
files below that gain a line.

---

## route-contract

**Rule:** every handler in `app/api/v1/endpoints/` decorated with
`@router.<method>` must call `log.set(...)`.

**Why:** the 3-step route contract (`apps/api/CLAUDE.md` → "FastAPI — Route
Handlers") opens with `log.set()` carrying the user/operation/IDs known at
entry. A handler that never calls it emits a request with no wide-event context,
so the request is invisible to the per-request Loki/Grafana queries.

**Fix:** add `log.set(...)` at the top of the handler with what is known at
entry. This lint only checks step 1 (that `log.set` is called at all) — the full
contract (delegate to a service, `log.set` the result, return `JSONResponse`)
still lives in the prose.

**Allowlist** groups the grandfathered handlers by reason: infra endpoints
(health, favicon), pre-auth OAuth flows (no user at entry), deprecated
endpoints, and operational handlers that are fixable follow-ups.

---

## no-service-classes

**Rule:** a class named `*Service` under `app/services/` must not have instance
methods (methods taking `self`).

**Why:** services are async module-level functions (`apps/api/CLAUDE.md` →
"Service Layer"). A `*Service` class with instance state is a hidden singleton
with injected dependencies — the anti-pattern the rule guards against.

**Fix:** convert the class to module-level async functions, or — if grouping is
genuinely wanted — make every method `@staticmethod` (no `self`).

**Scope:** deliberately the `*Service` naming convention. Connection pools,
registries, watchers, stores and SDK-client wrappers legitimately hold state and
are not named `*Service`, so they are out of scope. Classes whose base is a
data/enum/exception/protocol/ABC type are skipped (a `*Service` ABC is a
polymorphic base, not a stateful service).

---

## wide-events-logging

**Rule:** modules under `app/` must not `import logging` / `from logging import`
or import `loguru` directly.

**Why:** structured logging goes through `from shared.py.wide_events import log`
(`apps/api/CLAUDE.md` → Code Style). That wrapper emits one context-rich
canonical event per request; stdlib logging or bare loguru bypasses it, so those
lines never join the wide event and are invisible to per-request queries.

**Fix:** replace with `from shared.py.wide_events import log` and use
`log.set()` / `log.info()` / `log.error()`.

**Allowlist:** `app/config/sentry.py` alone — it installs the loguru → Sentry
sink and must touch loguru directly. Relative imports (`from .logging import
...`, a local module) are not flagged.

### Reserved wide-event keys

**Rule:** `log.set(...)` / `log.set_ns(...)` / `log.bind(...)` must not write a
key named `time`, `level`, `message`, `logger`, `module`, `line`, or `worker`
(the JSON line's core keys — `_CORE_KEYS` in `libs/shared/py/logging.py`).

**Why:** the JSON sink guarantees core keys always win: a colliding extra field
is re-emitted as `ctx_<key>` instead of corrupting the line's real
level/message. So a reserved key never lands where the caller expects — this
catches the mistake at commit instead of at query time. Applies to the facade
whatever it is imported as (`log`, or an alias like `wide_log`); the sentry.py
import allowlist does not exempt it.

Only setters whose keywords land at the JSON **top level** are checked.
`set_ns` merges its keywords *under* the namespace (so sub-keys can safely be
named `level`, `worker`, …) — for it, only the namespace argument itself is a
top-level write and the only collision candidate.

**Fix:** rename the field to a domain-specific name (e.g. `job_level`,
`source_module`).

### Constant log messages

**Rule:** the message passed to `log.debug` / `log.info` / `log.warning` /
`log.error` / `log.exception` / `log.critical` must be a constant string. The one
interpolation allowed is a leading `{LogTag.X}` prefix — anything else in the
f-string (`{e}`, `{user_id}`, `{len(items)}`) is a violation.

**Why:** a wide-event message is an identifier, not a sentence. Grouping,
alerting and every Loki query key off the literal string, so
`f"upload failed for {user_id}"` shards one event into as many distinct messages
as there are users, and the interpolated value lands in prose where nothing can
query, filter or aggregate it. Applies to the facade whatever it is imported as
(`log`, or an alias like `wide_log`).

**Fix:** keep the message constant and move the data to structured kwargs —
`log.error(f"{LogTag.X} upload failed", error_type=type(e).__name__, user_id=user_id)`.
Exception logs carry `error_type=`; add the ids already in scope. Never pass
secrets or raw user content (tokens, message bodies, email addresses) as a field
— log a count, a length, or a type instead.

---

## sql-boundary

**Rule:** `sqlalchemy`, `asyncpg`, `psycopg` and `psycopg_pool` may be imported only
inside `app/db/` and `app/scripts/`, and so may `app.db.postgresql`'s connection
accessors (`get_db_session`, `get_postgresql_engine`).

**Why:** the Postgres repositories and the unit of work (`app/db/unit_of_work.py`)
are the only path to Postgres. A service
that builds a statement or holds a session splits a table's rules across two
layers and escapes the transaction its caller opened.

**Fix:** call the domain's repository from a `@unit_of_work` function; add a
named finder to the repository when the query you need has none.

**Allowlist:** the memory store, the pre-Alembic tables in `app/models/` and the
services that query them, the readiness probe, and LangGraph's checkpointer pool.
An entry leaves when its domain moves behind a repository; none is added.

---

## dead-columns

**Rule:** every ORM column under `app/db/tables/` is read somewhere and written somewhere in
`app/` outside the table and migration modules (the operational `scripts/` count, and so does
`tools/db-migration` for what it reads by attribute).

**Why:** a column nothing reads is storage for nobody and a column nothing writes is always its
default. Both are carried by every migration, backup and model.

**Counts as written by the database:** a `Computed` or `Identity` column, one with a
`default`/`server_default`/`onupdate`, `created_at_column()`/`updated_at_column()`, and a column a
trigger function in a table module `INSERT`s. **Counts as read:** a column a response schema in
`openapi.json` carries (the client reads it), and a prefix family spelled from a model's fields
(`f"snapshot_{field}"` over `Model.model_fields`, or a module-level `"mcp_"` constant).

**Declared exception:** a column written to record a fact for operators to query, with no code reader, takes `**recorded_fact(Reader.X)` (`app/db/tables/column_kinds.py`) naming who reads it. A column the self-host CLI reads and writes over psql before any app container runs (the `upgrade_steps` record) takes `**cli_owned("<meaning>")`. A column whose last use this release removes takes `**leaving()`, and the next release drops it: migrations run while the old release still serves, and it selects the column by name.

**Fix:** delete the column: its entry in `0002_schema.py`, the model field and the repository code.

---

## repository-mapping

**Rule:** a repository's `document_model` and its `table` describe the same row. Every document
field has a column (a generated column may back a field) or is listed in `composed_fields`, and
every stored column has a field, is composed, or is named by repository code that owns it
(a lease or state column read and written in named methods). `updated_at` and `Computed` columns
belong to the database and need no field.

**Why:** the base repository maps fields to columns by name. A field with no column is dropped on
write; a column with no field is never read back.

**Fix:** add the column, add the field, declare the field in `composed_fields`, or delete what has
no counterpart.

---

## dead-model-fields

**Rule:** every field of a Pydantic model under `app/models/` is read (by attribute or by name)
in a module other than its own, or belongs to a schema a response carries in `openapi.json`.

**Why:** a field nothing reads is validated, stored and shipped for nobody.

**Design exemption:** a model that spells a shape another system or a model owns derives
`WireModel` (`app/models/wire_models.py`): a third-party request body, a webhook payload, a tool's
arguments. Its fields cross the process whole, so no code reads each one.

**Fix:** delete the field and every place that sets it.

---

## table-registry

**Rule:** every module under `app/` that declares a table (a class with
`__tablename__`, or a module-level `Table(...)`) is listed in
`TABLE_MODULES` in `app/db/tables/__init__.py`.

**Why:** `app.db.tables.metadata` is filled by importing the table modules, and
`TABLE_MODULES` is that import list. A table module missing from it is missing
from metadata, so `alembic revision --autogenerate` never sees it, `mise db:check`
and schema parity compare without it, and the contract suite never truncates it.

**Fix:** import the module in `app/db/tables/__init__.py` and add it to
`TABLE_MODULES`.

---

## sql-reserved-words

**Rule:** a column whose name is a Postgres reserved word (`end`, `order`,
`user`, ...) is never named bare in raw SQL: the string argument of
`CheckConstraint(...)`, `text(...)` (any alias, such as `sql_text`) or
`literal_column(...)` in the module that declares the column, including a
module-level string constant passed to one of them.

**Why:** SQLAlchemy quotes a reserved-word column in the DDL it builds, but a
raw fragment reaches Postgres verbatim, so `CHECK (end IN (...))` fails to
parse on the first `create_all` or migration.

**Fix:** build the fragment with `_identifier(column)` from
`app/db/tables/columns.py` (the `one_of` / `each_one_of` / `object_id`
helpers already do), which quotes a name exactly where Postgres needs it.

---

## unit-required

**Rule:** repository writes a function reaches with no slow call between them commit in one
`@unit_of_work` function. Outside a unit each write commits on its own, so a crash
between them leaves half an operation (a todo unpaused but not re-armed, an account
unlinked with its sessions kept).

- A **write** is a public method of a class in `app/db/repositories/` that builds an INSERT,
  UPDATE or DELETE (a sqlalchemy builder under any alias, raw SQL, or an `app/db` helper),
  directly or through its own methods. The repositories are read from disk.
- **Reached** means through any call into `apps/api/app`: module functions, methods on
  singletons, `self` and typed attributes, annotated locals and parameters, return
  annotations, subclass overrides and structural `Protocol` implementers. Abstract and
  Protocol method bodies never run, so only their implementations count.
- A **boundary** splits the writes into separate steps: an awaited call into an outside
  package (model, HTTP, SDK), a sleep or wait, a job enqueue, a publish to the
  conversation's event stream, a blocking read, a try that catches a repository error and
  carries on (its write committed alone), and a call into a helper that may wait on slow
  work (that helper is checked on its own). A coroutine handed to `create_task` or a
  spawner runs elsewhere and is not counted.
- Only one arm of an `if` or `match` runs, a `return`/`raise`/`break`/`continue` ends a path,
  and a loop counts one item. A `@unit_of_work` function counts as one write.

There is no exemption list and no baseline: a flow whose writes must commit separately
has a boundary the rule can see between them, and a false positive is fixed in the
analysis (`_app_tree.py`, `_call_index.py`, `_write_paths.py`, `unit_required.py`), never by a list.

## after-commit-effects

**Rule:** a callback handed to `uow.after_commit(...)` may not reach a job enqueue, an email,
a billing call or a workflow write. An after-commit step lives only in memory and runs once
after the commit, so a crash in between or a step that raises loses it. A step the commit
owes is an outbox row written inside the unit (`app/services/outbox/`); a worker claims it,
retries it with backoff and marks it failed, with an alert, only after every attempt.
`after_commit` stays for what is safe to drop: cache refreshes, live hints, analytics.

- **Reached** means through any app function the callback names: a `partial`, a lambda, a
  nested `def`, module functions, singleton methods and `self` methods, followed to any depth.
- **Forbidden:** `enqueue_job` / `enqueue_worker_job`; the email senders
  (`app.services.email.service.send_email`, `app.services.mail.mail_service.send_email`); the
  billing SDK (`dodopayments`, or `self.client` in a module that imports it); and a writing
  method of a repository in `app/db/repositories/workflow*`.

Fix: write the effect as an outbox payload (`app/models/outbox_models.py`), give it a handler
in `app/services/outbox/effects.py`, and add it with `outbox_repository.add(...)` inside the unit.

## repository-boundaries

**Rule:** the repository layer is the only path to the database. Two checks
(`sql-boundary` holds the third: SQL and connections stay in `app/db/`):

1. Public methods of classes in `app/db/repositories/` are fully annotated with
   no `Any` / `dict[str, Any]`. Underscore-prefixed methods are exempt.
2. The entity-cache helpers (`get_cache` / `set_cache` / `delete_cache` /
   `delete_cache_by_pattern` / `get_and_delete_cache`) are imported only inside
   `app/db/` (the repository `CachePolicy`) and `app/decorators/` (the
   `@Cacheable` / `@CacheInvalidator` machinery). The raw `redis_cache` client
   (locks / rate-limits) is not banned.

**Why:** services reach Postgres through typed domain repositories
(`app/db/repositories/CLAUDE.md`). Rows and dict-shaped documents must not cross
that boundary: that is what keeps ids `str` above the layer, invalidation
automatic, and every returned value a typed model. a type checker cannot catch
all of this (a strict module can still hand a `dict[str, Any]` outward), so the
boundary is held mechanically here.

**Fix:** call the domain repository (`todo_repository.get(...)`); catch the
repository's error types (`RepositoryError` / `AlreadyExistsError` from
`app/db/repositories/errors.py`), never a driver's; annotate public repository
methods with the domain's typed models.

**Allowlist:** check 2 carries a ratchet `ALLOWLIST`: the legitimate NON-entity
caches (aggregate rollups, tokens, external-data / derived-display caches). The
ban is only on hand-caching a repository-managed *entity* behind the repo's back.
Entries are removed as caches retire, never added. Check 1 has no allowlist.

---

## comms-graph-owner

**Rule:** outside `app/services/conversation/comms_runner.py` (the owner: the
conversation runtime's comms runner, which the step drives) and
`app/agents/core/graph_builder/` (which builds and registers the graph but runs
no conversation on it), a module under `app/` must not:

1. name the comms graph: `GraphName.COMMS`, or the string `"comms_agent"` passed
   to `GraphManager.get_graph` / `providers.get` / `providers.aget`;
2. call a comms graph constructor (`COMMS_ENTRY_FUNCTIONS`: `build_comms_graph`,
   `build_comms_agent`);
3. in a module that does either, call `astream` / `ainvoke` / `aget_state` /
   `aupdate_state` or their siblings (`GRAPH_THREAD_METHODS`).

**Why:** the comms graph checkpoints each conversation on a thread whose id is
the conversation id. Two pieces of code running or writing that thread at once
fork it, and one side's messages vanish from the model's memory. The runner is
the one owner, and only the step starts it; this rule stops a second writer
appearing.

**Fix:** run or write the conversation through the comms runner, driven by the
conversation step. Executor and subagent threads (prefixed thread ids,
`GraphName.EXECUTOR`) are not in scope.

**Limitation:** check 3 is syntactic, not data flow: a graph handed to a module
that names neither the symbol nor a constructor is not seen.

---

## harness-hygiene

**Rule:** four static invariants over `apps/api/app/` that guard agent cost, speed,
tracing, and approval safety:

1. **R1** — no `.with_config(...)` inside `__init__` or at module scope. Binding a
   shared model or middleware with `.with_config` captures the active run's callbacks
   and Langfuse trace and streams every later run's tokens into that dead run.
2. **R2** — no `http2=True` keyword argument on HTTP clients (avoids HTTP/2
   single-socket head-of-line stalls under concurrent LLM requests).
3. **R3** — every internal `ToolSpace(...)` in `app/api/v1/endpoints/sandbox_execute.py`
   and every `ToolSpace(...)` in `batch_read_tool.py` / `read_script_tool.py` must pass
   `enforce_hil_policy=True` (and `effect=AllowedEffect.READ_ONLY` in the read-only
   tools) so scripts can never bypass HIL approvals.
4. **R4** — no `"gemini-embedding"` literal or `GEMINI_EMBEDDING_MODEL` import inside
   `app/agents/` or `app/override/` outside the single provider factory
   `app/agents/tools/core/store.py` (keeps hot-path tool retrieval local and zero-latency).

**Why:** each of these four regressions quietly degraded production latency, cost
attribution, or approval enforcement once before.

**Fix:** use `RunnableBinding(bound=model, config=...)` for shared bindings, keep
HTTP/1.1 connection pooling, pass `enforce_hil_policy=True` (and
`effect=AllowedEffect.READ_ONLY` for read-only tools), and keep Gemini embeddings out
of agent hot paths.

**No allowlist.**

---

## ignore-whys

Not an AST rule — a config check on the root ``pyproject.toml``:

```bash
python3 tools/lints/check_ignore_whys.py
```

**Rule:** every escape hatch in the root config must carry a why-comment —
trailing on the entry's line, or in a comment block directly above it:

| source | an escape hatch is |
| --- | --- |
| ``[tool.ruff.lint] ignore`` | a rule switched off everywhere |
| ``[tool.ruff.lint.per-file-ignores]`` | a rule switched off for a path glob |
| ``[tool.ty.rules]``, ``[tool.ty.overrides.rules]`` | a rule held below ``error`` |
| ``[tool.ty.src] exclude`` | files the type checker skips |

Adjacency is strict: a distant group comment does not cover a newly appended
entry. One rationale may still document a short run of siblings by sitting
directly above the first — but each entry must be able to point at its why.

**Why this replaced the old set-ratchet:** a baseline that blocks additions
cannot tell a load-bearing exemption from stale debt, and the stock never gets
re-litigated. An escape hatch WITH a stated why is a decision; one WITHOUT is a
hole. If you cannot state the reason in one sentence, fix the code instead of
exempting it.

---

## suppression-hygiene

Not an AST rule — a stateless scan of every source file:

```bash
python3 tools/lints/check_suppressions.py            # whole tree
python3 tools/lints/check_suppressions.py app/foo.py # scoped
```

**Rule:** an inline suppression may only exist at the offending line, WITH a
written reason on that same line:

```python
builder = create_agent(**kwargs)  # ty: ignore[invalid-argument-type]  # langgraph ships no stubs
result = run(cmd)  # noqa: S603 -- operator-supplied command is the feature
```

```ts
const x: any = load(); // biome-ignore lint/suspicious/noExplicitAny: gallery-only demo
```

A `biome-ignore` names the one rule it silences (`lint/<group>/<rule>`); a
blanket `biome-ignore lint:` or `lint/<group>:` fails, because it hides every
rule in reach, not the one that fired.

The reason states the ROOT CAUSE (upstream typing gap, framework contract,
deliberate choice). Another tool directive (``NOSONAR …``) is not a reason.
The bar is presence; review judges quality.

**There is no baseline and no memory.** Two stateless properties hold the line:

1. HERE — a suppression without a why fails at its exact line.
2. The compilers hunt staleness: ty's ``unused-ignore-comment`` flags dead
   ``# ty: ignore``, ruff's RUF100 flags dead ``# noqa``, and biome emits
   ``suppressions/unused`` for dead ``// biome-ignore`` (gated in CI). A
   suppression that no longer masks anything breaks the build on its own —
   strictly stronger than any growth ratchet, because nothing can rot silently.

This replaces the old count-baseline (``config/suppressions-baseline.json``,
deleted): counting suppressions was always a proxy for "every suppression is
justified" — now the real invariant is enforced directly.

### Staleness watchdog (per-file entries)

Inline noqas clean themselves up via RUF100; config exemptions cannot. The
suppression-hygiene lane therefore also runs:

```bash
python3 tools/lints/check_ignore_staleness.py
```

which re-runs every concrete `per-file-ignores` entry's rule against its file
with only that entry stripped from a temp copy of the config — every other
setting stays exactly as configured — and fails when an entry masks nothing
anymore: delete it. Pattern globs are skipped: they are category policy, not
per-file debt.

---

## plr-complexity-ratchet

Not an AST rule — runs its own `ruff` invocation, so it's a standalone
script/hook rather than something through `run.py`:

```bash
python3 tools/lints/check_plr_complexity.py           # check
python3 tools/lints/check_plr_complexity.py --update  # record the current baseline
```

**Rule:** ruff's `PLR0911`/`PLR0912`/`PLR0913`/`PLR0915` (too many returns /
branches / arguments / statements) are enforced everywhere, but the debt that
existed when they were switched on is grandfathered per file in
`tools/lints/plr_complexity_baseline.txt` — **until a PR touches that file**.
A genuinely new violation (a new file, or a rule an existing file didn't
already have) is never grandfathered, touched or not.

This is deliberately *not* a plain `[tool.ruff.lint.per-file-ignores]` entry:
that silences a rule for the whole file forever, with no way to notice a PR
making an already-flagged function worse. `PLR0911/0912/0913/0915` sit in
`[tool.ruff.lint] ignore` only so the main ruff lane doesn't double-report a
debt this script already owns — they are not actually off.

**Why:** the debt was too large (240 violations across 180 files) to fix in
one pass, but a static exemption never shrinks on its own. Tying the
exemption to "has this PR touched the file" turns each PR that happens to
edit a grandfathered file into the moment its debt gets paid down, without
blocking unrelated work everywhere else.

**One waiver — `@tool` and `PLR0913` only:** a function decorated with
LangChain's `@tool` (bare, called, or attribute form) is exempt from the
argument-count rule. A tool's parameters are the JSON schema the model sees, so
the argument list is the tool's contract, not accidental complexity — collapsing
it into nested objects to satisfy a linter would change what the LLM is asked to
emit. The waiver is per function and per rule: `PLR0911`/`0912`/`0915` still
apply to a `@tool` body, and an undecorated function in the same file gets no
cover from it. Implemented by inspecting the flagged function's decorators in
`check_plr_complexity.py::_is_exempt` — not by a ruff or pyproject exclusion,
which would silence the rule for whole files.

**Fix:** if the violation is new, simplify the function (or, only on the
founder's explicit approval, add it to the baseline with `--update` and write
`# growth approved by <login> on YYYY-MM-DD: <reason>` above the new line —
`scripts/ci/baselines.py growth` fails a baseline that grows without one). If it's grandfathered but your PR touches that file, fix the
violation now and delete its line from the baseline.

**Scope:** on a PR, "touched" is the same `scripts/ci/changes.sh files py`
diff every other lane uses. On a push/full scan (no PR base ref), there is no
notion of "touched" — grandfathered violations stay quiet, same as before.

**Deferral:** a baseline line may carry a third tab-separated field,
`deferred-until=YYYY-MM-DD; <reason>`. While the date is in the future a
touched file's known violation emits a `::warning` annotation naming the
deferral instead of failing; once the date has passed it fails with
"deferral expired — fix or renew with a reason". The reason is reviewed like
any other diff, and `--update` preserves the field.

---

## typed-boundaries

A touch-to-fix ratchet like `plr-complexity-ratchet`, sharing its mechanics
(`_ratchet.py`) and its baseline format:

```bash
python3 tools/lints/check_typed_boundaries.py           # check
python3 tools/lints/check_typed_boundaries.py --update  # record the current baseline
python3 tools/lints/check_typed_boundaries.py --count   # the debt, per rule and directory
```

**Rule:** under `apps/api/app/`, (TB001) no parameter or return annotated
`Any`, `dict`, or `dict[str, Any]` — anything whose keys a reader must guess —
and (TB002) no `value.get("key")` / `value["key"]` read. Reads on a map keyed
by a *protocol* rather than a shape (`os.environ`, `request.headers`,
`query_params`, `path_params`, `cookies`) are fine; `Literal["…"]` is a type,
not a read; a `.get(...)` call used as a decorator (`@router.get("/path")`) is
a registration, not a read. A read on a name annotated with a TypedDict
(a parameter or annotated assignment in the same function or module) is a
declared shape that ty key-checks — Type Safety item 6 — so it is exempt too:
TypedDicts are discovered from `class X(TypedDict)` across the scan, and the
library ones (`ToolCall`, `RunnableConfig`) are named in `EXTERNAL_TYPEDDICTS`.
A TypeVar bound to a TypedDict (`T = TypeVar("T", bound=SomeTypedDict)`) counts
as one within the module that declares it: ty key-checks a read through it
against the bound.
The check is syntactic: a TypedDict reached through an attribute chain or an
unannotated loop variable is still flagged — bind it to an annotated local.

**Why:** a string key is a guess about a shape that nothing checks: a typo
compiles, a renamed field compiles, a key the producer never sets compiles and
surfaces as a `None` three layers away. Every one of the contract bugs this
rule postdates — `improvedPrompt` vs `improved_prompt`, `total_count` never
sent, a `status` no endpoint emitted, `error_code` vs `code` — was a string
key nobody could type-check. The shape belongs in a model at the boundary
(repository, provider client, request body), read once by string there and by
attribute everywhere else; ty then owns every read.

**Fix:** declare the shape — a Pydantic model for anything that crosses a
validation boundary (a document, a provider payload, a request) or a
`TypedDict`/dataclass for an in-process record — and read its attribute. The
`BOUNDARY_MODULES` map in the script names the few files that *are* the
boundary (the error-body parser, the vendored library patches); string
keys are the point there and nowhere else. A new entry there needs a reason
and a review, not a convenience.

**Baseline** `tools/lints/typed_boundaries_baseline.txt`, one line per
(file, rule): a listed file only stays quiet while untouched; the PR that
touches it fixes its violations and deletes the line. Deferrals work as for the
PLR ratchet.
## import-cost

Not an AST rule — it imports the real modules in fresh subprocesses under
`python -X importtime`, so it is a standalone script/hook rather than
something through `run.py`:

```bash
python3 tools/lints/check_import_cost.py            # check (exits 1 over budget)
python3 tools/lints/check_import_cost.py --report   # every module's cost, gates nothing
```

**Rule:** every git-tracked module under `apps/api/app/{constants,config,utils,models}`
must import, ON ITS OWN, inside `MODULE_BUDGET_MS`; the three entry points
(`tests.conftest`, `app.main`, `app.worker`) have their own budgets in
`ENTRY_BUDGET_MS`. "On its own" is literal: each module is imported alone in
a fresh subprocess, so its cost is its own body plus everything it is the
first to import — which is what `-X importtime` reports as the cumulative
column for the root of a lone import.

**Why:** a base-layer module is imported by everything above it, so its cost
is paid by every test session, every worker boot and every CLI start.
`import app.constants.llm` measured 1.6 s and pulled transformers,
langchain_core and langsmith; a constants module must be a leaf. Plugin
autoload and this import graph together were 3.2 s and 2.8 s of a 7.4 s
pytest run that executed 0.24 s of test.

**No list, no baseline.** Nothing here names a package. Which modules are
measured is discovered from `git ls-files`, so a new file is covered the
moment it is committed; how expensive a package is, is measured rather than
asserted. Where a heavy package may be imported FROM is a separate question
and belongs in `[tool.importlinter]`'s layers contract, not in a list here.

**Fix:** the failure prints the most expensive path out of the module —
`app.services.conversation.chat_utils -> app.agents.llm.chatbot (6487 ms) -> ...`. Cut the
first edge. A base-layer module must not reach up into a layer above it, and
a type-only import is still a runtime import in this repo (no
`TYPE_CHECKING`), so move the shared type down rather than importing the
heavy module to name it.

**Noise:** the box runs the test and mutation lanes on the same cores, so a
single slow read is a coin flip. One sweep decides the common case; only a
module that blew its budget is re-measured (`CONFIRM_RUNS`), and the cheapest
reading wins. Re-running the whole sweep three times costs six minutes to
change no answer.

**Status (2026-09-17):** the CI step runs with `--report` and gates nothing.
Measured on the home box, every module under `app/utils` and `app/models`
costs 6-15 s alone, because those layers import upward
(`app.services.conversation.chat_utils` -> `app.agents.llm.chatbot`). Gating today would red
~200 modules on a PR that caused none of them. Drop `--report` from the
`ci:import-cost` target in `tools/ci/project.json` once the layering is fixed —
that is the whole change.

---

## no-silent-fallback

**Rule:** a broad `except` (`Exception` / `BaseException` / bare) may not both stay
silent *and* hand back a falsy stand-in — `None`, `False`, `0`, `""`, `[]`, `{}`,
or falling out of the handler.

**Why:** it makes a total failure indistinguishable from a real empty result at
every call site. This has shipped here more than once: notification search
returned an empty list when the backend was down and rendered as an empty inbox,
and a swallowed `AttributeError` did the same thing one layer below it. The
caller has no way to tell "nothing matched" from "the query never ran".

**Scope** is deliberately narrower than ruff's `BLE001` (1001 findings, mostly
benign top-level safety nets). Three things must all be true to be reported: the
except is broad, nothing in the handler logs or re-raises, and it substitutes a
falsy value. A handler that logs is fine. A handler that re-raises is fine. A
handler that returns a real value is fine.

**Fix:** log why it failed before returning the fallback, or let the exception
propagate. If the empty value genuinely *is* the right answer, catch the specific
exception that means that — `except ValueError` is a decision; `except Exception`
is a blanket.

**No allowlist.**

---

## provider-boundary

**Rule:** only a provider module may build a model client or call a model
provider's endpoint.

- A chat or embedding class of a `langchain_<provider>` package is never called
  directly, in a provider module either: build the class of the same name from
  `app.agents.llm.recorded`. Subclassing one is for `SUBCLASSING_MODULES`.
- A provider SDK's client (`AsyncOpenAI`, `genai.Client`, ...), a provider URL or
  its constant, and a provider API path belong to `RAW_MODULES`.
- A module in `RAW_MODULES` must open `recorded_call`.

**Why:** the `llm_calls` row is written where the provider answers, so a caller
cannot forget it. A client built elsewhere spends money no row records. Until
December 2026 fold summaries, tool digests, document chunk summaries, JEV
decisions and embeddings did exactly that: 14-41% of sampled spend.

**Fix:** take a chat model from `app.agents.llm.client` (`resolve_model`,
`init_llm`). For an API LangChain has no client for, add an operation to the raw
module that owns the provider, inside `async with recorded_call(...)`, and call
that. A new raw module goes in `RAW_MODULES` in the same change.

**No allowlist and no baseline.** Types, exceptions and `isinstance` checks
against a provider's classes are not findings.

## tool-dump-boundary

**Rule:** every `model_dump()` call under `app/agents/tools/` must pass
`mode="json"` literally. A bare call (or any other mode, or `**kwargs`) is
reported.

**Why:** Pydantic's two dump modes have opposite contracts — python mode keeps
native `datetime` objects, JSON mode produces ISO strings — and they differ by
three invisible characters at the call site. Inside the tools tree every dump
crosses into model/SSE text, where python-mode output either crashes stdlib
`json.dumps` (`TypeError: Object of type datetime is not JSON serializable`) or
silently degrades to Python reprs. Issue #917 shipped exactly this:
`search_reminders_tool` returned its serialization error on every call for
months because one tool used a bare dump while the rest of the tree used
`mode="json"`; the unit tests mocked `model_dump()` with plain strings and never
saw it.

**Scope** is deliberately the tools tree only. Service- and repository-layer
dumps legitimately stay in python mode: those dicts persist to Postgres as
timestamptz values, which the scheduler's recovery scans compare on; converting
them to ISO strings would break scheduling silently.

**Fix:** pass `mode="json"`. If a dump under `tools/` genuinely feeds a
database write rather than the model/stream boundary, that logic belongs in the
service/repository layer anyway (see `repository-boundaries`).

**Allowlist:** keyed `<path>::<enclosing function>` with an **audited call
count**, grandfathering thirteen sites whose models the #917 audit verified are
string-only (`ImageData`, `SearchResultItem`/`WebSearchResult`, the calendar
wire models, `TodoLabelCount`) — both dump modes produce identical output
there. The count is the ratchet, not just the entry: a *new* bare dump added to
an allowlisted function pushes its count past the audited number and is
reported, so a historical exemption can never absorb new code. An entry comes
out when its model gains a datetime field and the calls take `mode="json"`;
never raise a count.

---

## timezone-parse-display-only

**Rule:** under `app/`, `Timezone.parse(...)` is called only inside a function
annotated `-> str`. Everywhere else, `Timezone.parse_strict(...)`.

**Why:** `parse` answers UTC, with a warning, for a zone it does not know, so a
rendered label never fails. On a write or a schedule that fallback is a silent
wrong answer: a reminder created with a mistyped zone was stored as `"UTC"`, and
an offset out of range (`+24:00`) scheduled a reminder in UTC. `parse_strict`
reads `None` as UTC and raises on anything it cannot name.

**Scope:** the function's return annotation is the line: a function returning
`str` renders text; any other function computes with the zone. A module-level
call has no enclosing function and is always reported.

**Fix:** call `Timezone.parse_strict(raw)`. If the call only renders a label,
move it into a small function that returns the `str`.

## docstring-content

**Rule:** a docstring states the contract. Ruff's `D`/`DOC` rules (in
`pyproject.toml`) check its shape; this rule checks what is inside:

| Code | Reported when |
| --- | --- |
| DS1 | longer than 6 lines (function), 12 (class), 15 (module) |
| DS2 | any backtick |
| DS3 | RST/Sphinx markup — ` ``x`` `, `:param`, `:returns:`, `:raises:`, `.. note::`, `>>>` |
| DS4 | a `test_*` function/method docstring longer than one line |
| DS5 | a summary that only restates the function name |
| DS6 | an `Args:` entry that only restates the argument name |
| DS7 | a type written inside an `Args:` entry |
| DS8 | an `Examples:` section |

**Why:** a docstring is read by every caller, so every line of narrative in it
is paid for many times over. The patterns above are what 900+ docstrings in
`app/` had accumulated: pasted PR descriptions, RST markup nothing renders,
`user_id: The user ID.`, and example blocks that rot the moment a signature
changes. The *why* of a change belongs in its PR; the code is the example.

**Scope:** `app/` and `tests/` (this rule opts into the test tree via
`INCLUDES_TESTS`). DS4 applies to `test_*` functions/methods only — a test
module or test class docstring is graded by the ordinary DS1 caps (15/12)
instead, since the test *name* is what DS4's "the name is the doc" reasoning
is about; a module has no name to carry that.

Docstrings that are runtime data are never checked, from two sources that
never drift against each other:

- **The ONE source of truth for "this whole file is runtime data"** is root
  `pyproject.toml`'s own `[tool.ruff.lint.per-file-ignores]` — any glob whose
  ignore list already contains `"D"` (route handlers feeding OpenAPI,
  `@tool` bodies, pydantic models/schemas, argparse `--help` scripts, …)
  exempts the whole file here too, parsed straight from that table rather
  than a second hardcoded path list. The repo root is auto-detected by
  walking up from the scanned files to the nearest `pyproject.toml` that
  actually configures ruff (skipping one like `apps/api/pyproject.toml`
  that exists only for `uv`/coverage); `run.py --repo-root PATH`
  overrides that for the rare case a scan targets a tree where
  auto-detection can't find it.
- **What ruff's per-file config cannot see**, because it is not file-shaped:
  `@tool` / `@custom_tool` / `@with_doc`-decorated functions, `@router.*`
  handlers, `BaseModel` / `BaseSettings` / `BaseTool` subclasses anywhere,
  and a `BaseModel` / `TypedDict` referenced by name as an argument to
  `with_structured_output` / `bind_tools` anywhere in the tree — only a
  literal class name written at the call site is caught, not one threaded
  through a variable or a wrapper function.

**Fix:** shorten. Keep the summary line and the one constraint the name does
not carry; delete the rest. A test's name is its doc — one line at most, and
only when it says something the name cannot (a regression reference).

**No allowlist.** The cleanup that introduced this rule brought both trees to
zero, and there is no `noqa` — a finding is fixed by editing the docstring.

---

## comment-content

**Rule:** a comment is one line of *why* at the point of surprise.

| Code | Reported when |
| --- | --- |
| CM1 | more than 3 consecutive own-line comment lines |
| CM2 | a banner (`# ----`, `# ====`) or `# Step N` inside a function body |
| CM3 | a comment whose only content is the statement directly below it |

Pragmas (`noqa`, `type:`, `pragma`, `fmt`, `nosec`, `NOSONAR`, …) and trailing
comments never count.

**Why:** a four-line paragraph above `= 40` hides the one fact that mattered
(`40 is too tight; truncates real work`); the benchmark story behind it belongs
in the PR. A numbered `# Step 1` narration inside a function is a function that
wants splitting. `# sort by date` above `rows.sort(key=by_date)` is noise that
teaches readers to skip comments — which is how the load-bearing one gets
skipped too.

**Scope:** `app/` and `tests/`. Module- and class-level banners are allowed on
purpose: a constants file or a 300-field `Settings` class is supposed to be
sectioned, and the banner *is* the section.

**Fix:** keep the numbers, limits and constraints; delete the sentences around
them. If a block genuinely cannot fit in three lines of facts, the surprise is
big enough to be a named helper or a paragraph in the PR — not a comment.

**No allowlist**, no `noqa`.

---

## mutation-pragmas

**Rule:** a `# pragma: no mutate` under `app/` must sit where mutmut 3 reads it.
mutmut honours a trailing pragma for the expressions that start on its line (and,
after a statement's last line, for the statement's first line), and a comment-only
`start` / `end` / `block` only between statements. Reported placements:

1. a comment-only pragma inside brackets (a list, dict or call spread over lines);
2. a comment-only pragma with no `start` / `end` / `block` token;
3. a trailing pragma on a closing-bracket line that does not end the statement;
4. a trailing pragma on a plain name argument of a call opened on an earlier line, or
   on a keyword argument whose value holds nothing mutmut mutates (names, attributes,
   subscripts, f-strings) when the call's own line has no pragma: `kw=None` and the
   dropped argument are mutants of the call node, positioned on the call's line.

**Why:** mutmut ignores all four silently, so the mutant the pragma was written for
survives and reds the mutation lane, often a whole CI round later.

**Fix:** put the pragma on the line where the mutated expression starts (a call's
first line for its arguments), or wrap the statement in
`# pragma: no mutate start` / `# pragma: no mutate end`.

**No allowlist**, no `noqa`.

---

## tool-pins

**Rule:** the Python lint and audit tools (ruff, bandit, interrogate, xenon,
import-linter, pip-audit and ty) are declared once, in the root
`pyproject.toml`'s `lint` dependency group at exact versions, and locked in
`uv.lock`. Every surface runs them from it (`uv run --frozen --no-build
--isolated --only-group lint <tool>`), and the guard fails on a `uvx` run of
any of them, which would name a version of its own. The `EXPECTED` table is
left with what no lockfile pins for every consumer: biome (the version
pnpm-lock.yaml resolved, mirrored in every `biome.json` `$schema` URL) and uv
itself.

Node is handled differently on purpose. Rather than restate one version on nine
surfaces and compare them, there is exactly one declaration — `.node-version` —
and every consumer derives from it: mise (root and every per-app `mise.toml`)
via `idiomatic_version_file_enable_tools`, and actions/setup-node in
`setup-node-pnpm` (which every workflow installs through) via
`node-version-file: .node-version`. The single permitted mirror is one
`ARG NODE_VERSION` default per Dockerfile (`infra/docker/ci-base.Dockerfile`, `apps/web/Dockerfile`,
`apps/bots/Dockerfile`), because Docker cannot read a file in a `FROM` line.
The guard fails on any other hardcoded node version anywhere in `mise.toml`,
`apps/*/mise.toml`, `docs/mise.toml`, the workflows, the composite actions, or the
Dockerfiles.

Python and Rust follow the same shape. Python is declared in `.python-version`
(uv and mise both read it) and mirrored by `ARG PYTHON_VERSION` in
`apps/api/Dockerfile` and `apps/voice-agent/Dockerfile`. Rust has no idiomatic
file, so `mise.toml` declares it and `apps/api/Dockerfile` mirrors it with
`ARG RUST_VERSION`. A stray `python = "3.x"` in any `mise.toml`, a per-app
`.python-version`, or a `python:3.x` / `rust:1.x` image tag all fail the guard —
`apps/api/.python-version` pinning 3.12.11 against the root's 3.12.15 is the
drift that motivated it.

The GitHub-hosted runner image is pinned the same way. `HOSTED_LINUX_IMAGE` in
`scripts/ci/runner.py` declares the Ubuntu release; a literal `runs-on` cannot
read it, so every
`ubuntu-NN.NN` label in a workflow, composite or `scripts/ci` file must name
the same release, and any `ubuntu-latest` / `macos-latest` / `windows-latest`
label fails. `ubuntu-latest` rolled to 26.04 one job at a time and broke the
Playwright browser install in the merge queue (run 45079269367).

A pin only holds where mise resolves the binary. A prek hook inherits the PATH
of whatever shell ran `git commit`, so every `repo: local` hook in every
tracked `.pre-commit-config.yaml` starts with `mise exec --` (or `mise run`, or
an explicit path). The guard fails on an entry that names a bare program: an
agent shell with uv 0.10.6 first on PATH broke the lint-imports hook that way.

A PEP 723 script (`# /// script`) runs in an env uv resolves from its inline
metadata, so every inline dependency is pinned with `==`, to the version
`uv.lock` resolves when it locks one, and a script whose dependencies pull in
others commits a `uv lock --script` lock beside it (`tools/*/*.py.lock`). The
guard fails on a range. The llm stub's `fastapi>=0.115` resolved fastapi
0.165.1 with an opentelemetry-api whose `get_logger` it could not call, and
every stub request, `/health` included, returned 500.

**Why:** "passed locally" must mean "passes CI". A ruff release promotes rules
(0.16.0 shipped ISC004/RUF036), a biome release changes formatting — an
unpinned surface goes red or green on its own schedule, with no commit to blame.
Node is the same failure with a worse blast radius: `node = "22"` and
`node-version: "22"` are ranges that follow the registry, so a Monday image
build and a Friday CI run can be different runtimes, and a node EOL line
(`node:20-alpine`) keeps building quietly while it stops receiving security
fixes. This repo ran 20, 22 and 24 at once, including two per-app `mise.toml`
files that overrode the root — nobody chose that.

**Fix:** bump `.node-version` and the three Dockerfile `ARG` defaults, in one
commit. That is the whole procedure. Adding `node = "x"` to any `mise.toml`, or
`node-version:` to a workflow, fails the guard — the version belongs in one
file.

---

## alert-metric-contract

**Rule:** every metric an alert rule queries
(`infra/docker/observability/grafana/provisioning/alerting/alert-rules.yaml`) is
either registered by GAIA's own code **and** recorded by production code, or
listed in `EXPORTER_METRIC_ALLOWLIST` as a series an exporter owns. Every
collector our code registers must be recorded too, whether or not a rule queries
it: an unrecorded collector is a dashboard panel or a future rule reading
nothing.
`check_alert_metric_contract.py` runs as the last stage of
`tools/alert-rules/verify.sh`, so it is part of the `alert-rules` check.

How each side is read:

- **Rules:** `tools/alert-rules/extract_promql.py` yields each rule's
  expression; `promql-parser` parses it and every vector selector's metric name
  is collected.
- **Python** (`apps/api/app`, `apps/voice-agent/src`): a collector is a
  module-level `prometheus_client` `Counter`/`Gauge`/`Histogram`/`Summary`,
  built directly or inside `register_once(...)`. It is recorded when a
  function calls `inc`/`observe`/`set`/… on it (through any `.labels(...)`), or
  hands it to a helper of its own module, and that function is either outside
  the collector's module or reachable from another production module by name,
  following imports and `__init__` re-exports. An import alone, a test, and a
  `create_*_series` that only calls `.labels(...)` do not count.
- **TypeScript** (`libs/shared/ts/src`, `apps/bots`): a collector is
  `const x = new Counter({ name: "…" })` in a file that imports `prom-client`.
  It is recorded when an exported function of that file calls a recording
  method on it and another production file calls that function. The zeroing at
  module load does not count.

**Why:** on 2026-11-21 a refactor deleted every caller of the chat metric
helpers. The collectors stayed registered and zero-created, so four chat rules
kept evaluating a flat series with `noDataState: OK` and could never fire.
`vulture` did not see it: the helpers were listed in `__all__`, which it treats
as a use.

**Fix:** record the metric where the action it counts ends, correct the name in
the rule, or delete the rule together with the metric.

**Allowlist:** `EXPORTER_METRIC_ALLOWLIST` holds exact series names, one per
line with the exporter that owns it. It is a ratchet baseline
(`scripts/ci/baselines.py growth`): adding a name needs the founder's approval,
after the series is proven to exist on the exporter version prod pins. An entry
no rule queries fails the check, so the list only holds what is in use.
