"""App events finding the right tasks on the real database, and never the wrong ones."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, MINUTE, World

from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.app_event_models import AppEvent
from app.models.scheduler_models import DeactivationReason
from app.services.tasks.engine import hearing
from app.services.tasks.engine.arriving import receive
from app.services.tasks.engine.hearing import hear
from app.services.tasks.engine.pausing import pause_for
from app.services.tasks.reading import require_task
from app.services.triggers.event_key import key_of
from app.services.triggers.trigger_gate import GateBypass, GateHold, GateRun, GateSkip

THEM = "6812f0b3c9a14e2b7d5a9b02"
MAIL = "gmail_new_message"


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    await make_user(THEM)
    here = World(pg_engine, datetime(2027, 1, 4, 0, 30, tzinfo=UTC))
    await here.move_to(here.zone)
    return here


@pytest.fixture(autouse=True)
def gate() -> Iterator[AsyncMock]:
    """Answer every Only if with yes, until a test says otherwise."""
    with patch.object(hearing, "decide_gate", AsyncMock(return_value=GateRun())) as decide:
        yield decide


def _mail(key: str = "m1", **fields: object) -> AppEvent:
    payload = {"message_id": key, "sender": "sam@acme.com", "subject": "Invoice", **fields}
    return AppEvent(trigger_name=MAIL, payload=payload, key=key, user_id=ME)


def _from(address: str) -> dict[str, object]:
    return {"field_name": "sender", "operator": "contains", "value": address}


async def _heard(world: World, task_id: str) -> list[str]:
    """Return the keys of every event a task has, read or not."""
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT event_key FROM task_events WHERE task_id = :id ORDER BY received_at"),
            {"id": task_id},
        )
        return [str(row[0]) for row in rows]


async def test_an_email_reaches_every_task_that_wants_it_and_no_other(world: World) -> None:
    acme, globex, everything, done = [await world.make() for _ in range(4)]
    await world.listen(acme, conditions=[_from("acme.com")])
    await world.listen(globex, conditions=[_from("globex.com")])
    await world.listen(everything)
    await world.listen(done)
    await world.change(done, is_done=True)
    assert await hear(_mail(), world.now) == 2
    heard = [await _heard(world, task) for task in (acme, globex, everything, done)]
    assert heard == [["m1"], [], ["m1"], []]


async def test_another_persons_email_never_reaches_your_task(world: World) -> None:
    task = await world.make()
    await world.listen(task)
    event = AppEvent(trigger_name=MAIL, payload={}, key="m1", user_id=THEM)
    assert await hear(event, world.now) == 0
    nobodys = AppEvent(trigger_name=MAIL, payload={}, key="m1")
    assert await hear(nobodys, world.now) == 0


async def test_a_repository_you_did_not_pick_does_not_wake_the_task(world: World) -> None:
    task = await world.make()
    await world.listen(task, trigger_name="github_pr_event", provider_trigger_ids=["ti_1"])
    for picked, heard in (("ti_2", 0), (None, 0), ("ti_1", 1)):
        pr = AppEvent(
            trigger_name="github_pr_event",
            payload={"title": "Fix"},
            key="1",
            user_id=ME,
            provider_trigger_id=picked,
        )
        assert await hear(pr, world.now) == heard


async def test_one_that_names_no_user_is_found_by_its_instance(world: World) -> None:
    task = await world.make()
    await world.listen(task, trigger_name="gmail_poll_inbox", provider_trigger_ids=["ti_1"])
    polled = AppEvent(
        trigger_name="gmail_poll_inbox", payload={}, key="m1", provider_trigger_id="ti_1"
    )
    assert await hear(polled, world.now) == 1


async def test_what_only_if_turns_away_starts_nothing_and_is_not_heard(
    world: World, gate: AsyncMock
) -> None:
    task = await world.make()
    await world.listen(task)
    gate.return_value = GateSkip("Newsletter", 0.99)
    assert await hear(_mail(), world.now) == 0
    assert await _heard(world, task) == []
    gate.return_value = GateRun()
    assert await hear(_mail(), world.now) == 1


async def test_quiet_hours_hold_an_email_and_an_urgent_one_breaks_through(
    world: World, gate: AsyncMock
) -> None:
    task = await world.make()
    await world.listen(task)
    morning = world.now + 8 * HOUR
    gate.return_value = GateHold(morning)
    await hear(_mail("held"), world.now)
    assert (await world.trigger(task)).next_fire_at == morning
    gate.return_value = GateBypass("the site is down")
    await hear(_mail("urgent"), world.now)
    assert (await world.trigger(task)).next_fire_at == world.now


async def test_a_meeting_about_to_start_does_not_wait_for_a_quiet_minute(world: World) -> None:
    task = await world.make()
    name = "calendar_event_starting_soon"
    await world.listen(task, trigger_name=name, integration_id="googlecalendar")
    soon = AppEvent(trigger_name=name, payload={}, key="standup:10:00", user_id=ME, is_timed=True)
    assert await hear(soon, world.now) == 1
    assert (await world.trigger(task)).next_fire_at == world.now


async def test_one_meeting_on_three_calendars_wakes_the_task_once(world: World) -> None:
    task = await world.make()
    name = "calendar_event_starting_soon"
    await world.listen(task, trigger_name=name, integration_id="googlecalendar")
    seen = [
        AppEvent(
            trigger_name=name,
            payload={"calendar_id": calendar},
            key=key_of({"calendar_id": calendar}, "standup:10:00"),
            user_id=ME,
        )
        for calendar in ("work", "home", "team")
    ]
    assert sum(await asyncio.gather(*(hear(event, world.now) for event in seen))) == 1


async def test_ten_red_builds_of_one_branch_count_once_an_hour(world: World) -> None:
    task = await world.make()
    hold = {"key_fields": ["subject"], "seconds": 3600}
    await world.listen(task, repeat_cooldown=hold)
    heard = 0
    for n in range(10):
        heard += await hear(_mail(f"m{n}", subject="CI failed on main"), world.now)
        world.now += 5 * MINUTE
    heard += await hear(_mail("other", subject="CI failed on dev"), world.now)
    world.now += HOUR
    heard += await hear(_mail("later", subject="CI failed on main"), world.now)
    assert heard == 3


async def test_a_task_waiting_for_a_reply_is_done_the_moment_it_comes(world: World) -> None:
    task = await world.make()
    after = await world.make({"kind": "task", "after_task_id": task})
    await world.listen(task, action="complete")
    assert await hear(_mail(), world.now) == 1
    done = await require_task(ME, task)
    assert done.completed_by is not None
    assert done.completed_by.value == "trigger"
    assert await hear(_mail("again"), world.now) == 0
    assert await world.tick() == 1
    assert len(await world.runs(after)) == 1


async def test_being_told_happens_once_even_when_the_job_runs_again(world: World) -> None:
    task = await world.make()
    await world.listen(task, action="notify", max_fires=1)
    await hear(_mail(), world.now)
    await hear(_mail(), world.now)
    await hear(_mail("m2"), world.now)
    async with world.db.connect() as connection:
        owed = await connection.scalar(text("SELECT count(*) FROM outbox WHERE effect = 'tell'"))
    assert owed == 1
    assert await world.runs(task) == []


async def test_one_broken_listener_is_tried_again_without_the_others_hearing_twice(
    world: World,
) -> None:
    broken, fine = await world.make(title="Broken"), await world.make()
    await world.listen(broken)
    await world.listen(fine)

    async def _receive(trigger: object, *args: object, **how: object) -> bool:
        if getattr(trigger, "task_id", None) == broken:
            raise RuntimeError("boom")
        return await receive(trigger, *args, **how)  # type: ignore[arg-type]  # passes through what hear gave

    with patch.object(hearing, "receive", _receive), pytest.raises(ExceptionGroup, match="1 of 2"):
        await hear(_mail(), world.now)
    assert await hear(_mail(), world.now) == 1
    assert (await _heard(world, broken), await _heard(world, fine)) == (["m1"], ["m1"])


async def test_a_task_you_switched_off_is_not_even_considered(
    world: World, gate: AsyncMock
) -> None:
    mine, lapsed = await world.make(), await world.make()
    await world.listen(mine)
    await world.listen(lapsed)
    await world.change(mine, is_paused=True)
    await pause_for(
        await require_task(ME, lapsed), DeactivationReason.SUBSCRIPTION_LAPSED, world.now
    )
    assert await hear(_mail(), world.now) == 1
    assert gate.await_count == 1
    assert (await _heard(world, mine), await _heard(world, lapsed)) == ([], ["m1"])


# ---- last days ----


async def test_waiting_for_a_reply_that_never_comes_says_so_once(world: World) -> None:
    task = await world.make()
    await world.listen(task, expires_at=world.now + 2 * DAY, set_by="gaia")
    await world.live_through(10 * DAY)
    (first, *looks) = await world.runs(task)
    assert first.cause.value == "resume"
    assert first.started_at - datetime(2027, 1, 6, 0, 30, tzinfo=UTC) < timedelta(minutes=1)
    assert all(run.cause.value == "schedule" for run in looks)


async def test_a_listener_that_did_hear_something_ends_quietly(world: World) -> None:
    task = await world.make()
    await world.listen(task, expires_at=world.now + 2 * DAY)
    await world.make()
    await hear(_mail(), world.now)
    await world.live_through(DAY)
    assert len(await world.runs(task)) == 1
    world.now += 2 * DAY
    await world.tick()
    assert (await world.trigger(task)).status.value == "ended"
    assert len(await world.runs(task)) == 1


async def test_a_quiet_mail_thread_closes_but_not_while_someone_owes_a_reply(
    world: World,
) -> None:
    quiet, owed = await world.make(), await world.make()
    async with world.db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE tasks SET external_ref_source = 'gmail_thread', external_ref_id = id,"
                " expires_at = :at, flags = CASE WHEN id = :owed THEN ARRAY['needs_reply'] ELSE '{}' END"
            ),
            {"at": world.now + DAY, "owed": owed},
        )
    await world.live_through(5 * DAY)
    world.now += DAY
    await world.tick()
    assert (await require_task(ME, quiet)).completed_at is not None
    assert (await require_task(ME, owed)).completed_at is None
    assert await world.runs(quiet) == []


async def test_new_mail_gives_a_thread_another_week(world: World) -> None:
    task = await world.make()
    await world.listen(task)
    async with world.db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE tasks SET external_ref_source = 'gmail_thread', external_ref_id = 't1',"
                " expires_at = :at"
            ),
            {"at": world.now + DAY},
        )
    await hear(_mail(thread_id="t1"), world.now)
    stored = await task_repository.get(task, user_id=ME)
    assert stored is not None
    assert stored.expires_at == world.now + 7 * DAY


async def test_a_task_whose_last_day_passed_wraps_up_once(world: World) -> None:
    task = await world.make({"kind": "schedule", "cron": "0 9 1 1 *"})
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE tasks SET expires_at = :at"), {"at": world.now + DAY})
    world.now += DAY + MINUTE
    assert await world.tick() == 1
    await world.play(task)
    world.now += DAY
    assert await world.tick() == 0
    triggers = await task_trigger_repository.for_tasks(ME, [task])
    assert len(triggers[task]) == 1
