"""Where the test suite's Redis DBs sit; read by helpers.py and by the mutation runner."""

import os

# Resolved DB is never 0 (the app's live DB, flushed by the test teardown).
# GAIA_REDIS_DB_BASE (default 8) moves the high-DB block; CI lanes get 8 + r*32
# (scripts/ci/test-services.sh runs Redis with --databases 448).
try:
    DB_BLOCK_START = int(os.environ.get("GAIA_REDIS_DB_BASE", "8"))
except ValueError:
    DB_BLOCK_START = 8
# Each lane owns a 32-DB stripe, giving 24 flushable DBs (8-31 for base 8,
# 40-63 for base 40, ...) with DB 0 of the server untouched.
STRIPE = 32
STRIPE_BASE = DB_BLOCK_START - (DB_BLOCK_START % STRIPE)
# Workers past this many wrap onto a DB another worker already flushes.
DB_BLOCK_SIZE = STRIPE - (DB_BLOCK_START % STRIPE)


def worker_db(configured_db: int, worker_num: int) -> int:
    """Return worker_num's DB in this lane's block: distinct for the first DB_BLOCK_SIZE workers, never 0.

    A pinned non-zero DB only shifts where the rotation starts, so two workers never share one.
    """
    return DB_BLOCK_START + (configured_db + worker_num) % DB_BLOCK_SIZE
