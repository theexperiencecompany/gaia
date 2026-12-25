"""What starts a task: each read of the triggers finds what its name says, and each clock is set right."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

from app.constants.account_deletion import DeletionSurface
from app.constants.tasks import BlindReason, TriggerSetter, TriggerStatus, WebhookSigning
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.task_triggers import task_trigger_repository as triggers
from app.db.repositories.tasks import task_repository
from app.models.account_deletion_models import AccountDeletionDocument
from app.models.payment_models import PlanType
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import (
    TaskDocument,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskWatch,
    WatchNote,
)
from app.models.watch_models import WatchKept, WatchMemory, WatchPick
from app.services.tasks.clocks import follow_the_user, next_time, restart_clocks, spread_offset
from app.services.tasks.engine.next_look import gaias_check, look_at
from shared.py.ids import new_object_id

ME, OTHER = "6812f0b3c9a14e2b7d5a9b01", "6812f0b3c9a14e2b7d5a9b02"
KOLKATA = "Asia/Kolkata"
NOW = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
MAIL = {"kind": "event", "trigger_name": "gmail_new_message", "integration_id": "gmail"}
DAILY = {"kind": "schedule", "cron": "0 9 * * *"}
WATCH = {"kind": "watch"}


@pytest.fixture(autouse=True)
async def _people(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> None:
    for person in (ME, OTHER):
        await make_user(person)
    for app in ("gmail", "slack"):
        await make_integration(app)


async def _task(**fields: object) -> TaskDocument:
    given = {"id": new_object_id(), "user_id": ME, "title": "Task", "assignee": "gaia"}
    return await task_repository.create(TaskDocument.model_validate({**given, **fields}))


async def _on(task: TaskDocument, **fields: object) -> str:
    """Give a task a trigger, and return its id."""
    given = {
        "id": new_object_id(),
        "user_id": task.user_id,
        "task_id": task.id,
        "set_by": "user",
    }
    return (await triggers.create(TaskTriggerDocument.model_validate({**given, **fields}))).id


async def _of(task: TaskDocument) -> dict[str, TaskTriggerDocument]:
    stored = await triggers.for_tasks(task.user_id, [task.id])
    return {trigger.id: trigger for trigger in stored.get(task.id, [])}


def _ids(found: list[Any]) -> list[str]:
    return [each.id for each in found]


async def test_a_tasks_triggers_come_oldest_first_and_only_to_their_owner() -> None:
    one, two, theirs = await _task(), await _task(), await _task(user_id=OTHER)
    late = await _on(one, created_at=NOW, **DAILY)
    early = await _on(one, created_at=NOW - DAY, **DAILY)
    of_two = await _on(two, **DAILY)
    await _on(theirs, **DAILY)
    found = await triggers.for_tasks(ME, [one.id, two.id, theirs.id])
    assert {task: _ids(each) for task, each in found.items()} == {
        one.id: [early, late],
        two.id: [of_two],
    }
    assert set(await triggers.for_tasks(ME, [one.id])) == {one.id}


async def test_only_repeats_on_the_users_own_clock_follow_them() -> None:
    task = await _task()
    due = {"next_fire_at": NOW}
    theirs = await _on(task, **DAILY, **due)
    await _on(task, **DAILY, **due, timezone="America/New_York")
    await _on(task, **DAILY)
    await _on(task, kind="at", run_at=NOW, **due)
    await _on(await _task(user_id=OTHER), **DAILY, **due)
    assert _ids(await triggers.on_the_users_clock(ME)) == [theirs]

    before = await _of(task)
    await follow_the_user(ME, "Asia/Tokyo", NOW)
    after = await _of(task)
    # 9:00 in Tokyo is midnight in UTC.
    assert after.pop(theirs).next_fire_at == datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
    assert after == {each: before[each] for each in after}


async def test_what_listens_to_an_app_is_found_by_the_app() -> None:
    task = await _task()
    mail = await _on(task, **MAIL)
    await _on(task, **{**MAIL, "trigger_name": "slack_new_message", "integration_id": "slack"})
    await _on(task, **DAILY)
    await _on(await _task(user_id=OTHER), **MAIL)
    assert _ids(await triggers.of_app(ME, "gmail")) == [mail]


async def test_stopping_a_task_takes_only_its_own_triggers_off_the_clock() -> None:
    task, other = await _task(), await _task()
    for each in (task, other):
        await _on(each, **DAILY, next_fire_at=NOW)
    await triggers.stop_clocks(OTHER, task.id)
    assert all(trigger.next_fire_at for trigger in (await _of(task)).values())
    await triggers.stop_clocks(ME, task.id)
    assert [trigger.next_fire_at for trigger in (await _of(task)).values()] == [None]
    assert [trigger.next_fire_at for trigger in (await _of(other)).values()] == [NOW]


async def test_an_event_reaches_whoever_listens_for_it_and_can_still_start() -> None:
    mine = await _on(await _task(), **MAIL, provider_trigger_ids=["p1"])
    theirs = await _on(await _task(user_id=OTHER), **MAIL, provider_trigger_ids=["p1", "p2"])
    # A task GAIA switched off, for a lapsed plan, hears still: what came is read when it is back.
    held = {"paused_at": NOW, "pause_reason": DeactivationReason.SUBSCRIPTION_LAPSED}
    waiting = await _on(await _task(**held), **MAIL)
    await _on(await _task(paused_at=NOW), **MAIL)
    await _on(await _task(completed_at=NOW), **MAIL)
    await _on(await _task(), **MAIL, status="ended")
    await _on(await _task(), **{**MAIL, "trigger_name": "gmail_email_sent"})

    async def heard(user_id: str | None, provider_id: str | None) -> set[str]:
        found = await triggers.listening(
            "gmail_new_message", user_id=user_id, provider_trigger_id=provider_id
        )
        return set(_ids(found))

    assert await heard(ME, None) == {mine, waiting}
    assert await heard(None, "p1") == {mine, theirs}
    assert await heard(ME, "p2") == {mine, waiting, theirs}
    assert await heard(None, None) == set()
    assert await triggers.count_provider_references("p1") == 2
    assert await triggers.set_provider_ids(mine, ME, ["p2"])
    assert not await triggers.set_provider_ids(theirs, ME, [])
    assert await triggers.count_provider_references("p1") == 1
    assert await triggers.count_provider_references("p2") == 2


async def test_when_one_of_gaias_own_tasks_starts() -> None:
    brief = await _task(system_key="daily_briefing")
    for at in (NOW + DAY, NOW + HOUR):
        await _on(brief, **DAILY, next_fire_at=at)
    await _on(await _task(system_key="weekly_briefing"), **DAILY, next_fire_at=NOW)
    await _on(await _task(), **DAILY, next_fire_at=NOW + 2 * HOUR)
    theirs = await _on(
        await _task(user_id=OTHER, system_key="daily_briefing"),
        **DAILY,
        next_fire_at=NOW + 2 * HOUR,
    )
    assert await triggers.system_task_due(ME, "daily_briefing") == NOW + HOUR
    assert await triggers.system_task_due(ME, "inbox_desk") is None
    between = await triggers.due_between("daily_briefing", after=NOW + HOUR, until=NOW + 2 * HOUR)
    assert _ids(between) == [theirs]
    whole = await triggers.due_between("daily_briefing", after=NOW, until=NOW + DAY)
    assert {trigger.next_fire_at for trigger in whole} == {NOW + HOUR, NOW + 2 * HOUR, NOW + DAY}
    assert len(whole) == 3


async def test_nothing_is_watched_for_someone_whose_account_is_being_deleted() -> None:
    await account_deletion_repository.open(
        AccountDeletionDocument(
            user_id=OTHER,
            requested_at=NOW,
            erase_after=NOW + DAY,
            surface=DeletionSurface.WEB,
            plan=PlanType.FREE,
            had_subscription=False,
        )
    )
    await _on(await _task(user_id=OTHER), **WATCH, next_fire_at=NOW)
    mine = await _on(await _task(), **WATCH, next_fire_at=NOW)
    assert _ids(await triggers.due_watches(NOW, limit=10)) == [mine]


async def test_watches_are_checked_longest_due_first_and_by_one_worker_each() -> None:
    task = await _task()
    second = await _on(task, **WATCH, next_fire_at=NOW)
    first = await _on(task, **WATCH, next_fire_at=NOW - HOUR)
    await _on(task, **WATCH, next_fire_at=NOW + MINUTE)
    await _on(task, **DAILY, next_fire_at=NOW)
    due = await triggers.due_watches(NOW, limit=10)
    assert _ids(due) == [first, second]
    assert _ids(await triggers.due_watches(NOW, limit=1)) == [first]
    assert await triggers.claim_check(due[0], NOW + HOUR)
    assert not await triggers.claim_check(due[0], NOW + HOUR)
    assert _ids(await triggers.due_watches(NOW, limit=10)) == [second]


def _watch() -> TaskWatch:
    return TaskWatch.model_validate(
        {
            "sentence": "tell me",
            "template": "state",
            "source": {"rung": "page", "label": "Desk", "url": "https://shop.example"},
            "condition": {"target": "Sold"},
            "every_minutes": 15,
        }
    )


async def test_a_watch_remembers_what_it_saw_and_nothing_of_another() -> None:
    task = await _task()
    one, two = await _on(task, **WATCH), await _on(task, **WATCH)
    begun = WatchMemory(pick=WatchPick(title="Desk"))
    for each in (one, two):
        await triggers.add_watch(each, _watch(), WatchNote(memory=begun, seen=b"one"))
    later = WatchMemory(pick=WatchPick(title="Oak desk"), is_true=True, puzzled_by=["x"])
    await triggers.note_check(one, WatchNote(last_checked_at=NOW, last_value="Sold"))
    await triggers.note_check(one, WatchNote(last_checked_at=NOW + HOUR, memory=later))
    await triggers.note_check(one, WatchNote(seen=b"\x00two"))
    stored = await _of(task)
    seen = _watch().model_copy(update={"last_checked_at": NOW + HOUR, "last_value": "Sold"})
    assert (stored[one].watch, stored[two].watch) == (seen, _watch())
    assert await triggers.kept_of(one) == WatchKept(memory=later, seen=b"\x00two")
    assert await triggers.kept_of(two) == WatchKept(memory=begun, seen=b"one")


async def test_only_a_live_watch_past_its_time_unproven_and_untold_is_out_of_sight() -> None:
    task, off = await _task(), await _task(paused_at=NOW)
    dark = {"blind_reason": BlindReason.BLOCKED, "blind_since": NOW - HOUR}

    async def _watching(on: TaskDocument, noted: dict[str, object], **fields: object) -> str:
        trigger = await _on(on, **WATCH, **fields)
        await triggers.add_watch(trigger, _watch(), WatchNote.model_validate(noted))
        return trigger

    late = await _watching(task, {"prove_by": NOW})
    await _watching(task, {"prove_by": NOW - DAY, **dark, "blind_told_at": NOW - MINUTE})
    await _watching(task, {"prove_by": NOW + MINUTE, **dark})
    await _watching(task, {})
    await _watching(off, {"prove_by": NOW - DAY})
    await _watching(task, {"prove_by": NOW - DAY}, status="ended")
    assert _ids(await triggers.out_of_sight(NOW, limit=10)) == [late]


async def test_a_link_says_whose_it_is_and_how_its_requests_are_checked() -> None:
    task = await _task()
    one, two = await _on(task, kind="webhook"), await _on(task, kind="webhook")
    for each, token in ((one, "a" * 24), (two, "b" * 24)):
        await triggers.add_webhook(each, path_token=token, signing=WebhookSigning.NONE, secret=None)
    await triggers.set_signing(one, signing=WebhookSigning.STRIPE, secret="sealed")
    await triggers.note_request(one, NOW)
    link = await triggers.by_link("a" * 24)
    assert link is not None
    assert link.model_dump() == {
        "trigger_id": one,
        "user_id": ME,
        "signing": WebhookSigning.STRIPE,
        "secret_encrypted": "sealed",
    }
    assert await triggers.by_link("c" * 24) is None
    stored = await _of(task)
    first, second = stored[one].webhook, stored[two].webhook
    assert first is not None and second is not None
    assert (first.signing, first.last_received_at) == (WebhookSigning.STRIPE, NOW)
    assert (second.signing, second.last_received_at) == (WebhookSigning.NONE, None)


async def test_what_is_past_its_last_day_is_ended_by_the_sweep_only_if_no_clock_does_it() -> None:
    task = await _task()
    over = {"expires_at": NOW}
    second = await _on(task, **MAIL, **over)
    first = await _on(task, **WATCH, expires_at=NOW - DAY)
    third = await _on(await _task(user_id=OTHER), kind="webhook", expires_at=NOW)
    await _on(task, **DAILY, **over)
    await _on(task, **MAIL, expires_at=NOW + MINUTE)
    await _on(task, **MAIL)
    await _on(task, **MAIL, **over, status="ended")
    assert _ids(await triggers.past_last_day(NOW, limit=10)) == [first, *sorted((second, third))]
    assert _ids(await triggers.past_last_day(NOW, limit=1)) == [first]


async def test_one_subject_starts_a_task_once_within_its_hold() -> None:
    mail, other = await _on(await _task(), **MAIL), await _on(await _task(), **MAIL)
    assert await triggers.hold_off(mail, "thread 1", NOW, HOUR)
    assert not await triggers.hold_off(mail, "thread 1", NOW + HOUR - MINUTE, HOUR)
    assert await triggers.hold_off(mail, "thread 2", NOW + MINUTE, HOUR)
    assert await triggers.hold_off(other, "thread 1", NOW + MINUTE, HOUR)
    assert await triggers.hold_off(mail, "thread 1", NOW + HOUR, HOUR)
    assert not await triggers.hold_off(mail, "thread 1", NOW + HOUR + MINUTE, HOUR)


async def test_a_finished_task_starts_those_that_follow_it() -> None:
    before = await _task()
    follows = {"kind": "task", "after_task_id": before.id}
    after = await _on(await _task(), **follows)
    # Always in one order, so two that finish at once take the same locks the same way.
    first = await _on(await _task(id="0" * 24), **follows)
    await _on(await _task(), **follows, status="ended")
    await _on(await _task(), kind="task", after_task_id=(await _task()).id)
    assert _ids(await triggers.followers(ME, before.id)) == [first, after]
    assert await triggers.followers(OTHER, before.id) == []


async def test_following_in_a_circle_is_seen_however_long_the_way_round() -> None:
    chain = [await _task() for _ in range(4)]
    for earlier, later in pairwise(chain):
        await _on(later, kind="task", after_task_id=earlier.id)
    first, *_, one_before, last = (task.id for task in chain)
    assert await triggers.leads_back(ME, first, last)
    assert not await triggers.leads_back(ME, last, first)
    assert not await triggers.leads_back(ME, first, (await _task()).id)
    assert not await triggers.leads_back(OTHER, one_before, last)


async def test_events_waiting_together_wake_a_task_once_and_are_then_settled() -> None:
    task, other = await _task(), await _task()
    mail, clock = await _on(task, **MAIL), await _on(task, **DAILY, next_fire_at=NOW)
    others = await _on(other, **MAIL)
    await triggers.wake([mail, others], NOW + MINUTE)
    assert (await _of(task))[mail].next_fire_at == NOW + MINUTE
    await triggers.settle_events(task.id)
    after = await _of(task)
    assert (after[mail].next_fire_at, after[clock].next_fire_at) == (None, NOW)
    assert (await _of(other))[others].next_fire_at == NOW + MINUTE


# ---- when it is next due ----


async def test_a_task_switched_on_again_is_due_at_its_next_time_never_at_those_it_missed() -> None:
    task = await _task()
    made = {
        "schedule": await _on(task, **DAILY),
        "its own zone": await _on(task, **DAILY, timezone="America/New_York"),
        "past": await _on(task, kind="at", run_at=NOW - DAY),
        "to come": await _on(task, kind="at", run_at=NOW + DAY),
        "watch": await _on(task, **WATCH),
        "deadline": await _on(task, **WATCH),
        "missed deadline": await _on(task, **WATCH),
        "ended": await _on(task, **DAILY, status="ended"),
        "mail": await _on(task, **MAIL),
    }
    await triggers.add_watch(made["watch"], _watch(), WatchNote())
    for name, due in (("deadline", NOW + DAY), ("missed deadline", NOW - DAY)):
        condition = _watch().condition.model_copy(update={"reply_by": due})
        due_watch = _watch().model_copy(update={"condition": condition})
        await triggers.add_watch(made[name], due_watch, WatchNote())

    await restart_clocks(list((await _of(task)).values()), KOLKATA, NOW)

    stored = await _of(task)
    assert {name: stored[each].next_fire_at for name, each in made.items()} == {
        "schedule": datetime(2027, 1, 5, 3, 30, tzinfo=UTC),
        "its own zone": datetime(2027, 1, 4, 14, 0, tzinfo=UTC),
        "past": NOW,
        "to come": NOW + DAY,
        "watch": NOW,
        "deadline": NOW + DAY,
        "missed deadline": NOW,
        "ended": None,
        "mail": None,
    }


def test_the_next_time_is_after_now_never_now_itself() -> None:
    nine = datetime(2027, 1, 5, 3, 30, tzinfo=UTC)
    assert next_time("0 9 * * *", KOLKATA, nine - MINUTE) == nine
    assert next_time("0 9 * * *", KOLKATA, nine) == nine + DAY


def test_looks_planned_together_are_spread_over_an_hour_the_same_way_each_time() -> None:
    ids = [f"task-{number}" for number in range(200)]
    offsets = [spread_offset(each) for each in ids]
    assert offsets == [spread_offset(each) for each in ids]
    assert min(offsets) >= timedelta(0)
    assert 55 * MINUTE < max(offsets) < HOUR
    assert len(set(offsets)) > 150


async def test_gaia_plans_one_look_at_a_time_beside_what_the_user_set() -> None:
    task = await _task()
    await _on(task, kind="at", run_at=NOW)
    await _on(task, **DAILY, set_by="gaia")
    assert gaias_check(list((await _of(task)).values())) is None

    await look_at(task, NOW + DAY, list((await _of(task)).values()))
    check = gaias_check(list((await _of(task)).values()))
    assert check is not None
    assert (check.set_by, check.run_at, check.next_fire_at) == (
        TriggerSetter.GAIA,
        NOW + DAY,
        NOW + DAY,
    )
    # That look has been: the next one takes its place, and is on again.
    looked = TaskTriggerUpdate(status=TriggerStatus.ENDED, next_fire_at=None)
    await triggers.update(check.id, user_id=ME, update=looked)
    await look_at(task, NOW + HOUR, list((await _of(task)).values()))
    stored = await _of(task)
    assert len(stored) == 3
    moved = stored[check.id]
    assert (moved.run_at, moved.next_fire_at, moved.status) == (
        NOW + HOUR,
        NOW + HOUR,
        TriggerStatus.ACTIVE,
    )
