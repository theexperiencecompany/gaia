"""A timestamp column refuses a naive datetime instead of letting the session's zone pick its instant."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import StatementError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser, SetDatabaseSetting

from app.db.tables.identity import UserRow

USER = "6650a1b2c3d4e5f6a7b8c9d0"


async def test_a_naive_datetime_is_refused_where_the_session_zone_would_shift_it(
    pg_engine: AsyncEngine, make_user: MakeUser, database_setting: SetDatabaseSetting
) -> None:
    await database_setting("timezone", "Asia/Kolkata")
    await make_user(USER)

    with pytest.raises(StatementError, match="naive datetime"):
        async with pg_engine.begin() as connection:
            await connection.execute(
                update(UserRow)
                .where(UserRow.id == USER)
                .values(last_active_at=datetime(2026, 3, 4, 12, 0))
            )


async def test_an_aware_datetime_round_trips_to_the_same_instant(
    pg_engine: AsyncEngine, make_user: MakeUser, database_setting: SetDatabaseSetting
) -> None:
    await database_setting("timezone", "Asia/Kolkata")
    await make_user(USER)
    instant = datetime(2026, 3, 4, 12, 0, tzinfo=UTC)

    async with pg_engine.begin() as connection:
        await connection.execute(
            update(UserRow).where(UserRow.id == USER).values(last_active_at=instant)
        )
        stored = await connection.scalar(select(UserRow.last_active_at).where(UserRow.id == USER))

    assert stored == instant


async def test_a_naive_datetime_in_a_filter_is_refused(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user(USER)

    with pytest.raises(StatementError, match="naive datetime"):
        async with pg_engine.connect() as connection:
            await connection.execute(
                select(UserRow.id).where(UserRow.created_at < datetime(2026, 3, 4))
            )
