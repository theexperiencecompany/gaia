"""What one listener does with an event that reached it: the sentence it is judged by, and each thing it may do."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import HOUR, ME, MINUTE, World
from tests.helpers import at, captured_wide_event, connect_postgres_app, last_await

from app.constants.integrations import EVENT_ACCOUNT_ID_KEY
from app.constants.task_work import TaskCompleter
from app.constants.tasks import EVENT_QUIET, TriggerStatus
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.app_event_models import AppEvent
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.notification.notification_models import notification_id
from app.models.task_models import TaskDocument, TaskExtras, TaskTriggerDocument
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import making, writing
from app.services.tasks.engine import hearing
from app.services.tasks.engine.hearing import hear, offer
from app.services.triggers.trigger_gate import (
    GateBypass,
    GatedJob,
    GateHold,
    GateRun,
    GateSkip,
    automation_text,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.tasks import TaskTriggerFired
from shared.py.analytics.context import current_analytics_context

NOW = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
MAIL = "gmail_new_message"
OF_THREAD = {"field_name": "thread_id", "operator": "equals", "value": "t-1"}
ONLY_IF = {"kind": "authored", "condition": "It has an invoice", "author": "user", "enabled": True}


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NOW)


@dataclass
class Seams:
    gate: AsyncMock
    capture: MagicMock


@pytest.fixture(autouse=True)
def seams() -> Iterator[Seams]:
    """Answer every Only if with yes until a test says otherwise, and record what is counted."""
    seams = Seams(AsyncMock(return_value=GateRun()), MagicMock())
    with (
        patch.object(hearing, "decide_gate", seams.gate),
        patch.object(hearing, "capture", seams.capture),
    ):
        yield seams


def _mail(key: str = "m1", payload: dict[str, object] | None = None) -> AppEvent:
    said = {"message_id": key, "thread_id": "t-1", **(payload or {})}
    return AppEvent(trigger_name=MAIL, payload=said, key=key, user_id=ME)


async def _listener(world: World, **columns: object) -> TaskTriggerDocument:
    """Return a new listener for mail, of a task with words of its own."""
    task = await world.make(title="Chase the rent", body="Ask Sam")
    await world.listen(task, "mail", **columns)
    return await world.trigger(task)


async def _stored(trigger: TaskTriggerDocument) -> TaskTriggerDocument:
    found = await task_trigger_repository.get(trigger.id, user_id=ME)
    assert found is not None
    return found


async def _task(task_id: str) -> TaskDocument:
    found = await task_repository.get(task_id, user_id=ME)
    assert found is not None
    return found


async def _told(world: World) -> list[dict[str, object]]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT user_id, payload -> 'tell' FROM outbox WHERE effect = 'tell' ORDER BY seq")
        )
        told = [(str(user), dict(tell)) for user, tell in rows]
    assert {user for user, _ in told} <= {ME}
    return [tell for _, tell in told]


# ---- whether it is wanted ----


async def test_an_event_is_judged_by_what_the_task_says_and_the_threads_it_follows(
    world: World, seams: Seams
) -> None:
    trigger = await _listener(world, conditions=[OF_THREAD], gate=ONLY_IF)
    event = _mail()

    assert await offer(trigger, event, NOW)

    assert trigger.gate is not None
    seams.gate.assert_awaited_once_with(
        trigger.gate,
        GatedJob(
            id=trigger.id,
            user_id=ME,
            automation=automation_text("Chase the rent", "Ask Sam"),
            tracked_threads=frozenset({"t-1"}),
        ),
        trigger_name=MAIL,
        payload=event.payload,
    )


async def test_only_an_exact_thread_is_one_it_follows(world: World, seams: Seams) -> None:
    near = [
        {"field_name": "thread_id", "operator": "contains", "value": "t"},
        {"field_name": "subject", "operator": "equals", "value": "Rent"},
    ]
    await offer(await _listener(world, conditions=near), _mail(payload={"subject": "Rent"}), NOW)

    assert last_await(seams.gate).args[1].tracked_threads == frozenset()


@pytest.mark.parametrize("why", ["turned away", "task deleted"])
async def test_what_is_not_wanted_does_nothing_and_is_not_counted(
    world: World, seams: Seams, why: str
) -> None:
    trigger = await _listener(world)
    if why == "turned away":
        seams.gate.return_value = GateSkip(event="Invoice", certainty=0.9)
    else:
        await writing.delete_task(ME, trigger.task_id)

    assert await offer(trigger, _mail(), NOW) is False
    seams.capture.assert_not_called()


async def test_only_mail_of_the_account_and_time_it_listens_to_reaches_it(
    world: World, make_integration: MakeIntegration
) -> None:
    await make_integration("gmail")
    await connect_postgres_app(world.db, ME, "gmail")
    async with world.db.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_integration_accounts (id, user_id, integration_id, position,"
                " connected_account_id, label, connected_at)"
                " VALUES ('work', :me, 'gmail', 0, 'work', 'work', now())"
            ),
            {"me": ME},
        )
    await _listener(world, account_id="work")
    await _listener(world, expires_at=NOW + MINUTE)

    async with captured_wide_event() as event:
        heard = [
            await hear(_mail("m1", {EVENT_ACCOUNT_ID_KEY: "home"}), NOW),
            await hear(_mail("m2", {EVENT_ACCOUNT_ID_KEY: "work"}), NOW + MINUTE),
        ]

    assert heard == [1, 1]
    assert event["task_event"] == {"heard_by": 2, "wanted_by": 1}


async def test_listeners_that_break_are_named_by_how_many_and_the_rest_still_act(
    world: World, seams: Seams
) -> None:
    broken, fine = await _listener(world), await _listener(world)

    async def _judge(_gate: object, job: GatedJob, **_: object) -> GateRun:
        if job.id == broken.id:
            raise ConnectionError("no model")
        return GateRun()

    seams.gate.side_effect = _judge
    with pytest.raises(ExceptionGroup, match="1 of 2 listeners broke"):
        await hear(_mail(), NOW)

    assert (await _stored(fine)).last_event_at == NOW


async def test_what_acted_is_counted_as_an_apps_doing(world: World, seams: Seams) -> None:
    await _listener(world, conditions=[OF_THREAD], max_fires=2, fire_count=1)
    triggered_by = []
    seams.capture.side_effect = lambda *_: triggered_by.append(
        current_analytics_context().attribution.trigger
    )

    await hear(_mail(), NOW)

    seams.capture.assert_called_once_with(
        UserId(ME),
        TaskTriggerFired(trigger_name=MAIL, action="execute", condition_count=1, final_fire=True),
    )
    assert triggered_by == [Trigger.INTEGRATION_TRIGGER]


@pytest.mark.parametrize("counts", [{}, {"max_fires": 3, "fire_count": 1}])
async def test_one_with_more_to_hear_is_not_counted_as_its_last(
    world: World, seams: Seams, counts: dict[str, object]
) -> None:
    await offer(await _listener(world, **counts), _mail(), NOW)

    assert seams.capture.call_args.args[1].final_fire is False


# ---- starting its task ----


@pytest.mark.parametrize(
    ("is_timed", "verdict", "starts"),
    [
        (False, GateRun(), NOW + EVENT_QUIET),
        (True, GateRun(), NOW),
        (False, GateHold(until=NOW + HOUR), NOW + HOUR),
        (True, GateHold(until=NOW + HOUR), NOW + HOUR),
        (False, GateBypass(reason="the flight is cancelled"), NOW),
    ],
    ids=["a quiet minute", "about a moment", "held", "a moment, but held", "worth waking for"],
)
async def test_the_event_and_the_users_quiet_hours_say_when_its_run_starts(
    world: World,
    seams: Seams,
    is_timed: bool,
    verdict: GateRun | GateHold | GateBypass,
    starts: datetime,
) -> None:
    trigger = await _listener(world)
    seams.gate.return_value = verdict

    await offer(trigger, replace(_mail(), is_timed=is_timed), NOW)

    assert (await _stored(trigger)).next_fire_at == starts
    async with world.db.connect() as connection:
        kept = await connection.execute(
            text("SELECT event_key, payload ->> 'thread_id', interrupts_because FROM task_events")
        )
        why = verdict.reason if isinstance(verdict, GateBypass) else None
        assert kept.all() == [("m1", "t-1", why)]


async def test_mail_about_one_thing_starts_it_once_until_the_hold_is_over(world: World) -> None:
    held = {"key_fields": ["sender", "sent"], "seconds": 3600}
    trigger = await _listener(world, repeat_cooldown=held)

    heard = [
        await offer(trigger, _mail(key, {"sender": sender, "sent": NOW}), at_)
        for key, sender, at_ in (
            ("m1", "sam", NOW),
            ("m2", "sam", NOW + HOUR - MINUTE),
            ("m3", "ada", NOW + MINUTE),
            ("m4", "sam", NOW + HOUR),
        )
    ]

    assert heard == [True, False, True, True]


# ---- the other things it may do ----


async def test_being_told_names_the_task_and_ends_with_the_last_time_asked_for(
    world: World,
) -> None:
    trigger = await _listener(world, action="notify", max_fires=2)

    assert [await offer(trigger, _mail("m1"), NOW)] == [True]
    once = await _stored(trigger)
    assert (once.fire_count, once.last_event_at, once.status) == (1, NOW, TriggerStatus.ACTIVE)
    await offer(once, _mail("m2"), NOW)

    assert (await _stored(trigger)).status is TriggerStatus.ENDED
    first, _ = await _told(world)
    assert (first["id"], first["user_id"]) == (
        notification_id(ME, "task_event", f"{trigger.id}:m1"),
        ME,
    )
    assert at(first, "facts", 0, "task") == "Chase the rent"
    assert (first["source"], first["details"]) == (
        "todo_trigger",
        {"kind": "task", "task_id": trigger.task_id},
    )


async def test_being_told_waits_out_its_cooldown_whatever_the_mail_is_about(world: World) -> None:
    trigger = await _listener(world, action="notify", cooldown_seconds=3600)

    told = [
        await offer(trigger, _mail(key), at_)
        for key, at_ in (("m1", NOW), ("m2", NOW + HOUR - MINUTE), ("m3", NOW + HOUR))
    ]

    assert told == [True, False, True]


async def test_a_run_is_never_held_off_by_the_cooldown_of_being_told(world: World) -> None:
    trigger = await _listener(world, cooldown_seconds=3600)

    assert [await offer(trigger, _mail(key), NOW) for key in ("m1", "m2")] == [True, True]


async def test_the_event_a_task_waited_for_finishes_it_once(world: World) -> None:
    trigger = await _listener(world, action="complete")

    assert [await offer(trigger, _mail(key), NOW) for key in ("m1", "m2")] == [True, False]

    done = await _task(trigger.task_id)
    assert (done.completed_by, done.completed_at) == (TaskCompleter.TRIGGER, NOW)


async def test_one_deleted_while_its_event_was_judged_is_not_finished(
    world: World, seams: Seams
) -> None:
    trigger = await _listener(world, action="complete")

    async def _judge(*_: object, **__: object) -> GateRun:
        await writing.delete_task(ME, trigger.task_id)
        return GateRun()

    seams.gate.side_effect = _judge

    assert await offer(trigger, _mail(), NOW) is False


@pytest.mark.parametrize(
    ("trigger_name", "thread", "lives_on"),
    [
        (MAIL, "t-1", True),
        ("gmail_email_sent", "t-1", True),
        (MAIL, "t-2", False),
        ("github_pr_event", "t-1", False),
    ],
)
async def test_only_mail_of_its_own_thread_keeps_a_followed_thread_another_week(
    world: World, seams: Seams, trigger_name: str, thread: str, lives_on: bool
) -> None:
    task = await making.make_task(
        ME,
        TaskCreateRequest.model_validate({"title": "Lease", "assignee": "gaia"}),
        "UTC",
        TaskExtras(external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1")),
    )
    await world.listen(task.id, trigger_name=trigger_name)
    trigger = await world.trigger(task.id)

    await offer(
        trigger, replace(_mail(payload={"thread_id": thread}), trigger_name=trigger_name), NOW
    )

    # Mail on its own thread is a conversation, whether or not a condition names the thread.
    assert last_await(seams.gate).args[1].tracked_threads == frozenset({"t-1"})
    assert (await _task(task.id)).expires_at == (NOW + timedelta(days=7) if lives_on else None)
