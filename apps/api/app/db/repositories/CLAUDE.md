# Repository layer (`app/db/repositories/`)

The typed, cache-integrated boundary between services and Postgres. Every read and
write of a table goes through a repository here. Nothing above this directory holds a
SQLAlchemy statement, a row, a session, or a cache call; those exist only inside
`app/db/` (the `sql-boundary` lint).

## The rules

**Ownership.** One repository owns one table. Only `todo_repository` touches the
`todos` table; only `user_repository` touches `users`. A service that needs another
domain's data calls that domain's repository. A cross-domain write that reaches
around the owning repository is the drift this layer exists to prevent.

**No rows across the boundary.** Public repository methods accept and return typed
Pydantic models (`XDocument`, `XUpdate`), never `dict`, never `Any`. The base validates
every row into the document model and dumps every write from the model, so
row <-> document conversion happens in one place. Dict-shaped data may exist only
inside a repository method's body.

**Named finders, not raw filters.** Every query is a named method with a typed
signature (`list_for_user`, `get_active_for_user`). SQLAlchemy clauses are built
inside these methods from the base's underscore primitives. There is no generic
`query(filter)`. Aggregations are named methods returning a typed result model.

**Updates set only what the update model sets.** An update takes an `XUpdate` and
writes `model_dump(exclude_unset=True)`; there is no full-document replace. An update
with no set fields raises `EmptyUpdateError`: a write that changes nothing is a bug,
and it fails loud. Unsetting, counters and array operations are named, typed methods
where a domain needs them.

**No manual cache calls.** The cached bases refresh and invalidate (see Caching). Do
not import `get_cache`/`set_cache`/`delete_cache` for repository-managed data.

**Errors are the repository's, not the driver's.** A driver error leaving a public
method is a `RepositoryError`, or `AlreadyExistsError` for a unique violation
(`errors.py`). The base wraps every public coroutine in `__init_subclass__`
(`translation.py`); only the outermost repository call translates, so a repository
body still sees the driver's own errors from nested calls. The translation stamps
`repository_error.cause_type` on the wide event. A public async generator or a
static/class coroutine is refused at class creation, since the wrapper cannot cover
it. `TRANSIENT_STORE_RETRY` (`retry.py`) retries `RepositoryError`.

## The bases

| Base | File | Scope |
|---|---|---|
| `PostgresRepository` / `UserScopedPostgresRepository` | `postgres_base.py` | uncached; global, or every statement pinned to `user_id` |
| `CachedPostgresRepository` / `CachedUserScopedPostgresRepository` | `postgres_cached_base.py` | the same, with the entity and query caches |

A repository sets these ClassVars (checked at import, so a misconfigured one fails at
startup):

- `table = XRow` (from `app/db/tables/`), `document_model`, `update_model`.
- `uses_object_id`: the `id` column holds ObjectId-format ids, made by
  `shared.py.ids.new_object_id()` on insert when the document has none.
- `identity_field`: the column get/update/delete address a row by; defaults to `id`,
  a business key names its column.
- `cache_policy = CachePolicy(prefix, entity_ttl, query_ttl)`: cached bases only.
- `composed_fields`, `auto_stamp_timestamps` (default on: `created_at` is the statement's `now()` when unset; `updated_at` is never written from Python, the `touch_updated_at` trigger owns it).

**The document is the table.** Every field of the document model must be a column
(checked at import) and `extra="allow"` is refused: a table drops what it has no
column for. A field composed from several columns or from child rows is named in
`composed_fields`; the repository appends its expressions to `_document_columns()`
(a `jsonb_agg` / `jsonb_build_object` scalar subquery per child table) and maps them
in `_to_model()`, so a read, and a write's RETURNING, stays one statement. The
subquery names the outer row as `literal_column("<table>.id")`: an INSERT's or
UPDATE's RETURNING list is not auto-correlated. Writes to child tables refresh the
parent's cache after commit (`users.py`, `bot_sessions.py`). A JSONB column's None
is stored as SQL NULL, never the JSON value null.

**The primitives.** Public `get`, `create`, `update`, `delete`, `upsert` (global base),
`list_for_user`, `count_for_user` (user-scoped base) sit on underscore primitives that
take SQLAlchemy `where` clauses and return documents: `_find`, `_find_one` (with
`sort=[("created_at", DESCENDING)]` pairs; nulls sort lowest), `_update_one`,
`_apply_update`, `_remove`, `_delete_where`, `_count`, `_exists`, `_distinct`, and
`_insert_statement` / `_update_statement` / `_delete_statement` run with `_one` /
`_all` / `_rows` / `_scalars` / `_rowcount`. Underscore methods are the subclass seam
and are exempt from the public-signature lint. A pattern moves into the base only
when a second repository needs it.

## Units of work

A function decorated `@unit_of_work` (`app/db/unit_of_work.py`) is one transaction per
service operation. Every repository call it makes joins it through a context variable,
however deep the call chain; a `@unit_of_work` function called inside an open unit joins
the outer one; a repository call outside any unit runs in a short transaction of its own.
A context variable rather than a session parameter, because a forgotten session argument
would silently run outside the transaction. `current_unit()` returns the open unit, for
its `after_commit` and `discard`. Statements in one unit take turns on its one connection,
so an `asyncio.gather` inside a unit is safe; when one step fails, a step still running that
already used the unit gets `UnitFailedError` on its next statement. The connection is taken on the first statement.
There is no context-manager form: a block cannot be re-run (below). When only part of a
function is the transaction, that part is a nested or private `@unit_of_work` function, and
slow work (a model, an outside API) stays outside it.

- Side effects that are safe to lose (PostHog, Redis caches derived from the rows, live
  hints) go through `current_unit().after_commit(coroutine_factory)`: they run once the outermost
  unit commits and are dropped if it raises or `current_unit().discard()` is called. A failing effect
  does not undo the commit; every effect still runs, then `AfterCommitError` is raised.
- An effect the commit owes (an ARQ job, an email, a billing call, a workflow write) is an
  outbox row instead: `outbox_repository.add(payload, key=..., user_id=...)` inside the
  unit, with a handler in `app/services/outbox/effects.py`. The drain cron claims due rows
  with `FOR UPDATE SKIP LOCKED`, runs each with no transaction open, retries with backoff
  and marks a row failed (logged and alerted) after `OUTBOX_MAX_ATTEMPTS`. Handlers must
  be idempotent: a drainer that dies mid-effect leaves the row to run again. The
  `after-commit-effects` lint fails an `after_commit` callback that reaches any of these.
- A failed statement aborts the whole transaction, and Postgres answers the commit without an
  error. So a unit whose statement failed raises `UnitFailedError` even when the failure was
  caught. State the expected conflict in SQL instead (below).
- A transaction Postgres aborts as a conflict loser (deadlock_detected 40P01,
  serialization_failure 40001) succeeds when re-run from its start. The outermost
  `@unit_of_work` function is re-run whole in a fresh unit, up to
  `TRANSACTION_CONFLICT_ATTEMPTS` with jittered backoff, each retry a warning on the wide
  event; only the committing attempt's after-commit effects and outbox rows survive, and
  every other error propagates at once. So a unit's body must be safe to run again: it
  writes through the unit and registers effects on it, and never mutates its arguments or
  outer state before the commit (set them from the returned value instead).
- Work that must outlive the unit starts from an after-commit effect, not a task
  spawned inside it.

## SQL patterns

| Need | Statement | example |
|---|---|---|
| claim by unique insert | `INSERT ... ON CONFLICT DO NOTHING RETURNING`; no row back means already claimed | `ProcessedWebhooksRepository.claim` |
| conditional write (compare-and-set) | `UPDATE ... WHERE <guard> RETURNING` via `_update_one(update, *where)`; None means refused | `SubscriptionsRepository.apply_update_by_dodo_id` |
| counter upsert | `insert(...).on_conflict_do_update(index_elements=[key], set_={"n": X.n + insert.excluded.n})` | `tool_shapes.py` |
| lease on a free item | `UPDATE ... WHERE id = (SELECT id ... FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING` | |
| upsert by identity | `INSERT ... ON CONFLICT (identity) DO UPDATE` (`upsert` in the base) | |
| replace one key's child rows against a racing process | `pg_advisory_xact_lock(class, hashtext(key))` before the delete and insert; a batch takes keys in sorted order | integration tools |

**The conversation runtime's concurrency** (`conversations.py`, `conversation_log_*.py`,
`conversation_step_claim.py`) is a row lock or a guarded statement inside one
transaction. Every statement that locks a head locks it before any of its entries, so
no two writers wait on each other in a cycle. Proved with concurrent writers in
`tests/contracts/postgres/test_conversation_log_store.py`.

| Guarantee | Mechanism |
|---|---|
| head compare-and-set | `UPDATE conversations ... WHERE coalesce(log_head, 0) = :read AND <comms as read> [AND runner_held_epoch = :epoch] RETURNING id`; no row back means the head moved, so the append re-reads and retries. The row lock makes a racing loser wait for the winner's commit, then match nothing |
| an entry at or below `log_head` is committed | the entry's `INSERT` runs in the same transaction as the head UPDATE; there is no outbox, flush or read-time union |
| step claim and epoch fence | `take_runner` locks the head (`SELECT ... FOR UPDATE`), checks the last epoch handed out, then hands out the next; fenced writes are `UPDATE ... WHERE runner_held_epoch = :epoch`, and a fenced amend holds the head `FOR SHARE` while it writes, so a takeover waits for it |
| amend | read the entry `FOR UPDATE` in the transaction that rewrites it (head locked first), so a fill, a reaction and a pin build on each other |
| post-write side effects (list push) | `current_unit().after_commit`, so a rolled-back write announces nothing |
| approval ledger dedup | a partial unique index on the live rows plus `INSERT ... ON CONFLICT DO NOTHING RETURNING`; no row back means read the live winner |

## Caching

Only a cached repository knows a cache exists. It subclasses a cached base and
declares a `CachePolicy`; the base it picks is its scope rule.
`CachedPostgresRepository` caches under the literal `"global"`;
`CachedUserScopedPostgresRepository` under the `user_id` of the document, which every
cached user-scoped read must name. Four key families per scope (`cache.py`):

```
{prefix}:{scope}:{id}            entity cache: read-through on get, written after commit, evicted on delete
{prefix}:{scope}:ver:{id}        entity version; every write bumps it, a read publishes only if unchanged
{prefix}:{scope}:gen             generation counter (Redis INCR)
{prefix}:{scope}:q:{gen}:{hash}  query cache: any @cached_query finder, keyed under the current generation
```

A write marks its scope written in the unit; the unit's own later reads of that scope
(entity and `cached_query` finders) go to Postgres and publish nothing. Once the unit
commits, the after image is stored, the entity version is bumped and the generation is
bumped. The generation bump orphans every query cache of the scope at once, so there
is no manual invalidation and no `KEYS` scan. A rolled-back write never reaches Redis.
Redis being down degrades to pure Postgres (a `None` generation means skip the query
cache, never serve stale).

Cache a finder with `@cached_query(result_model)`: it keys on the method name plus a
hash of its arguments, under the scope's current generation.

## Type safety is enforced three ways

1. **Typed generics.** `app.db.repositories.*` (plus migrated document/update
   models) is checked by ty at its strictest, so `todo_repository.update(...)`
   accepting only `TodoUpdate` is enforced at the call site. The island only grows.
2. **The `repository-boundaries` and `sql-boundary` lints** (`tools/lints/`): no `Any`
   or `dict[str, Any]` or missing annotations in public repository signatures; entity
   cache helpers imported only inside `app/db/` and `app/decorators/`; SQL and
   connections only inside `app/db/` and `app/scripts/`. The allowlists are ratchets:
   entries are removed, never added.
3. **Runtime Pydantic validation at both boundaries.** The document model validates
   every row, so a corrupt row fails loud here and not three layers up. Update
   models use `extra="forbid"`, so a mistyped field is a `ValidationError` instead of
   a dropped write.

## Adding a repository

1. **Start from the table.** Add or read the table in `app/db/tables/` and its
   Alembic migration; the document model's fields must match its columns.
2. Add `XDocument` and `XUpdate` (all-optional, `extra="forbid"`) to the existing
   `app/models/<domain>_models.py`.
3. Add `app/db/repositories/<domain>.py`: subclass a base, set the ClassVars, turn
   every query the domain needs into a named finder, and export a module-level
   singleton `x_repository = XRepository()`. Copy a neighbour: billing
   (`subscriptions.py`, `processed_webhooks.py`, `checkout_sessions.py`, `plans.py`)
   for uncached, `todos.py` or `notes.py` for cached user-scoped.
4. Every new finder names its index in the table's `Index(...)` and its migration: `user_id` first, then
   the equality filters, then the sort. A finder that reads every user has a `limit`
   or a cursor and selects only the columns it uses.
5. Write contract tests in `tests/contracts/postgres/`: real Postgres (a migrated
   database per xdist worker, emptied per test), real Redis, `make_user` for the users
   row an owned row references. Assert exact fixtures to exact outputs; never mock the
   DB or Redis. **A repository without contract tests does not merge.** Run them with
   `mise test:one:services <files>`. `test_schema_checks.py` fails when an enum gains
   a member the migrations' CHECKs do not admit.
