"""The nightly totals on real Postgres: each finished day counted once, and no deletion changes it."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation

from app.db.repositories.daily_product_totals import daily_product_totals_repository as totals
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.models.user_models import UserDocument
from app.workers.tasks.product_total_tasks import count_product_totals
from shared.py.ids import new_object_id

DAY = date(2026, 11, 3)
NOON = datetime(2026, 11, 3, 12, tzinfo=UTC)


async def _user(at: datetime, *, pro: bool = False) -> str:
    user = await user_repository.create(
        UserDocument(email=f"{new_object_id()}@gaia.dev", name="U", created_at=at)
    )
    if pro:
        await subscription_repository.create(
            SubscriptionDocument(
                dodo_subscription_id=f"sub_{user.id}",
                user_id=user.id,
                product_id="p",
                status=SubscriptionStatus.ACTIVE,
                created_at=at,
            )
        )
    return user.id


async def _insert(engine: AsyncEngine, statement: str, *rows: Mapping[str, object]) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(statement), [dict(row) for row in rows])


async def _say(engine: AsyncEngine, user_id: str, *moments: datetime, surface: str = "web") -> None:
    conversation_id = new_object_id()
    await ensure_postgres_conversation(engine, conversation_id, user_id)
    await _insert(
        engine,
        "UPDATE conversations SET source = :surface WHERE conversation_id = :id",
        {"surface": surface, "id": conversation_id},
    )
    await _insert(
        engine,
        "INSERT INTO conversation_entries (id, conversation_id, user_id, seq, entry_id, at, kind)"
        " VALUES (:id, :c, :u, :seq, :entry, :at, 'user_message')",
        *(
            {
                "id": new_object_id(),
                "c": conversation_id,
                "u": user_id,
                "seq": seq,
                "entry": f"e{seq}",
                "at": at,
            }
            for seq, at in enumerate(moments, start=1)
        ),
    )


async def _run_workflow(engine: AsyncEngine, user_id: str, *moments: datetime) -> None:
    workflow_id = new_object_id()
    await _insert(
        engine,
        "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, created_at)"
        " VALUES (:id, :u, 'wf', 'manual', 'now', now())",
        {"id": workflow_id, "u": user_id},
    )
    await _insert(
        engine,
        "INSERT INTO workflow_executions (execution_id, workflow_id, user_id, started_at)"
        " VALUES (:id, :w, :u, :at)",
        *({"id": new_object_id(), "w": workflow_id, "u": user_id, "at": at} for at in moments),
    )


async def _send_briefs(engine: AsyncEngine, user_id: str, *moments: datetime) -> None:
    await _insert(
        engine,
        "INSERT INTO briefings (id, user_id, date, payload, created_at)"
        """ VALUES (:id, :u, :day, '{"form": "edition"}', :at)""",
        *(
            {"id": new_object_id(), "u": user_id, "day": DAY + timedelta(days=n), "at": at}
            for n, at in enumerate(moments)
        ),
    )


async def _stored(engine: AsyncEngine) -> set[tuple[str, str, str, int]]:
    async with engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT metric, plan, surface, count FROM daily_product_totals")
        )
        return {tuple(row) for row in rows}


async def test_a_day_runs_from_midnight_to_midnight_for_every_metric(
    pg_engine: AsyncEngine,
) -> None:
    start = datetime(2026, 11, 3, tzinfo=UTC)
    end = start + timedelta(days=1)
    # One a moment too early, two inside (the first at the stroke of midnight), one too late.
    moments = (start - timedelta(microseconds=1), start, NOON, end)
    for at in moments:
        await _user(at)
    person = await _user(NOON - timedelta(days=30))
    await _say(pg_engine, person, *moments)
    await _run_workflow(pg_engine, person, *moments)
    await _send_briefs(pg_engine, person, *moments)

    assert await totals.count_day(DAY) == 5

    assert await _stored(pg_engine) == {
        ("signups", "free", "all", 2),
        ("messages", "free", "web", 2),
        ("active_users", "free", "all", 1),
        ("workflow_runs", "free", "all", 2),
        ("briefs", "free", "all", 2),
    }


async def test_every_metric_is_split_by_plan_and_messages_by_surface_too(
    pg_engine: AsyncEngine,
) -> None:
    free, pro, ended = await _user(NOON), await _user(NOON, pro=True), await _user(NOON, pro=True)
    await _insert(
        pg_engine,
        "UPDATE subscriptions SET status = 'cancelled' WHERE user_id = :id",
        {"id": ended},
    )
    await _say(pg_engine, free, NOON)
    await _say(pg_engine, pro, NOON, NOON)
    await _say(pg_engine, pro, NOON, surface="telegram")
    for person in (free, pro, ended):
        await _run_workflow(pg_engine, person, NOON)
        await _send_briefs(pg_engine, person, NOON)

    await totals.count_day(DAY)

    assert await _stored(pg_engine) == {
        ("signups", "free", "all", 2),
        ("signups", "pro", "all", 1),
        ("messages", "free", "web", 1),
        ("messages", "pro", "web", 2),
        ("messages", "pro", "telegram", 1),
        ("active_users", "free", "all", 1),
        ("active_users", "pro", "all", 1),
        ("workflow_runs", "free", "all", 2),
        ("workflow_runs", "pro", "all", 1),
        ("briefs", "free", "all", 2),
        ("briefs", "pro", "all", 1),
    }


async def test_an_account_erased_later_changes_no_total(pg_engine: AsyncEngine) -> None:
    gone = await _user(NOON)
    await _say(pg_engine, gone, NOON)
    await totals.count_day(DAY)
    before = await _stored(pg_engine)

    await user_repository.delete(gone)
    assert await totals.count_day(DAY) == 0

    assert await _stored(pg_engine) == before


async def test_the_night_makes_up_missed_days_and_never_counts_today(
    pg_engine: AsyncEngine,
) -> None:
    now = datetime.now(UTC)
    for ago in (0, 1, 3, 9):
        await _user(now - timedelta(days=ago))

    first, second = await count_product_totals({}), await count_product_totals({})

    async with pg_engine.connect() as connection:
        days = {
            row[0] for row in await connection.execute(text("SELECT day FROM daily_product_totals"))
        }
    assert days == {(now - timedelta(days=ago)).date() for ago in (1, 3)}
    assert f"{(now - timedelta(days=1)).date()}=1" in first
    assert f"{(now - timedelta(days=1)).date()}=" not in second


async def test_the_table_has_no_column_for_a_person(pg_engine: AsyncEngine) -> None:
    async with pg_engine.connect() as connection:
        columns = {
            row[0]
            for row in await connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'daily_product_totals'"
                )
            )
        }
    assert columns == {"day", "metric", "plan", "surface", "count"}


pytestmark = pytest.mark.usefixtures("pg_engine")
