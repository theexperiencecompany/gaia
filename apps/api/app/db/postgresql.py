"""
PostgreSQL Database Configuration.

This module provides SQLAlchemy setup for PostgreSQL database connection.
"""

from collections.abc import AsyncGenerator, Awaitable
from contextlib import asynccontextmanager
import json
import re
import ssl
import time
from typing import Final, TypeVar, cast, override
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from sqlalchemy import MetaData, event
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import AsyncAdaptedQueuePool, ConnectionPoolEntry
from sqlalchemy.pool.base import _ConnectionRecord

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers
from app.db.metrics import POOL_WAIT_SECONDS
from app.db.schema_migrations import require_schema_not_behind, upgrade_to_head
from app.db.store_timing import instrument_postgres
from app.utils.background_tasks import drain_background_tasks
from shared.py.wide_events import log

_T = TypeVar("_T")

#: How long a script waits, once its work is done, for the writes that work detached.
_SCRIPT_TAIL_SECONDS = 30.0

#: Postgres's own default names, so the tables create_all built before Alembic owned
#: the schema (which left naming to the server) match what migrations name now.
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "%(table_name)s_%(column_0_N_name)s_key",
    "ck": "%(table_name)s_%(constraint_name)s_check",
    "fk": "%(table_name)s_%(column_0_N_name)s_fkey",
    "pk": "%(table_name)s_pkey",
}


class Base(DeclarativeBase):
    """Every Postgres table's declarative base; Alembic diffs the schema against its metadata."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


#: libpq sslmodes asyncpg takes as they are: each encrypts without verifying the server.
UNVERIFIED_SSLMODES = frozenset({"allow", "prefer", "require"})
VERIFIED_SSLMODES = frozenset({"verify-ca", "verify-full"})
#: The sslrootcert value (libpq 16+) that names the operating system's trust store.
SYSTEM_ROOT_CERTS = "system"
AsyncpgSsl = bool | str | ssl.SSLContext


def _asyncpg_ssl(sslmode: str, sslrootcert: str | None) -> AsyncpgSsl:
    """Return asyncpg's ssl argument for a libpq sslmode, verifying the server when the mode says so."""
    if sslmode == "disable":
        return False
    if sslmode in UNVERIFIED_SSLMODES:
        return sslmode
    if sslmode not in VERIFIED_SSLMODES:
        raise ValueError(f"sslmode={sslmode} is not a libpq sslmode")
    if sslrootcert is None:
        raise ValueError(f"sslmode={sslmode} needs sslrootcert: a CA file, or {SYSTEM_ROOT_CERTS}")
    context = ssl.create_default_context(
        cafile=None if sslrootcert == SYSTEM_ROOT_CERTS else sslrootcert
    )
    context.check_hostname = sslmode == "verify-full"
    return context


def _adapt_url_for_asyncpg(postgres_url: str) -> tuple[str, dict[str, AsyncpgSsl]]:
    """Translate a libpq-style URL into the URL and connect args asyncpg accepts.

    asyncpg takes no sslmode or sslrootcert keyword, so both leave the URL and become its ssl argument.
    """
    parts = urlsplit(postgres_url)
    query = parse_qs(parts.query, keep_blank_values=True)
    sslmode = query.pop("sslmode", None)
    sslrootcert = query.pop("sslrootcert", None)
    connect_args: dict[str, AsyncpgSsl] = {}
    if sslmode:
        connect_args["ssl"] = _asyncpg_ssl(
            sslmode[0].lower(), sslrootcert[0] if sslrootcert else None
        )

    rebuilt_query = urlencode([(k, v) for k, vs in query.items() for v in vs])
    url = urlunsplit(parts._replace(scheme="postgresql+asyncpg", query=rebuilt_query))
    return url, connect_args


async def bootstrap_schema(conn: AsyncConnection) -> None:
    """Before the engine serves a query: migrate to head in development, elsewhere refuse a schema behind it."""
    await conn.run_sync(
        upgrade_to_head if settings.deployment.migrates_on_boot else require_schema_not_behind
    )


#: What a NUL inside a JSONB value is stored as: Postgres refuses U+0000 there.
NUL_STAND_IN = "\ufffd"
#: A JSON \u0000 escape, not one a preceding backslash turns into literal text.
_NUL_ESCAPE = re.compile(r"(?<!\\)((?:\\\\)*)\\u0000")


def postgres_json(value: object) -> str:
    """Serialize value for JSONB, writing each NUL as NUL_STAND_IN."""
    return _NUL_ESCAPE.sub(rf"\1\\u{ord(NUL_STAND_IN):04x}", json.dumps(value))


def without_nul(value: object) -> object:
    """Return value with each NUL in its text written as NUL_STAND_IN: a text column refuses U+0000, as JSONB does."""
    if isinstance(value, str):
        return value.replace("\x00", NUL_STAND_IN)
    if isinstance(value, tuple):
        return tuple(without_nul(item) for item in value)
    if isinstance(value, list):
        return [without_nul(item) for item in value]
    if isinstance(value, dict):
        return {key: without_nul(item) for key, item in value.items()}
    return value


def _bind_text_without_nul(
    _connection: object,
    _cursor: object,
    statement: str,
    parameters: object,
    _context: object,
    _executemany: bool,
) -> tuple[str, object]:
    return statement, without_nul(parameters)


#: asyncpg drops a prepared statement by timer after 5 minutes, and the timer keeps the context of
#: the run that first sent it alive until then. Its cache holds at most 100 without one.
_NO_STATEMENT_TIMERS: Final = {"max_cached_statement_lifetime": 0}


def create_postgres_engine(url: str, **options: object) -> AsyncEngine:
    """Build an engine on a libpq-style URL, with the SSL mapping, JSON codec and NUL handling every writer shares."""
    adapted, connect_args = _adapt_url_for_asyncpg(url)
    engine = create_async_engine(
        adapted,
        connect_args={**connect_args, **_NO_STATEMENT_TIMERS},
        json_serializer=postgres_json,
        # A DBAPIError's text otherwise carries the bound values: user queries, verbatim.
        hide_parameters=True,
        **options,
    )
    event.listen(engine.sync_engine, "before_cursor_execute", _bind_text_without_nul, retval=True)
    return engine


#: A connection used more recently than this is handed out without the pre-ping. The ping
#: costs three round trips (BEGIN, ";", ROLLBACK): 18 of a one-row read's 34 ms on production.
PING_AFTER_IDLE_SECONDS: Final = 5.0
_RETURNED_AT = "returned_at"


class TimedQueuePool(AsyncAdaptedQueuePool):
    """The app engine's pool: it times each checkout's wait, and pre-pings only a connection that sat idle."""

    @override
    def _do_get(self) -> ConnectionPoolEntry:
        started = time.perf_counter()
        try:
            entry = super()._do_get()
        finally:
            POOL_WAIT_SECONDS.observe(time.perf_counter() - started)
        returned_at = entry.info.get(_RETURNED_AT)
        if (
            isinstance(entry, _ConnectionRecord)
            and returned_at is not None
            and time.monotonic() - returned_at < PING_AFTER_IDLE_SECONDS
        ):
            entry.fresh = True  # what SQLAlchemy sets on a connection it has just opened
        return entry

    @override
    def _do_return_conn(self, record: ConnectionPoolEntry) -> None:
        record.info[_RETURNED_AT] = time.monotonic()
        super()._do_return_conn(record)


@lazy_provider(
    name="postgresql_engine",
    required_keys=[settings.POSTGRES_URL],
    strategy=MissingKeyStrategy.WARN,
    auto_initialize=False,
)
async def init_postgresql_engine() -> AsyncEngine:
    """
    Initialize PostgreSQL async engine with proper connection pooling.

    Returns:
        AsyncEngine: The SQLAlchemy async engine
    """
    log.debug(f"{LogTag.STARTUP} Initializing PostgreSQL async engine")

    engine = create_postgres_engine(
        settings.POSTGRES_URL,
        poolclass=TimedQueuePool,
        # A PgBouncer restart or failover closes pooled sockets; the ping catches one first.
        pool_pre_ping=True,
        pool_size=settings.POSTGRES_POOL_SIZE,
        max_overflow=settings.POSTGRES_MAX_OVERFLOW,
        pool_recycle=settings.POSTGRES_POOL_RECYCLE_SECONDS,
    )
    instrument_postgres(engine)

    async with engine.begin() as conn:
        await bootstrap_schema(conn)

    log.set(db={"connection_status": "connected", "backend": "postgresql"})
    log.info(f"{LogTag.STARTUP} PostgreSQL engine initialized for database")
    return engine


async def get_postgresql_engine() -> AsyncEngine:
    """Get the PostgreSQL engine from the lazy provider.

    Raises:
        RuntimeError: If the engine is not available.
    """
    engine = await providers.aget("postgresql_engine")
    if engine is None:
        raise RuntimeError("PostgreSQL engine not available")
    return cast(AsyncEngine, engine)


@asynccontextmanager
async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Get a SQLAlchemy session as an async context manager.

    Yields:
        AsyncSession: SQLAlchemy async session
    """
    engine = await get_postgresql_engine()
    async with AsyncSession(engine) as session:
        try:
            yield session
        finally:
            await session.close()


async def close_postgresql_db() -> None:
    """Close database connections during application shutdown."""
    try:
        if providers.is_initialized("postgresql_engine"):
            engine = await get_postgresql_engine()
            await engine.dispose()
            log.info(f"{LogTag.STARTUP} PostgreSQL connections closed")
    except Exception as e:
        log.error(
            f"{LogTag.STARTUP} Error closing PostgreSQL connections",
            error=str(e),
            error_type=type(e).__name__,
        )


async def run_with_postgres(work: Awaitable[_T]) -> _T:
    """Await a standalone script's work, and what it detached, with the Postgres engine its repositories use, closed after."""
    init_postgresql_engine()
    try:
        return await work
    finally:
        await drain_background_tasks(_SCRIPT_TAIL_SECONDS)
        await close_postgresql_db()
