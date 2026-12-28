---
name: postgres-database
description: >
  How to change GAIA's Postgres schema and data access: add a table, write an Alembic
  migration, add a repository finder with the index that serves it, add foreign keys
  (NOT VALID, validated after the transfer load), add a pgvector column, and run the gates
  (mise db:check, db:lint, db:schema-lint, the EXPLAIN index check). Use whenever you touch
  apps/api/app/db/tables, app/db/migrations, app/db/repositories or a query on them.
---

# Postgres database

The schema lives in three places that must agree: the table models
(`apps/api/app/db/tables/`), the migrations (`app/db/migrations/versions/`), and the
repositories that read them (`app/db/repositories/`, rules in its `CLAUDE.md`). The gates
below fail when they drift; run them, never hand-check.

## Add a table

1. Declare it in the domain's module in `app/db/tables/` (one module per domain). A new
   module goes into `TABLE_MODULES` in `app/db/tables/__init__.py`, or it is missing from
   `metadata` and every gate skips it (the `table-registry` lint fails the commit).
2. Every table has a primary key; every JSONB column has a `comment=`.
3. Use the shared helpers in `tables/columns.py`: `user_id_column()` (FK to users, ON DELETE
   CASCADE), `updated_at_column()`, `one_of(column, members(Enum))` for a closed value set
   (text plus a CHECK, never a native enum type), `each_one_of` for a `text[]`,
   `object_id()` for ObjectId-format ids.
4. Raw SQL in a `CheckConstraint`, `text()` or `postgresql_where` names columns through
   `_identifier(column)`. A reserved word (`end`, `order`, `user`) left bare fails to parse
   in Postgres (the `sql-reserved-words` lint fails it).

## Write a migration

1. Before changing the schema, run `mise db:profile` and read
   `.agents/db-migration/schema-profile.md`. It profiles the local anonymised snapshot
   (`gaia_transfer`; `-- --dsn <local dsn>` for another, never production) and lists what the
   rows show the schema is missing: NOT NULLs, `one_of` CHECKs, not-blank CHECKs, FKs, and
   columns that restate another column (Desbordante). Fold the real findings for the tables
   you touch into the same migration; the change that ignores them ships a weaker schema.
2. Migrate the test-services database to head, then autogenerate:
   `mise db:revision -- -m "<what changed>"`. Read and edit the result; autogenerate misses
   CHECK expressions, server defaults and comments.
3. Keep the file and revision id autogenerate gives it (`<random hex>_<what>.py`); never pick a
   number. Parallel branches that each took the next `NNNN` clashed. The `0001`-`0018` files predate
   this and stay as they are: their ids are recorded in deployed databases, so never rename one.
4. Never edit a migration that has shipped; add a new one. Until the migration branch ships,
   a table's indexes live in the revision that creates the table.
5. The app migrates at startup inside one transaction (`bootstrap_schema` in
   `app/db/postgresql.py`), so `autocommit_block()` and `CREATE INDEX CONCURRENTLY` fail
   there. Add a column nullable or with a constant default; never rewrite a table in one lock.

## Add a finder and its index

1. A finder is a named method on the table's one repository, built from the base's
   underscore primitives (`_find`, `_find_one`, `_count`, ...). No generic filter method.
2. Every filtered read needs an index whose leading columns are the equality filters, then
   the sort column (`Index("ix_<table>_user_id_created_at", "user_id", text("created_at DESC"))`).
   A partial index (`postgresql_where=`) for a predicate the finder always applies.
3. Cover the finder in its contract test (`tests/contracts/postgres/test_<repo>.py`). The
   `pg_engine` fixture EXPLAINs every statement a repository sends with sequential scans
   off and fails the test on a filtered whole-table read (`index_plans.py`). The fix is the
   index, in the model and a migration. `SMALL_TABLES` there is only for tables that stay a
   handful of rows, `UNJUDGED_FINDERS` only for operator scripts, substring searches and
   plans only empty tables produce, each with its reason.
4. Do not add an index no finder reads: each one costs every write. Unique constraints and
   indexes on a foreign key's referencing column (what ON DELETE CASCADE scans) stay.

## Foreign keys

- A key to a table the Mongo transfer loads is added `postgresql_not_valid=True` in its
  migration, so new writes are checked at once and existing rows are checked by
  `VALIDATE CONSTRAINT` after the load (`tools/db-migration/.../load.py`).
- Choose ON DELETE deliberately: CASCADE when the row belongs to the parent, SET NULL when
  it only came from it. Service code never deletes rows a cascade already removes.

## Vectors

- Embedding columns are `Vector()` (no fixed size) in `app/db/tables/vectors.py`, keyed by
  `(owner id, model)`. Query through `app/db/pgvector.py`: `model_vector()` casts to the
  model's size and `cosine_distance()` orders by it.
- Every search is one owner's rows, scanned exactly. Do not add an HNSW index: with the owner
  filter Postgres never picked the one memories had, and it made each insert take 500 ms.
- A full vector (6 kB) is stored out of line, so ranking a row by it costs several page reads.
  Where an owner holds thousands, rank by a short `half_vector()` column and rescore the best few
  (`nearest_memories`).
- Every statement a contract test sends is replayed on a database where each table holds 1,000
  generated rows (`volume_scan.py`), and one that reads half a table to return almost nothing fails
  the test. The fix is an index, or a narrower query. Only work nobody waits for belongs in
  `READS_BY_DESIGN`, with who does it and when.
- The scan gives each user ten rows and every child a parent, so it does not see a query that is
  slow for one user with thousands of rows, or a plan that depends on how production's rows are
  mixed. Hold those to a page budget with `pages_read` (`read_volume.py`).

## Gates

Run once, one at a time, before pushing a schema or repository change:

| Command | Fails when |
|---|---|
| `mise db:profile` | (report, not a gate) writes what the data shows the schema is missing; fails only when its planted control is not found |
| `mise db:check` | models and migrations disagree (`alembic check`, then `scripts/schema_parity.py` for CHECKs, index definitions, defaults, comments) |
| `mise db:lint` | squawk finds a locking or safety hazard in the migration SQL |
| `mise db:schema-lint` | tbls lint fails, a table has no primary key, a JSONB column no comment, a Mongo-born table no rollback trigger |
| `mise test:one:services apps/api/tests/contracts/postgres/<file>` | a finder misbehaves or reads a table no index serves |
| `mise ci:local --only types-api,custom-lints` | `app/db/**` breaks a type or a table lint |

## Pitfalls

- A table module not in `TABLE_MODULES`: no migration is generated and the gates pass.
- An unquoted reserved-word column in raw SQL: the CHECK fails at `create_all` or upgrade.
- A model index with no migration (or the reverse): `mise db:check` fails; change both.
- A JSONB `None` is stored as SQL NULL, never JSON `null`.
