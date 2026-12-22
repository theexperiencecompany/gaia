"""The mcp_credentials table in memory, so a credential test runs the statements the code sends."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from sqlalchemy import DateTime, Dialect, Table, event, select, update
from sqlalchemy.dialects import sqlite
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.db.repositories.mcp_credentials import MCPCredentialsRepository
from app.db.tables.oauth import MCPCredential

_COLUMNS = [column.name for column in MCPCredential.__table__.columns]


class _UtcDateTime(sqlite.DATETIME):
    """SQLite's datetime, read back in UTC: it stores no zone, where Postgres returns one."""

    def result_processor(
        self, dialect: Dialect, coltype: object
    ) -> Callable[[str | None], datetime | None]:
        parse = super().result_processor(dialect, coltype)
        return lambda stored: None if stored is None else parse(stored).replace(tzinfo=UTC)


@asynccontextmanager
async def credentials_engine() -> AsyncIterator[AsyncEngine]:
    """Yield an SQLite engine holding only mcp_credentials: other tables have Postgres-only types."""
    engine = create_async_engine("sqlite+aiosqlite://")
    engine.dialect.colspecs = {**engine.dialect.colspecs, DateTime: _UtcDateTime}

    @event.listens_for(engine.sync_engine, "connect")
    def _add_postgres_functions(connection: object, _record: object) -> None:
        # The table's CHECK calls it; SQLite has no such function.
        connection.create_function(  # type: ignore[attr-defined]  # the driver's own connection
            "num_nonnulls", -1, lambda *values: sum(value is not None for value in values)
        )

    table = MCPCredential.__table__
    assert isinstance(table, Table)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(table.create)
        yield engine
    finally:
        await engine.dispose()


class CredentialRows:
    """mcp_credentials holding rows; serving() points the token store and the repository at it."""

    def __init__(self, *rows: MCPCredential) -> None:
        #: What the table holds: the given rows, refreshed from it when serving() ends.
        self.rows = list(rows)
        self._stored_before_marking: dict[str, str] = {}

    def stored_before_marking(self, column: str, value: str) -> "CredentialRows":
        """Have another request store value in column between a failed read and its mark."""
        self._stored_before_marking = {column: value}
        return self

    @asynccontextmanager
    async def serving(self) -> AsyncIterator["CredentialRows"]:
        async with credentials_engine() as engine:

            @asynccontextmanager
            async def session() -> AsyncIterator[AsyncSession]:
                async with AsyncSession(engine) as opened:
                    yield opened

            mark = MCPCredentialsRepository.mark_unreadable

            async def mark_after_the_other_write(
                repository: MCPCredentialsRepository, *args: str, drop: bool = False
            ) -> None:
                if self._stored_before_marking:
                    async with engine.begin() as conn:
                        await conn.execute(
                            update(MCPCredential).values(self._stored_before_marking)
                        )
                await mark(repository, *args, drop=drop)

            async with session() as seeding:
                seeding.add_all(MCPCredential(**_values(row)) for row in self.rows)
                await seeding.commit()
            with (
                patch("app.services.mcp.mcp_token_store.get_db_session", session),
                patch("app.db.postgresql.get_postgresql_engine", AsyncMock(return_value=engine)),
                patch.object(
                    MCPCredentialsRepository, "mark_unreadable", mark_after_the_other_write
                ),
            ):
                try:
                    yield self
                finally:
                    await self._read_back(engine)

    async def _read_back(self, engine: AsyncEngine) -> None:
        """Refresh the rows the test holds, drop the deleted ones and add the ones the code created."""
        async with AsyncSession(engine, expire_on_commit=False) as reading:
            stored = {
                (row.user_id, row.integration_id): row
                for row in (await reading.execute(select(MCPCredential))).scalars()
            }
        kept = [row for row in self.rows if (row.user_id, row.integration_id) in stored]
        for row in kept:
            current = stored.pop((row.user_id, row.integration_id))
            for name in _COLUMNS:
                setattr(row, name, getattr(current, name))
        self.rows = [*kept, *stored.values()]


def _values(row: MCPCredential) -> dict[str, object]:
    """Return the columns the row sets; the rest take the table's defaults."""
    return {name: value for name in _COLUMNS if (value := getattr(row, name)) is not None}
