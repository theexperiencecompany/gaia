# Repository layer (`app/db/repositories/`)

The typed, cache-integrated boundary between services and MongoDB. Every read
and write of a Mongo collection goes through a repository here. Nothing above
this directory holds a raw Mongo dict, an `ObjectId`, a Mongo filter, or a cache
call — those exist only inside this directory.

## The rules

**Ownership.** One repository owns one collection. Only `todo_repository` touches
the `todos` collection; only `user_repository` touches `users`. A service that
needs another domain's data calls that domain's repository — onboarding updates a
user through `user_repository.update(...)`, never through `users_collection`.
Cross-domain writes that reach around the owning repository are the exact drift
this layer exists to prevent.

**No raw dicts across the boundary.** Public repository methods accept and return
typed Pydantic models (`XDocument`, `XUpdate`) — never `dict`, never `Any`. The
base does `model_validate` on every read and `model_dump` on every write, so
`_id → id`, `ObjectId → str`, and datetime tz-normalization happen in exactly one
place. Dict-shaped data may exist only inside a repository method's body.

**No manual cache calls.** The base does read-through, write-through, and
invalidation automatically (see Caching below). Do **not** import
`get_cache`/`set_cache`/`delete_cache` in a repository or a service for
repository-managed data. If you find yourself invalidating a cache by hand, the
design is being worked around — stop and fix the base instead.

**Named finders, not raw filters.** Every query is a named method with a typed
signature (`list_for_user`, `get_by_email`, `find_pinned`). Raw Mongo filter
dicts are allowed only inside these methods. There is no generic `query(filter)`
DSL — a filter dict must never travel across the boundary. Aggregations are named
methods returning a typed result model.

**`$set`-only updates.** Updates take an `XUpdate` model and apply
`model_dump(exclude_unset=True)` as `$set`. There is no full-document replace. An
update model with no set fields raises `EmptyUpdateError` — a write that changes
nothing is a bug (a typo'd field name, a caller that forgot to set anything), and
it fails loud rather than issuing a silent no-op. `$unset`/`$inc`/array ops are
exposed only as named, typed methods where a domain actually needs them.

**`_update_fields_no_invalidate` is almost never allowed.** It writes fields
without refreshing the entity cache or bumping the generation — a deliberate hole
in the invalidation guarantee. It exists for declared hot fields whose staleness
is harmless (e.g. `last_active_at`). Every use must be justified in the calling
method's docstring. If you are not certain a stale value is harmless, use the
normal `update` path.

**Errors are the repository's, not the driver's.** A driver error escaping a
public repository method is raised as `RepositoryError`, or `AlreadyExistsError`
when a unique index refused the write (`errors.py`). The base wraps every public
coroutine method in `__init_subclass__`, and only the outermost repository call
translates, so a repository body still catches `DuplicateKeyError` from its own
nested calls. The translation stamps `repository_error.cause_type` (the driver class)
on the wide event. A public async generator or static/class coroutine is refused at
class creation, because the wrapper cannot cover it. Callers catch the repository
types; `TRANSIENT_STORE_RETRY` retries `RepositoryError`.

## Caching (automatic — do not reimplement)

Only a cached repository knows a cache exists. It subclasses a base from
`cached_base.py` and declares a `CachePolicy(prefix, entity_ttl, query_ttl)`; the
base it picks is its scope rule. `CachedMongoRepository` caches under the literal
`"global"`; `CachedUserScopedRepository` under the `user_id` of the document, or of
the write's filter, which every cached user-scoped write must pin. The plain
`MongoRepository` / `UserScopedRepository` have no cache, and their write primitives
take no scope. Four key families per scope:

```
{prefix}:{scope}:{id}            entity cache  — read-through on get, write-through on create/update, evicted on delete
{prefix}:{scope}:ver:{id}        entity version; every write bumps it, a read publishes only if unchanged
{prefix}:{scope}:gen             generation counter (Redis INCR)
{prefix}:{scope}:q:{gen}:{hash}  query cache — any @cached_query finder, keyed under the current generation
```

Every write in the base does two things: refresh/evict the entity key, and `INCR`
the generation. That single `INCR` orphans **all** query caches for that scope at
once — they still carry the old `gen` in their key, so the next read misses and
they expire by TTL. This is why there is no manual invalidation and no `KEYS`
scan anywhere: invalidation lives in the base write path, not in call sites.
Redis being down degrades to pure Mongo (a `None` generation means "skip the
query cache", never "serve stale").

Cache a finder with the `cached_query(result_model)` decorator — it keys on the
method name plus a hash of its arguments, under the scope's current generation.

## Why the type safety is enforced three ways

Reading the code is not enough to keep this boundary clean — so three mechanical
layers hold it, each catching what the others cannot:

1. **Strict-mypy island.** `app.db.repositories.*` (plus migrated document/update
   models) is compiled under mypy's strict flags. This is what makes the generics
   real: `todo_repository.update(...)` accepting only `TodoUpdate` and returning
   only `TodoDocument | None` is enforced at the call site, so cross-domain
   confusion is a type error, not a runtime surprise. The island only grows as
   more repositories and models are migrated onto it — a module is never removed.

2. **The `repository-boundaries` lint** (`tools/lints/`), because mypy strictness
   can be satisfied while types still leak. It bans `collections` imports outside
   this directory, `bson`/`ObjectId` and `pymongo`/`motor` outside `app/db/`, and `Any`/`dict[str, Any]`
   /missing annotations in **public** repository signatures (underscore-prefixed
   subclass primitives are the exempt internal seam). Its allowlist is a ratchet:
   entries are removed as each domain is migrated, never added.

3. **Runtime Pydantic validation at both boundaries.** `model_validate` on every
   read means a corrupt or legacy document fails loud **here**, at the boundary,
   not three layers up wearing a confusing shape. `extra="forbid"` on update
   models turns a mistyped field name into a `ValidationError` instead of a
   silently-dropped write. `__init_subclass__` validates a repository's ClassVars
   at import, so a misconfigured repository fails at startup, not on first query.

Document models use `extra="ignore"` on read (legacy stray fields must not crash a
read); update models use `extra="forbid"` on write (writes are fully controlled).

## Adding a repository

1. **Verify the collection's reality first** — run a throwaway script against dev
   Mongo: actual `_id` type (ObjectId vs string — this sets `uses_object_id`,
   never guess it), the real field inventory, tz-awareness, embedded shapes.
   Model from observed data, not from reading service code.
2. Add `XDocument` (`extra="ignore"`) and `XUpdate` (all-optional, `extra="forbid"`)
   to the existing `app/models/<domain>_models.py`.
3. Add `app/db/repositories/<domain>.py`: subclass `MongoRepository` /
   `UserScopedRepository` (or a cached base with a `CachePolicy`), set the ClassVars, turn every query in
   the domain's services into a named finder and every aggregation into a named
   typed method, and export a module-level singleton `x_repository = XRepository()`.
4. Write contract tests: inherit the base contract, add a per-finder test with
   exact fixtures → exact expected outputs, run green against real Mongo + Redis.
   **A repository without contract tests does not merge.**
5. Migrate every call site (found by grep, not memory), delete the domain's direct
   `collections` imports, and remove those files from the lint allowlist.
6. Add the domain's models/repository/service modules to the strict-mypy island.

## Contract tests are the Postgres-migration certificate

The backend-agnostic contract suite (`tests/contracts/`) runs against real Mongo +
real Redis. It is not a formality: when a `PostgresRepository` later exists, the
same contract classes run against it, and green-on-both is the proof of behavioral
equivalence. Never mock the DB or Redis in a contract test; assert on concrete
values, never on "was called".

## Postgres repositories (the port every collection follows)

Billing (`subscriptions.py`, `processed_webhooks.py`, `checkout_sessions.py`, `plans.py`) is
the pilot: copy it. The public contract is the Mongo one, so a ported call site does not change.

| Mongo | Postgres |
|---|---|
| `MongoRepository` / `UserScopedRepository` | `PostgresRepository` / `UserScopedPostgresRepository` (`postgres_base.py`) |
| `CachedMongoRepository` / `CachedUserScopedRepository` | `CachedPostgresRepository` / `CachedUserScopedPostgresRepository` (`postgres_cached_base.py`) |
| `collection_name` | `table = XRow` (from `app/db/tables/`) |
| `uses_object_id` | same: the `id` column holds ObjectId-format ids, made by `shared.py.ids.new_object_id()` on insert |
| `identity_field = "_id"` (default) | `identity_field = "id"` (default); a business key names its column |
| a filter dict | `*where` SQLAlchemy clauses: `XRow.user_id == user_id` |
| `sort=[("created_at", -1)]` | the same pairs; nulls sort as Mongo did (lowest) |

**The document is the table.** Every field of the document model must be a column (checked at
import), and `extra="allow"` is refused: a table drops what it has no column for. A field
composed from several columns or from child rows is named in `composed_fields`; the repository
appends its expressions to `_document_columns()` (a `jsonb_agg` / `jsonb_build_object` scalar
subquery per child table) and maps them in `_to_model()`, so a read, and a write's RETURNING,
stays one statement. The subquery names the outer row as `literal_column("<table>.id")`: an
INSERT's or UPDATE's RETURNING list is not auto-correlated. Writes to child tables refresh the
parent's cache after commit (`users.py`, `bot_sessions.py`). A JSONB column's None is stored as
SQL NULL, never the JSON value null.

**Units of work.** `async with unit_of_work() as uow:` (`app/db/unit_of_work.py`) is one
transaction per service operation. Every repository call inside the block joins it through a
context variable, however deep the call chain; nested units join the outer one; a call outside
any unit runs in a short transaction of its own. A context variable rather than a session
parameter, because the port keeps every call site and service signature as it is, and a
forgotten session argument would silently run outside the transaction. Statements in one unit
take turns on its one connection, so an `asyncio.gather` inside a unit is safe. The connection
is taken on the first statement.

- Side effects (ARQ enqueue, email, PostHog, Redis caches derived from the rows) go through
  `uow.after_commit(coroutine_factory)`: they run once the outermost unit commits and are dropped
  if it raises or `uow.discard()` is called. A failing effect does not undo the commit; every
  effect still runs, then `AfterCommitError` is raised.
- A failed statement aborts the whole transaction. Never catch a driver error to carry on inside
  a unit; state the expected conflict in SQL instead (below).
- Work that must outlive the unit starts from an after-commit effect, not a task spawned inside it.

**Mongo idioms, one to one.** Each is a statement a repository builds from the base's
`_insert_statement` / `_update_statement` / `_delete_statement` and runs with `_one` / `_all`:

| Mongo | Postgres | example |
|---|---|---|
| claim by unique insert (catch `DuplicateKeyError`) | `INSERT ... ON CONFLICT DO NOTHING RETURNING`; no row back means already claimed | `ProcessedWebhooksRepository.claim` |
| conditional write (a guard in the `find_one_and_update` filter) | `UPDATE ... WHERE <guard> RETURNING` via `_update_one(update, *where)`; None means refused | `SubscriptionsRepository.apply_update_by_dodo_id` |
| `$inc` upsert | `insert(...).on_conflict_do_update(index_elements=[key], set_={"n": X.n + insert.excluded.n})` | usage port |
| lease (`find_one_and_update` taking a free item) | `UPDATE ... WHERE id = (SELECT id ... FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING` | |
| `upsert(doc_id, update)` | `INSERT ... ON CONFLICT (identity) DO UPDATE` (in the base) | |

A pattern moves into the base only when a second repository needs it.

**The conversation runtime's concurrency, Mongo to Postgres.** The log (`conversations.py`,
`conversation_log_*.py`, `conversation_step_claim.py`) was built on single-document atomicity;
on Postgres each guarantee is a row lock or a guarded statement inside one transaction. Every
statement that locks a head locks it before any of its entries, so no two writers wait on each
other in a cycle. Proved with concurrent writers in
`tests/contracts/postgres/test_conversation_log_store.py`.

| Mongo | Postgres |
|---|---|
| head compare-and-set: `update_one` filtered on the `log_head` and comms phase read | `UPDATE conversations ... WHERE coalesce(log_head, 0) = :read AND <comms as read> [AND runner_held_epoch = :epoch] RETURNING id`; no row back means the head moved, so the append re-reads and retries. The UPDATE's row lock makes a racing loser wait for the winner's commit, then match nothing |
| entry staged in the head's outbox, flushed to `conversation_entries` later | the entry's `INSERT` in the same transaction as the head UPDATE: an entry at or below `log_head` is always committed, so no outbox, flush or read-time union exists |
| step claim: `find_one_and_update` on `runner_epoch`, epoch fence on every write | `take_runner` locks the head (`SELECT ... FOR UPDATE`), checks the last epoch handed out, then hands out the next; fenced writes are `UPDATE ... WHERE runner_held_epoch = :epoch`, and a fenced amend holds the head `FOR SHARE` while it writes, so a takeover waits for it |
| amend: a revision staged in the outbox, conditional on revision | read the entry `FOR UPDATE` in the transaction that rewrites it (head locked first), so a fill, a reaction and a pin build on each other |
| post-write side effects (list push) spawned after the write | `uow.after_commit`, so a rolled-back write announces nothing |
| approval ledger's partial unique dedup | a partial unique index on the live rows plus `INSERT ... ON CONFLICT DO NOTHING RETURNING`; no row back means read the live winner |
| a replace of one key's child rows (integration tools) racing another process | `pg_advisory_xact_lock(class, hashtext(key))` before the delete and insert; a batch takes its keys in sorted order |

**Caching.** The cached Postgres bases keep the key families above but refresh after commit: a
write marks its scope written in the unit, the unit's own later reads of that scope (entity and
`cached_query` finders) go to Postgres and publish nothing, and the after image, the version bump
and the generation bump land once the unit commits. A rolled-back write never reaches Redis.

**Errors.** A unique violation is `AlreadyExistsError`; any other statement or connection failure
(a missing foreign key row, a CHECK, a refused connect) is `RepositoryError`.

**Tests** live in `tests/contracts/postgres/`: real Postgres (a migrated database per xdist
worker, emptied per test), real Redis, and `make_user` for the users row an owned row references.
Run them with `mise test:one:services <files>`. SQL and connections stay in `app/db/` (the
`sql-boundary` lint), and `test_schema_checks.py` fails when an enum gains a member the
migrations' CHECKs do not admit.
