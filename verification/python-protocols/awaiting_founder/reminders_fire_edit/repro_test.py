"""Repro (scen-reminders-todos): reminder lifecycle writes that ignore what happened during/after a fire.

Real reminder scheduler + repository + tool on real Postgres + Redis + ARQ. Only outbound delivery and the paid check are
stubbed. Copied into apps/api/tests/contracts/postgres/ of a snapshot (same harness as reminder_edges).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
import os
from typing import Any
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from arq import create_pool
from arq.connections import RedisSettings
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.agents.tools.reminder_tool import update_reminder_tool
from app.models.reminder_models import CreateReminderRequest, ReminderModel, StaticReminderPayload
from app.services.reminder_service import reminder_scheduler
from app.utils.occurrence import occurrence_stamp
from shared.py.ids import new_object_id

TZ = "Asia/Kolkata"
GATE: asyncio.Event
DELIVERED: list[str] = []


@pytest.fixture(autouse=True)
async def arq_pool() -> AsyncIterator[None]:
    global GATE
    GATE = asyncio.Event()
    DELIVERED.clear()
    url = os.environ["REDIS_URL"].rsplit("/", 1)[0]
    pool = await create_pool(RedisSettings.from_dsn(url + "/11"))
    await pool.flushdb()
    reminder_scheduler.arq_pool = pool

    async def deliver(reminder: ReminderModel) -> None:
        DELIVERED.append(f"{reminder.id}#{reminder.occurrence_count}")
        await GATE.wait()

    with (
        patch(
            "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
            AsyncMock(return_value={}),
        ),
        patch("app.tasks.reminder_tasks.is_paid", AsyncMock(return_value=True)),
        patch("app.tasks.reminder_tasks._deliver_reminder", deliver),
        patch("app.tasks.reminder_tasks.proactive_destination", lambda _t: {}),
    ):
        yield
    await pool.flushdb()
    await pool.aclose()


def _cfg(user_id: str) -> dict[str, Any]:
    return {"configurable": {"user_id": user_id, "user_timezone": TZ}}


async def _row(engine: AsyncEngine, rid: str) -> dict[str, Any]:
    async with engine.connect() as c:
        r = (
            await c.execute(
                text(
                    "SELECT status, repeat, scheduled_at, stop_after, occurrence_count, max_occurrences, paused_at, pause_reason "
                    "FROM reminders WHERE id=:i"
                ),
                {"i": rid},
            )
        ).one()
    return dict(r._mapping)


async def _jobs() -> list[str]:
    assert reminder_scheduler.arq_pool is not None
    return sorted(j.job_id or "" for j in await reminder_scheduler.arq_pool.queued_jobs())


async def _create(
    user_id: str,
    repeat: str | None = "0 9 * * *",
    *,
    max_occurrences: int | None = None,
    scheduled_at: datetime | None = None,
) -> str:
    created = await reminder_scheduler.create_reminder(
        CreateReminderRequest(
            payload=StaticReminderPayload(title="Stand-up", body="time"),
            repeat=repeat,
            timezone=TZ,
            max_occurrences=max_occurrences,
            scheduled_at=scheduled_at,
        ),
        user_id,
    )
    return created.reminder_id


async def _fire_in_flight(engine: AsyncEngine, rid: str) -> tuple[asyncio.Task[Any], datetime]:
    """Claim and start a fire; return once the delivery is blocked on the gate (row EXECUTING)."""
    armed: datetime = (await _row(engine, rid))["scheduled_at"]
    stamp = datetime.fromtimestamp(occurrence_stamp(armed), UTC)
    task = asyncio.create_task(reminder_scheduler.process_task_execution(rid, stamp))
    for _ in range(200):
        await asyncio.sleep(0.05)
        if (await _row(engine, rid))["status"] == "executing" and DELIVERED:
            return task, armed
    raise AssertionError("fire never reached delivery")


def _local(dt: datetime) -> str:
    return dt.astimezone(ZoneInfo(TZ)).strftime("%a %Y-%m-%d %H:%M %Z")


async def test_cancel_during_fire(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    rid = await _create(user_id)
    task, armed = await _fire_in_flight(pg_engine, rid)
    print("\nfire in flight:", (await _row(pg_engine, rid))["status"], "armed", _local(armed))
    cancelled = await reminder_scheduler.cancel_task(rid, user_id)
    print(
        "user deletes the reminder mid-fire ->",
        cancelled,
        "row:",
        (await _row(pg_engine, rid))["status"],
    )
    GATE.set()
    await task
    row = await _row(pg_engine, rid)
    print(
        "after the fire ends: status =",
        row["status"],
        "next fire",
        _local(row["scheduled_at"]),
        "jobs:",
        await _jobs(),
    )
    assert row["status"] == "cancelled", f"deleted reminder came back as {row['status']!r}"


async def test_pause_during_fire(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    rid = await _create(user_id)
    task, _ = await _fire_in_flight(pg_engine, rid)
    paused = await reminder_scheduler.pause(rid, user_id)
    print("\nuser pauses mid-fire ->", paused, "row:", (await _row(pg_engine, rid))["status"])
    GATE.set()
    await task
    row = await _row(pg_engine, rid)
    print(
        "after the fire ends: status =",
        row["status"],
        "paused_at =",
        row["paused_at"],
        "jobs:",
        await _jobs(),
    )
    assert row["status"] == "paused", f"paused reminder came back as {row['status']!r}"


async def test_edit_repeat_during_fire(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    rid = await _create(user_id)
    task, _ = await _fire_in_flight(pg_engine, rid)
    result = await update_reminder_tool.coroutine(
        config=_cfg(user_id), reminder_id=rid, repeat="0 18 * * *"
    )
    print("\nedit mid-fire (repeat -> 18:00):", result)
    GATE.set()
    await task
    row = await _row(pg_engine, rid)
    print("after the fire ends: repeat =", row["repeat"], "next fire", _local(row["scheduled_at"]))
    assert row["scheduled_at"].astimezone(ZoneInfo(TZ)).hour == 18, (
        "next fire still follows the pre-edit schedule"
    )


async def test_stop_after_during_fire(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    rid = await _create(user_id)
    task, _ = await _fire_in_flight(pg_engine, rid)
    stop = (
        (datetime.now(UTC) + timedelta(hours=1))
        .astimezone(ZoneInfo(TZ))
        .strftime("%Y-%m-%d %H:%M:%S")
    )
    result = await update_reminder_tool.coroutine(
        config=_cfg(user_id), reminder_id=rid, stop_after=stop, stop_after_timezone_offset="+05:30"
    )
    print("\n'stop after today' mid-fire (stop_after =", stop, "IST):", result)
    GATE.set()
    await task
    row = await _row(pg_engine, rid)
    print(
        "after the fire ends: status =",
        row["status"],
        "next fire",
        _local(row["scheduled_at"]),
        "stop_after",
        row["stop_after"],
    )
    assert row["status"] == "completed", f"series kept going past the stop date: {row['status']}"


async def test_raise_max_on_finished_reminder(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    rid = await _create(user_id, max_occurrences=1)
    GATE.set()
    armed = (await _row(pg_engine, rid))["scheduled_at"]
    await reminder_scheduler.process_task_execution(
        rid, datetime.fromtimestamp(occurrence_stamp(armed), UTC)
    )
    print(
        "\nafter its 1 allowed fire:",
        {
            k: v
            for k, v in (await _row(pg_engine, rid)).items()
            if k in ("status", "occurrence_count", "max_occurrences")
        },
    )
    result = await update_reminder_tool.coroutine(
        config=_cfg(user_id), reminder_id=rid, max_occurrences=5
    )
    row = await _row(pg_engine, rid)
    print(
        "user: 'let it run 5 times' -> tool says",
        result,
        "row:",
        row["status"],
        "max",
        row["max_occurrences"],
        "jobs:",
        await _jobs(),
    )
    assert row["status"] != "completed", (
        "tool reported success, the reminder is still finished and will never fire"
    )


async def test_pause_resume_revives_cancelled(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    rid = await _create(user_id)
    assert await reminder_scheduler.cancel_task(rid, user_id)
    print("\ncancelled:", (await _row(pg_engine, rid))["status"])
    paused = await reminder_scheduler.pause(rid, user_id)
    print("pause on a cancelled reminder ->", paused, (await _row(pg_engine, rid))["status"])
    existing = await reminder_scheduler.get_reminder(rid, user_id)
    assert existing is not None
    await reminder_scheduler.resume(existing)
    row = await _row(pg_engine, rid)
    print(
        "resume ->", row["status"], "next fire", _local(row["scheduled_at"]), "jobs:", await _jobs()
    )
    assert row["status"] == "cancelled", f"a cancelled reminder is live again ({row['status']})"


async def test_pause_resume_refires_completed_one_shot(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    rid = await _create(user_id, repeat=None, scheduled_at=datetime.now(UTC) + timedelta(hours=2))
    GATE.set()
    armed = (await _row(pg_engine, rid))["scheduled_at"]
    await reminder_scheduler.process_task_execution(
        rid, datetime.fromtimestamp(occurrence_stamp(armed), UTC)
    )
    print("\none-shot fired:", (await _row(pg_engine, rid))["status"], "deliveries:", DELIVERED)
    await reminder_scheduler.pause(rid, user_id)
    existing = await reminder_scheduler.get_reminder(rid, user_id)
    assert existing is not None
    await reminder_scheduler.resume(existing)
    row = await _row(pg_engine, rid)
    print(
        "pause + resume ->",
        row["status"],
        "armed for",
        _local(row["scheduled_at"]),
        "(past: fires now), jobs:",
        await _jobs(),
    )
    await reminder_scheduler.process_task_execution(rid, None)
    print("deliveries:", DELIVERED)
    assert len(DELIVERED) == 1, f"a one-shot reminder was delivered {len(DELIVERED)} times"
