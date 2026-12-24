"""A user who moves: what repeats on their clock keeps its hour there, from the next time on."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, ME, World
from tests.helpers import present

from app.services.user_timezone import set_user_timezone
from app.utils.errors import AppError


async def test_a_nine_oclock_task_is_at_nine_where_they_are_now(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user(ME)
    world = World(pg_engine, datetime.now(UTC))
    task = await world.make({"kind": "schedule", "cron": "0 9 * * *"})

    user = await set_user_timezone(ME, "America/New_York")

    moved = present((await world.trigger(task)).next_fire_at)
    assert user.timezone == "America/New_York"
    assert moved.astimezone(ZoneInfo("America/New_York")).hour == 9
    assert datetime.now(UTC) < moved <= datetime.now(UTC) + DAY


async def test_nobody_is_moved_without_an_account(pg_engine: AsyncEngine) -> None:
    with pytest.raises(AppError) as refused:
        await set_user_timezone(ME, "America/New_York")

    assert refused.value.status_code == 404
