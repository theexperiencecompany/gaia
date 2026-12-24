"""Database constants.

Postgres advisory lock ids live here, not beside the engine: importing them
from app.db.postgresql drags sqlalchemy and asyncpg (130 modules, ~140 ms)
into every importer, including the graph builder and the test helpers that
only need the integer.
"""

# Serializes Alembic migrations: concurrent starters (API replicas, the worker, xdist
# workers) would each apply the same revision; app/db/migrations/env.py takes it.
SCHEMA_BOOTSTRAP_LOCK_ID = 743_001_993

# Tables langgraph's checkpointer creates and migrates itself.
LANGGRAPH_TABLES = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)
# Tables no code reads any more, kept until the version that did has stopped serving; the schema
# gates look past them. The migration that drops one takes it out of here.
# Tasks replaced todos, projects, reminders and workflows; row_changes was the way back to Mongo.
RETIRED_TABLES = frozenset(
    {
        "canvas_embeddings",
        "memory_conversation_chunks",
        "projects",
        "reminders",
        "row_changes",
        "todo_embeddings",
        "todo_inbox_desk_accounts",
        "todo_inbox_desk_questions",
        "todo_references",
        "todo_subtasks",
        "todo_trigger_subscriptions",
        "todo_watch_gate_skips",
        "todo_watch_repeat_claims",
        "todos",
        "workflow_executions",
        "workflow_gate_skips",
        "workflow_steps",
        "workflows",
    }
)

# Same race in langgraph's checkpointer/store setup(): its CREATE TABLE IF NOT EXISTS
# collides on pg_type ("checkpoint_migrations") when two starters run it at once.
LANGGRAPH_SETUP_LOCK_ID = 743_001_994
# A waiter for that lock asks again on a timer instead of blocking in a statement:
# setup() builds indexes CONCURRENTLY, which wait for every open transaction, a
# blocked lock wait included, so a blocking waiter and the holder hang each other.
LANGGRAPH_SETUP_LOCK_POLL_SECONDS = 0.5
# Two minutes of asking, then setup fails loud: far beyond one starter's DDL.
LANGGRAPH_SETUP_LOCK_ATTEMPTS = 240
# setup() indexes thread_id on each table whose primary key already leads with it: pure write cost.
LANGGRAPH_REDUNDANT_INDEXES = (
    "checkpoints_thread_id_idx",
    "checkpoint_blobs_thread_id_idx",
    "checkpoint_writes_thread_id_idx",
)

# The class half of the (class, hashtext(integration_id)) transaction lock that serializes
# replacing one id's stored tools: the API and the worker both store a provider's tools at boot.
INTEGRATION_TOOLS_LOCK_CLASS = 743_001_995

# The class half of the (class, hashtext(base slug)) transaction lock that serializes
# publishing integrations that would take the same marketplace slug.
INTEGRATION_SLUG_LOCK_CLASS = 743_001_997

# The class half of the (class, hashtext(user_id:integration_id)) transaction lock that serializes
# changing one user's account list on one integration.
USER_INTEGRATION_ACCOUNTS_LOCK_CLASS = 743_001_998

# The class half of the (class, hashtext(ordering_key)) transaction lock that makes outbox rows
# sharing an ordering key commit in the order they were written.
OUTBOX_ORDERING_LOCK_CLASS = 743_001_999

# Lets one release runner apply the post-deploy steps at a time; held for the whole release.
RELEASE_STEPS_LOCK_ID = 743_001_996

# A transient database failure is retried long enough to outlast a primary failover
# (~12s): 1+2+4+8s of backoff across five attempts.
TRANSIENT_STORE_RETRY_ATTEMPTS = 5
TRANSIENT_STORE_RETRY_INITIAL_SECONDS = 1.0
TRANSIENT_STORE_RETRY_MAX_SECONDS = 8.0

# The SQLSTATEs Postgres aborts a transaction with when it lost a conflict another transaction
# won; the same work re-run from its start then succeeds. Every other error is the work's own.
DEADLOCK_DETECTED = "40P01"
SERIALIZATION_FAILURE = "40001"
# A lost conflict clears once the winner commits, so a few quick re-runs suffice; a transaction
# losing three in a row is contended by design and must fail loud. Deadlock detection itself waits
# deadlock_timeout (1s) first, so the backoff only spreads the losers apart.
TRANSACTION_CONFLICT_ATTEMPTS = 3
TRANSACTION_CONFLICT_RETRY_INITIAL_SECONDS = 0.05
TRANSACTION_CONFLICT_RETRY_MAX_SECONDS = 1.0

# Role session defaults the release step sets (app/db/role_timeouts.py). Room for the app's slowest
# statements (an account's cascade delete, the retention purge's unbatched DELETE per table); a
# runaway past it would hold one of PgBouncer's few server connections.
APP_STATEMENT_TIMEOUT = "2min"
# A row lock held this long is a stuck transaction; queueing requests behind it only spreads the stall.
APP_LOCK_TIMEOUT = "30s"
# A unit does no outside I/O before it commits (after-commit effects run after), so idling this
# long inside one is a leaked transaction holding its locks and a server connection.
APP_IDLE_IN_TRANSACTION_SESSION_TIMEOUT = "2min"
# The migrator validates constraints and builds indexes over whole tables; each Alembic migration
# bounds itself further (MIGRATION_STATEMENT_TIMEOUT in app/db/migrations/env.py).
MIGRATOR_STATEMENT_TIMEOUT = "1h"
# Unbounded: the migrator's waits are the advisory locks that queue one release runner behind
# another's whole run, and each migration sets its own table-lock bound after taking them.
MIGRATOR_LOCK_TIMEOUT = "0"
MIGRATOR_IDLE_IN_TRANSACTION_SESSION_TIMEOUT = "10min"

# arq's own 1s default is overrun by a booting worker's busy event loop on a loaded box.
ARQ_REDIS_CONNECT_TIMEOUT_SECONDS = 10
