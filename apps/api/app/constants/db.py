"""Database constants.

Postgres advisory lock ids live here, not beside the engine: importing them
from app.db.postgresql drags sqlalchemy and asyncpg (130 modules, ~140 ms)
into every importer, including the graph builder and the test helpers that
only need the integer.
"""

# Serializes Alembic migrations: concurrent starters (API replicas, the worker, xdist
# workers) would each apply the same revision; app/db/migrations/env.py takes it.
SCHEMA_BOOTSTRAP_LOCK_ID = 743_001_993

# Same race in langgraph's checkpointer/store setup(): its CREATE TABLE IF NOT EXISTS
# collides on pg_type ("checkpoint_migrations") when two starters run it at once.
LANGGRAPH_SETUP_LOCK_ID = 743_001_994
# A waiter for that lock asks again on a timer instead of blocking in a statement:
# setup() builds indexes CONCURRENTLY, which wait for every open transaction, a
# blocked lock wait included, so a blocking waiter and the holder hang each other.
LANGGRAPH_SETUP_LOCK_POLL_SECONDS = 0.5
# Two minutes of asking, then setup fails loud: far beyond one starter's DDL.
LANGGRAPH_SETUP_LOCK_ATTEMPTS = 240

# The class half of the (class, hashtext(integration_id)) transaction lock that serializes
# replacing one id's stored tools: the API and the worker both store a provider's tools at boot.
INTEGRATION_TOOLS_LOCK_CLASS = 743_001_995

# A transient Mongo failure is retried long enough to outlast a replica-set
# election (~12s): 1+2+4+8s of backoff across five attempts.
MONGO_TRANSIENT_RETRY_ATTEMPTS = 5
MONGO_TRANSIENT_RETRY_INITIAL_SECONDS = 1.0
MONGO_TRANSIENT_RETRY_MAX_SECONDS = 8.0

# The server's codes for a write that would pass the 16 MB document cap: BSONObjectTooLarge,
# and the two an update or upsert that grows a document past it has carried.
MONGO_TOO_LARGE_CODES = frozenset({10334, 17419, 17420})

# arq's own 1s default is overrun by a booting worker's busy event loop on a loaded box.
ARQ_REDIS_CONNECT_TIMEOUT_SECONDS = 10
