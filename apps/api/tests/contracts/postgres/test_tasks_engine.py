"""The engine: what is due starts once, what fails is tried again only when safe, and nothing is lost."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import resume_paused_for

from app.api.v1.middleware.tiered_rate_limiter import CostBudgetExceededException
from app.constants.tasks import TaskNeed
from app.constants.user_activity import ActivityStatus
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.tables.tasks import TaskTriggerRow
from app.models.agent_config import AgentConfigurableView
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.scheduler_models import DeactivationReason
from app.models.task_ask_models import AskMail, AskOption, KeptAsk, OptionFact
from app.models.task_models import (
    RunResult,
    TaskAnswer,
    TaskAsk,
    TaskDocument,
    TaskEventDocument,
    TaskExtras,
    TaskRunDocument,
    TaskTriggerDocument,
)
from app.models.wait_models import WaitDocument
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest
from app.services.conversation_service import get_or_create_task_conversation
from app.services.question_service import ask_for_task, ask_question, resume_with_answer
from app.services.tasks import writing
from app.services.tasks.engine import checks, running
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.engine.finishing import begin, close_lost, finish, stay_alive
from app.services.tasks.engine.pausing import pause_for
from app.services.tasks.engine.prompt import brief_run
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import run_now, start_due
from app.services.tasks.reading import require_task
from app.services.tasks.story import pasts_of, story_of
from app.utils.errors import AppError

ME = "6812f0b3c9a14e2b7d5a9b01"
KOLKATA = "Asia/Kolkata"
NOW = datetime.now(UTC).replace(microsecond=0)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
#: Half a day from now on her clock: a test that looks an hour ahead must not find it due.
DAILY = {
    "kind": "schedule",
    "cron": f"0 {(NOW + 12 * HOUR).astimezone(ZoneInfo(KOLKATA)).hour} * * *",
}
OK = RunResult(status="success", summary="Done")
HARMLESS = RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR, changed_something=False)


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def db(pg_engine: AsyncEngine, make_user: MakeUser) -> AsyncEngine:
    await make_user(ME)
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = :zone"), {"zone": KOLKATA})
    return pg_engine


async def _make(*triggers: Mapping[str, object], **fields: object) -> str:
    request = TaskCreateRequest.model_validate(
        {"title": "Task", "assignee": "gaia", "triggers": list(triggers), **fields}
    )
    return (await writing.create_task(ME, request, KOLKATA)).id


async def _trigger(task_id: str) -> TaskTriggerDocument:
    return (await task_trigger_repository.for_tasks(ME, [task_id]))[task_id][0]


async def _mail(db: AsyncEngine, task_id: str, **columns: object) -> TaskTriggerDocument:
    """Give a task an email trigger."""
    async with db.begin() as connection:
        await connection.execute(
            insert(TaskTriggerRow).values(
                {
                    "id": f"mail-{task_id}",
                    "task_id": task_id,
                    "user_id": ME,
                    "kind": "event",
                    "set_by": "user",
                    "trigger_name": "gmail_new_message",
                    "integration_id": "gmail",
                    **columns,
                }
            )
        )
    found = await task_trigger_repository.get(f"mail-{task_id}", user_id=ME)
    assert found is not None
    return found


async def _runs(task_id: str) -> list[TaskRunDocument]:
    return await task_run_repository.page(ME, task_id, limit=50)


async def _live(task_id: str) -> TaskRunDocument:
    run = await task_run_repository.live(task_id)
    assert run is not None
    return run


async def _due_at(task_id: str) -> datetime:
    due = (await _trigger(task_id)).next_fire_at
    assert due is not None
    return due


async def _owed(db: AsyncEngine) -> list[str]:
    async with db.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload->>'run_id' FROM outbox WHERE effect = 'task_run'")
        )
        return [str(row[0]) for row in rows]


async def test_a_due_task_starts_once_however_many_schedulers_look(db: AsyncEngine) -> None:
    task = await _make(DAILY)
    due = await _due_at(task)
    assert await start_due(due - MINUTE) == 0
    started = await asyncio.gather(*(start_due(due + MINUTE) for _ in range(6)))
    assert sum(started) == 1
    (run,) = await _runs(task)
    assert (run.scheduled_for, run.cause.value) == (due, "schedule")
    assert await _owed(db) == [run.id]
    assert await _due_at(task) == due + timedelta(days=1)


async def test_only_one_worker_takes_a_run(db: AsyncEngine) -> None:
    run = await run_now(ME, await _make(), NOW)
    taken = await asyncio.gather(*(begin(run.id, NOW) for _ in range(5)))
    assert sum(each is not None for each in taken) == 1


async def test_a_one_time_start_fires_once_and_ends(db: AsyncEngine) -> None:
    at = NOW + HOUR
    task = await _make({"kind": "at", "run_at": at.isoformat()})
    assert await start_due(at) == 1
    trigger = await _trigger(task)
    assert (trigger.next_fire_at, trigger.status.value, trigger.fire_count) == (None, "ended", 1)


async def test_a_repeat_with_a_limit_stops_at_it(db: AsyncEngine) -> None:
    task = await _make({**DAILY, "max_fires": 2})
    for _ in range(2):
        due = await _due_at(task)
        await start_due(due)
        assert await finish(await _live(task), OK, due + MINUTE)
    assert (await _trigger(task)).status.value == "ended"


async def test_a_repeat_that_comes_round_mid_run_is_written_down_not_run(db: AsyncEngine) -> None:
    task = await _make(DAILY)
    due = await _due_at(task)
    await start_due(due)
    assert await start_due(due + timedelta(days=1)) == 0
    missed, live = await _runs(task)
    assert (missed.status, missed.end_reason) == ("skipped", RunEndReason.OVERLAPPED)
    assert live.status == "running"


async def test_a_harmless_failure_is_tried_after_an_hour_then_four_then_given_up(
    db: AsyncEngine,
) -> None:
    task = await _make()
    await run_now(ME, task, NOW)
    now = NOW
    for wait in (HOUR, 4 * HOUR):
        await finish(await _live(task), HARMLESS, now)
        assert await start_due(now + wait - MINUTE) == 0
        now += wait
        assert await start_due(now) == 1
    await finish(await _live(task), HARMLESS, now)
    assert await start_due(now + timedelta(days=9)) == 0
    assert [run.attempt for run in await _runs(task)] == [3, 2, 1]


async def test_a_failure_that_may_have_sent_something_is_never_tried_again(db: AsyncEngine) -> None:
    task = await _make()
    run = await run_now(ME, task, NOW)
    await finish(run, RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR), NOW)
    assert await start_due(NOW + timedelta(days=9)) == 0


async def test_no_retry_when_the_next_scheduled_run_comes_first(db: AsyncEngine) -> None:
    task = await _make({"kind": "schedule", "cron": "0 * * * *"})
    due = await _due_at(task)
    await start_due(due)
    await finish(await _live(task), HARMLESS, due)
    (run,) = await _runs(task)
    assert run.retry_at is None


async def test_running_it_yourself_replaces_the_waiting_retry(db: AsyncEngine) -> None:
    task = await _make()
    await finish(await run_now(ME, task, NOW), HARMLESS, NOW)
    await finish(await run_now(ME, task, NOW + MINUTE), OK, NOW + 2 * MINUTE)
    assert await start_due(NOW + timedelta(days=1)) == 0


async def test_switching_off_or_finishing_forgets_the_retry(db: AsyncEngine) -> None:
    for change in (TaskUpdateRequest(is_paused=True), TaskUpdateRequest(is_done=True)):
        task = await _make()
        await finish(await run_now(ME, task, NOW), HARMLESS, NOW)
        await writing.update_task(ME, task, change, KOLKATA)
        assert await start_due(NOW + timedelta(days=1)) == 0


async def test_a_run_closes_once_whoever_gets_there_first(db: AsyncEngine) -> None:
    run = await run_now(ME, await _make(), NOW)
    closed = await asyncio.gather(*(finish(run, OK, NOW) for _ in range(5)))
    assert sum(closed) == 1


async def test_a_dead_worker_is_found_and_its_run_not_repeated(db: AsyncEngine) -> None:
    task = await _make()
    run = await run_now(ME, task, NOW)
    await begin(run.id, NOW)
    assert await stay_alive(run.id, NOW + 4 * MINUTE)
    assert await close_lost(NOW + 8 * MINUTE) == 0
    assert await close_lost(NOW + 10 * MINUTE) == 1
    assert not await stay_alive(run.id, NOW + 11 * MINUTE)
    (dead,) = await _runs(task)
    assert (dead.end_reason, dead.retry_at) == (RunEndReason.INTERRUPTED, None)


async def test_a_run_no_worker_ever_took_is_tried_again(db: AsyncEngine) -> None:
    task = await _make()
    await run_now(ME, task, NOW)
    assert await close_lost(NOW + 2 * HOUR) == 1
    assert await start_due(NOW + 3 * HOUR) == 1


async def test_a_burst_of_emails_becomes_one_run_after_a_quiet_minute(db: AsyncEngine) -> None:
    task = await _make()
    mail = await _mail(db, task)
    for n in range(5):
        assert await receive(mail, f"m{n}", {"n": n}, NOW + n * timedelta(seconds=20))
    last = NOW + timedelta(seconds=80)
    assert await start_due(last + timedelta(seconds=59)) == 0
    assert await start_due(last + MINUTE) == 1
    run = await _live(task)
    events = await task_event_repository.of_run(run.id)
    assert [event.payload for event in events] == [{"n": n} for n in range(5)]


async def test_a_source_that_never_pauses_still_runs_after_fifteen_minutes(
    db: AsyncEngine,
) -> None:
    task = await _make()
    mail = await _mail(db, task)
    for n in range(40):
        await receive(mail, f"m{n}", {}, NOW + n * timedelta(seconds=30))
        if await start_due(NOW + n * timedelta(seconds=30)):
            break
    assert (await _live(task)).started_at == NOW + 15 * MINUTE


async def test_an_urgent_email_does_not_wait_and_a_later_one_does_not_delay_it(
    db: AsyncEngine,
) -> None:
    task = await _make()
    mail = await _mail(db, task)
    await receive(mail, "urgent", {}, NOW, Pace(is_urgent=True))
    await receive(mail, "normal", {}, NOW + timedelta(seconds=1))
    assert await start_due(NOW + timedelta(seconds=1)) == 1


async def test_an_email_in_quiet_hours_waits_for_them_to_end(db: AsyncEngine) -> None:
    task = await _make()
    morning = NOW + 8 * HOUR
    await receive(await _mail(db, task), "m", {}, NOW, Pace(not_before=morning))
    assert await start_due(morning - MINUTE) == 0
    assert await start_due(morning) == 1


async def test_the_same_email_delivered_twice_counts_once_even_after_its_run(
    db: AsyncEngine,
) -> None:
    task = await _make()
    mail = await _mail(db, task)
    results = await asyncio.gather(*(receive(mail, "same", {}, NOW) for _ in range(4)))
    assert sum(results) == 1
    await start_due(NOW + MINUTE)
    await finish(await _live(task), OK, NOW + 2 * MINUTE)
    assert not await receive(mail, "same", {}, NOW + HOUR)
    assert await start_due(NOW + 2 * HOUR) == 0


async def test_emails_that_land_mid_run_get_the_run_after_it(db: AsyncEngine) -> None:
    task = await _make()
    mail = await _mail(db, task)
    await receive(mail, "first", {}, NOW, Pace(is_urgent=True))
    await start_due(NOW)
    first = await _live(task)
    await receive(mail, "second", {}, NOW + MINUTE, Pace(is_urgent=True))
    assert await start_due(NOW + 2 * MINUTE) == 0
    await finish(first, OK, NOW + 3 * MINUTE)
    assert await start_due(NOW + 3 * MINUTE) == 1
    (event,) = await task_event_repository.of_run((await _live(task)).id)
    assert event.event_key == "second"


async def test_a_pile_too_big_for_one_run_spreads_over_the_next_ones(db: AsyncEngine) -> None:
    task = await _make()
    mail = await _mail(db, task)
    for n in range(60):
        await receive(mail, f"m{n}", {}, NOW, Pace(is_urgent=True))
    sizes = []
    for step in range(3):
        if not await start_due(NOW + step * MINUTE):
            break
        run = await _live(task)
        sizes.append(len(await task_event_repository.of_run(run.id)))
        await finish(run, OK, NOW + step * MINUTE)
    assert sizes == [50, 10]


async def test_a_harmless_failure_hands_its_emails_to_the_retry(db: AsyncEngine) -> None:
    task = await _make()
    await receive(await _mail(db, task), "m", {"subject": "Hi"}, NOW, Pace(is_urgent=True))
    await start_due(NOW)
    await finish(await _live(task), HARMLESS, NOW)
    assert await start_due(NOW + HOUR) == 1
    (event,) = await task_event_repository.of_run((await _live(task)).id)
    assert event.payload == {"subject": "Hi"}


async def test_a_task_you_switch_off_hears_nothing_new_but_keeps_what_was_waiting(
    db: AsyncEngine,
) -> None:
    task = await _make()
    mail = await _mail(db, task)
    assert await receive(mail, "before", {}, NOW)
    await writing.update_task(ME, task, TaskUpdateRequest(is_paused=True), KOLKATA)
    assert not await receive(mail, "while off", {}, NOW)
    assert await start_due(NOW + timedelta(days=2)) == 0
    await writing.update_task(ME, task, TaskUpdateRequest(is_paused=False), KOLKATA)
    assert await start_due(NOW + timedelta(days=2)) == 1


async def test_a_refused_run_gives_back_its_emails_and_its_only_start(db: AsyncEngine) -> None:
    refused = RunResult(
        status="skipped", end_reason=RunEndReason.COST_BUDGET, again_at=NOW + 5 * HOUR
    )
    by_mail = await _make()
    await receive(await _mail(db, by_mail, max_fires=1), "m", {}, NOW, Pace(is_urgent=True))
    by_clock = await _make({"kind": "at", "run_at": (NOW + HOUR).isoformat()})
    assert await start_due(NOW + HOUR) == 2
    for task in (by_mail, by_clock):
        await finish(await _live(task), refused, NOW + HOUR)
    assert await start_due(NOW + 5 * HOUR - MINUTE) == 0
    assert await start_due(NOW + 5 * HOUR) == 2
    assert len(await task_event_repository.of_run((await _live(by_mail)).id)) == 1


async def test_a_task_that_follows_another_starts_when_it_finishes(db: AsyncEngine) -> None:
    first = await _make(DAILY)
    then = await _make({"kind": "task", "after_task_id": first})
    for _ in range(2):
        due = await _due_at(first)
        await start_due(due)
        await finish(await _live(first), OK, due)
        assert await start_due(due) == 1
        await finish(await _live(then), OK, due)
    assert len(await _runs(then)) == 2


async def test_a_followed_task_that_failed_starts_nothing(db: AsyncEngine) -> None:
    first = await _make(DAILY)
    then = await _make({"kind": "task", "after_task_id": first})
    due = await _due_at(first)
    await start_due(due)
    await finish(
        await _live(first), RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR), due
    )
    await start_due(due)
    assert await _runs(then) == []


async def test_ticking_your_todo_starts_what_follows_it(db: AsyncEngine) -> None:
    mine = await _make(assignee="user")
    then = await _make({"kind": "task", "after_task_id": mine})
    await writing.update_task(ME, mine, TaskUpdateRequest(is_done=True), KOLKATA)
    assert await start_due(datetime.now(UTC)) == 1
    assert (await _live(then)).cause.value == "task"


async def test_a_one_off_started_early_does_not_start_again_on_its_date(db: AsyncEngine) -> None:
    task = await _make({"kind": "at", "run_at": (NOW + HOUR).isoformat()})
    await run_now(ME, task, NOW)
    await finish(await _live(task), ASKED, NOW)
    assert await start_due(NOW + HOUR) == 0
    assert [run.cause.value for run in await _runs(task)] == ["manual"]
    assert (await _trigger(task)).run_at == NOW


async def test_run_now_says_why_it_cannot(db: AsyncEngine) -> None:
    task = await _make()
    await run_now(ME, task, NOW)
    with pytest.raises(AppError, match="already running"):
        await run_now(ME, task, NOW)
    with pytest.raises(AppError, match="Only GAIA"):
        await run_now(ME, await _make(assignee="user"), NOW)


async def test_one_broken_start_does_not_hold_up_the_others(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = await _make(DAILY)
    fine = await _make(DAILY)
    create = task_run_repository.create

    async def _create(run: TaskRunDocument) -> TaskRunDocument:
        if run.task_id == broken:
            raise RuntimeError("boom")
        return await create(run)

    monkeypatch.setattr(task_run_repository, "create", _create)
    due = await _due_at(fine)
    assert await start_due(due) == 1
    assert await _due_at(broken) == due


@pytest.fixture
def allowed(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Let runs through every check about the owner; a test changes one answer to see it refuse."""
    answers: dict[str, object] = {
        "is_paid": True,
        "activity_status_of": ActivityStatus.ACTIVE,
        "_is_onboarded": True,
        "enforce_cost_budget": None,
    }

    def _answer(name: str) -> object:
        async def _said(*_: object, **__: object) -> object:
            said = answers[name]
            if isinstance(said, Exception):
                raise said
            return said

        return _said

    for name in answers:
        monkeypatch.setattr(checks, name, _answer(name))
    return answers


async def _worked(*_: object) -> RunResult:
    return OK


async def test_a_run_reads_its_emails_and_closes_with_its_result(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    task = await _make()
    await receive(await _mail(db, task), "m", {"subject": "Hi"}, NOW, Pace(is_urgent=True))
    await start_due(NOW)
    read: list[object] = []

    async def _work(_task: object, _run: object, events: list[TaskEventDocument]) -> RunResult:
        read.extend(event.payload for event in events)
        return OK

    run = await _live(task)
    ended = await asyncio.gather(carry_out(run.id, _work), carry_out(run.id, _work))
    assert sorted(ended) == ["already taken", "success"]
    assert read == [{"subject": "Hi"}]
    assert (await _runs(task))[0].summary == "Done"


@pytest.mark.parametrize(
    ("answer", "said", "end_reason", "pause_reason"),
    [
        ("is_paid", False, "unpaid", "subscription_lapsed"),
        ("activity_status_of", ActivityStatus.DORMANT, "owner_dormant", "user_dormant"),
    ],
)
async def test_a_task_switched_off_by_gaia_comes_back_with_the_emails_it_kept(
    db: AsyncEngine,
    allowed: dict[str, object],
    answer: str,
    said: object,
    end_reason: str,
    pause_reason: str,
) -> None:
    task = await _make(DAILY)
    await receive(await _mail(db, task), "m", {}, NOW, Pace(is_urgent=True))
    await start_due(NOW)
    allowed[answer] = said
    assert await carry_out((await _live(task)).id, _worked) == "skipped"
    (run,) = await _runs(task)
    assert run.end_reason is not None
    assert run.end_reason.value == end_reason
    assert await start_due(NOW + timedelta(days=3)) == 0

    now = datetime.now(UTC)
    assert await resume_paused_for(ME, DeactivationReason(pause_reason), KOLKATA, now) == 1
    assert await start_due(now) == 1
    assert len(await task_event_repository.of_run((await _live(task)).id)) == 1


async def test_a_task_you_switched_off_is_never_switched_on_for_you(db: AsyncEngine) -> None:
    task = await _make(DAILY)
    await writing.update_task(ME, task, TaskUpdateRequest(is_paused=True), KOLKATA)
    for reason in DeactivationReason:
        assert await resume_paused_for(ME, reason, KOLKATA, NOW) == 0


async def test_a_missing_app_switches_the_task_off_and_names_it(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    task = await _make(DAILY, app_ids=["gmail"])
    due = await _due_at(task)
    await start_due(due)
    assert await carry_out((await _live(task)).id, _worked) == "skipped"
    (run,) = await _runs(task)
    assert run.summary == "Skipped: Gmail is not connected"
    assert (await _trigger(task)).next_fire_at is None


async def test_out_of_usage_waits_for_it_to_come_back(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    back = NOW + 6 * HOUR
    allowed["enforce_cost_budget"] = CostBudgetExceededException("chat", reset_time=back)
    task = await _make({"kind": "at", "run_at": (NOW + HOUR).isoformat()})
    await start_due(NOW + HOUR)
    assert await carry_out((await _live(task)).id, _worked) == "skipped"
    assert await start_due(back - MINUTE) == 0
    assert await start_due(back + 2 * HOUR) == 1


async def test_work_that_breaks_closes_its_run_and_is_not_repeated(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    async def _breaks(*_: object) -> RunResult:
        raise RuntimeError("boom")

    task = await _make()
    run = await run_now(ME, task, NOW)
    with pytest.raises(RuntimeError, match="boom"):
        await carry_out(run.id, _breaks)
    (closed,) = await _runs(task)
    assert (closed.status, closed.retry_at) == ("failed", None)


async def test_a_worker_shut_down_mid_run_closes_it(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    started = asyncio.Event()

    async def _forever(*_: object) -> RunResult:
        started.set()
        await asyncio.Event().wait()
        return OK

    task = await _make()
    job = asyncio.create_task(carry_out((await run_now(ME, task, NOW)).id, _forever))
    await started.wait()
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert (await _runs(task))[0].end_reason is RunEndReason.TIMED_OUT


async def test_a_long_run_shows_life_and_stops_once_it_was_closed_without_it(
    db: AsyncEngine, allowed: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(running, "TASK_RUN_HEARTBEAT", timedelta(milliseconds=20))
    was_stopped, showed_life = asyncio.Event(), asyncio.Event()
    stay_alive = running.stay_alive

    async def _seen(run_id: str, now: datetime) -> bool:
        is_alive = await stay_alive(run_id, now)
        showed_life.set()
        return is_alive

    monkeypatch.setattr(running, "stay_alive", _seen)

    async def _slow(task: TaskDocument, run: TaskRunDocument, _events: object) -> RunResult:
        first = (await _live(task.id)).lease_expires_at
        showed_life.clear()
        await showed_life.wait()
        assert (await _live(task.id)).lease_expires_at != first
        try:
            # The next sign of life may already find it closed while this still returns.
            await finish(run, HARMLESS, NOW)
            await asyncio.Event().wait()
        finally:
            was_stopped.set()
        return OK

    task = await _make()
    await asyncio.wait_for(carry_out((await run_now(ME, task, NOW)).id, _slow), 10)
    assert was_stopped.is_set()
    assert (await _runs(task))[0].end_reason is RunEndReason.AGENT_ERROR


async def test_a_run_that_breaks_says_it_stopped_before_it_finished(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    task = await _make()
    with pytest.raises(RuntimeError, match="the worker broke"):
        await carry_out(
            (await run_now(ME, task, NOW)).id,
            AsyncMock(side_effect=RuntimeError("the worker broke")),
        )
    (run,) = await _runs(task)
    assert (run.status, run.error_message) == ("failed", "It stopped before it finished")


# ---- waiting for the user ----


async def _ask(task_id: str, question: str = "Which account?") -> WaitDocument:
    """Have the task's run ask the user something, as ask_user does."""
    chat = await get_or_create_task_conversation(ME, task_id, "Task")
    asked = await ask_question(
        AgentConfigurableView(
            execution_mode="background",
            task_run_id="run",
            active_task_id=task_id,
            conversation_id=chat,
            user_id=ME,
        ),
        ME,
        question,
        about="the account",
    )
    assert asked is not None
    return asked


ASKED = RunResult(status="success", is_waiting=True)


async def _told(task_id: str) -> list[str]:
    """Return what the task's live run was given to read."""
    events = await task_event_repository.of_run((await _live(task_id)).id)
    return [str((event.payload or {}).get("note", event.event_key)) for event in events]


async def test_a_question_holds_the_schedule_and_the_emails_until_it_is_answered(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    task = await _make(DAILY)
    mail = await _mail(db, task)
    question = await _ask(task)
    await receive(mail, "while waiting", {}, NOW, Pace(is_urgent=True))
    assert await start_due(NOW) == 1
    assert await carry_out((await _live(task)).id, _worked) == "skipped"
    (held,) = await _runs(task)
    assert held.end_reason is RunEndReason.AWAITING_ANSWER
    assert await start_due(NOW + HOUR) == 0

    assert await resume_with_answer(question, "The work one", "reply")
    now = datetime.now(UTC)
    assert await start_due(now) == 1
    assert (await _live(task)).cause.value == "resume"
    (told,) = await _told(task)
    assert "Which account?" in told
    assert "The work one" in told
    await finish(await _live(task), OK, now)
    assert await start_due(now) == 1
    assert await _told(task) == ["while waiting"]


async def test_new_mail_on_a_followed_thread_is_read_while_a_question_is_open(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    """In prod half the mail that woke a thread's task was put off for days behind its own question."""
    request = TaskCreateRequest.model_validate({"title": "Priya", "assignee": "gaia"})
    thread = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t1")
    task = (
        await writing.create_task(ME, request, KOLKATA, extras=TaskExtras(external_ref=thread))
    ).id
    question = await _ask(task)
    await receive(await _mail(db, task), "her reply", {}, NOW, Pace(is_urgent=True))
    assert await start_due(NOW) == 1
    assert await _told(task) == ["her reply"]
    assert await carry_out((await _live(task)).id, _worked) == "success"
    # The question is still there to answer.
    assert await resume_with_answer(question, "The work one", "reply")


async def test_a_run_that_never_asked_is_told_what_stood_beside_the_question(
    db: AsyncEngine,
) -> None:
    """Regression: after a plain yes to a question code had asked, GAIA asked what the yes was about."""
    task = await _make()
    found = await task_repository.get(task, user_id=ME)
    assert found is not None
    chat = await get_or_create_task_conversation(ME, task, found.title)
    question = await ask_for_task(found, chat, "Say yes?", about="Jo")
    message = AskMail(
        app="slack", from_name="Jo", said="Friday off?", body="Can I take Friday off?"
    )
    fact = OptionFact(label="Price", value="$2,100")
    await task_ask_repository.keep(
        KeptAsk(
            user_id=ME,
            task_id=task,
            happened="Jo wants Friday off",
            question="Say yes?",
            because="Nobody else is away",
            mail=message,
            options=[AskOption(name="Riverside", facts=[fact])],
        )
    )

    assert await resume_with_answer(question, "Yes", "reply", typed="Yes")
    assert await start_due(datetime.now(UTC)) == 1
    (event,) = await task_event_repository.of_run((await _live(task)).id)
    answer = TaskAnswer.model_validate(event.payload)
    assert answer.conversation_id is None
    assert answer.shown is not None
    for seen in (
        "Jo wants Friday off",
        "Nobody else is away",
        message.body,
        "Riverside: Price $2,100",
    ):
        assert seen in answer.shown
    prompt = await brief_run(found, await _live(task), [], opens_with=answer)
    assert prompt.startswith(f"{answer.note}\n\n{answer.shown}")


async def test_the_next_question_still_shows_the_message_and_what_was_answered(
    db: AsyncEngine,
) -> None:
    task = await _make()
    found = await require_task(ME, task)
    chat = await get_or_create_task_conversation(ME, task, found.title)
    message = AskMail(
        app="slack", from_name="Jo", said="Friday off?", body="Can I take Friday off?"
    )
    first = KeptAsk(user_id=ME, task_id=task, happened="Jo asks", question="Say yes?", mail=message)
    await task_ask_repository.keep(first)
    for n in range(8):
        question = await ask_for_task(found, chat, "Say yes?", about="Jo")
        assert await resume_with_answer(question, f"Yes {n}", "reply")
    await task_ask_repository.keep(
        first.model_copy(update={"mail": None, "question": "Send this?"})
    )

    past = (await pasts_of(ME, [task]))[task]
    assert past.mail == message
    assert [step.did for step in past.answered] == [f"answered “Yes {n}”" for n in range(2, 8)]
    ask = TaskAsk(
        task_id=task,
        kind=TaskNeed.APPROVAL,
        id="a",
        prompt="Send this?",
        asked_at=datetime.now(UTC),
    )
    began, *since = story_of(found, ask, past)
    assert (began.name, began.did) == ("Jo", "messaged you on Slack")
    assert since == past.answered[-3:]


async def test_answering_on_two_devices_goes_on_once(db: AsyncEngine) -> None:
    task = await _make()
    question = await _ask(task)
    answers = await asyncio.gather(
        *(resume_with_answer(question, f"answer {n}", "reply") for n in range(5))
    )
    assert sum(answers) == 1
    now = datetime.now(UTC)
    assert await start_due(now) == 1
    await finish(await _live(task), OK, now)
    assert await start_due(now + HOUR) == 0


async def test_an_answer_that_lands_mid_run_waits_its_turn(db: AsyncEngine) -> None:
    task = await _make()
    question = await _ask(task)
    now = datetime.now(UTC)
    running = await run_now(ME, task, now)
    await resume_with_answer(question, "Yes", "reply")
    assert await start_due(datetime.now(UTC)) == 0
    assert await task_event_repository.of_run(running.id) == []
    await finish(running, OK, now)
    assert await start_due(datetime.now(UTC)) == 1


async def test_two_approvals_given_together_each_get_a_run_in_turn(db: AsyncEngine) -> None:
    task = await _make()
    for n in (1, 2, 2):
        await task_event_repository.answer(
            ME,
            task,
            f"approval:{n}",
            TaskAnswer(note=f"approved {n}"),
            NOW - timedelta(seconds=3 - n),
        )
    seen = []
    for step in range(3):
        if not await start_due(NOW + step * MINUTE):
            break
        seen += await _told(task)
        await finish(await _live(task), OK, NOW + step * MINUTE)
    assert seen == ["approved 1", "approved 2"]


async def test_you_can_still_approve_on_a_task_you_switched_off(db: AsyncEngine) -> None:
    task = await _make(DAILY)
    await writing.update_task(ME, task, TaskUpdateRequest(is_paused=True), KOLKATA)
    await task_event_repository.answer(ME, task, "approval:1", TaskAnswer(note="yes"), NOW)
    assert await start_due(NOW) == 1
    await finish(await _live(task), OK, NOW)
    assert await start_due(NOW + timedelta(days=3)) == 0


async def test_an_answer_given_while_the_plan_is_lapsed_is_kept_for_later(db: AsyncEngine) -> None:
    task = await _make(DAILY)
    lapsed = DeactivationReason.SUBSCRIPTION_LAPSED
    await pause_for(await require_task(ME, task), lapsed, NOW)
    await task_event_repository.answer(ME, task, "approval:1", TaskAnswer(note="yes"), NOW)
    assert await start_due(NOW + HOUR) == 0
    await resume_paused_for(ME, lapsed, KOLKATA, NOW + 2 * HOUR)
    assert await start_due(NOW + 2 * HOUR) == 1
    assert await _told(task) == ["yes"]


async def test_an_answer_whose_run_fails_harmlessly_is_tried_three_times_not_forever(
    db: AsyncEngine,
) -> None:
    task = await _make()
    await task_event_repository.answer(ME, task, "approval:1", TaskAnswer(note="yes"), NOW)
    tries = 0
    for step in range(12):
        at = NOW + step * HOUR
        if await start_due(at):
            tries += 1
            assert await _told(task) == ["yes"]
            await finish(await _live(task), HARMLESS, at)
            assert await start_due(at + MINUTE) == 0
    assert tries == 3


async def test_an_approved_payment_that_may_have_gone_through_is_not_made_again(
    db: AsyncEngine,
) -> None:
    task = await _make()
    await task_event_repository.answer(ME, task, "approval:1", TaskAnswer(note="pay"), NOW)
    await start_due(NOW)
    await finish(
        await _live(task), RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR), NOW
    )
    assert await start_due(NOW + timedelta(days=2)) == 0


async def test_an_answer_to_a_finished_or_deleted_task_starts_nothing(db: AsyncEngine) -> None:
    task = await _make()
    question = await _ask(task)
    await writing.update_task(ME, task, TaskUpdateRequest(is_done=True), KOLKATA)
    await resume_with_answer(question, "Yes", "reply")
    assert await start_due(datetime.now(UTC)) == 0
    gone = await _make()
    question = await _ask(gone)
    await writing.delete_task(ME, gone)
    assert not await resume_with_answer(question, "Yes", "reply")


async def test_running_it_yourself_moves_past_the_question(
    db: AsyncEngine, allowed: dict[str, object]
) -> None:
    task = await _make()
    question = await _ask(task)
    assert await carry_out((await run_now(ME, task, NOW)).id, _worked) == "success"
    assert not await resume_with_answer(question, "too late", "reply")


async def test_a_task_left_with_no_next_step_is_looked_at_again_tomorrow(db: AsyncEngine) -> None:
    once = await _make({"kind": "at", "run_at": (NOW + HOUR).isoformat()})
    asks = await _make({"kind": "at", "run_at": (NOW + HOUR).isoformat()})
    repeats = await _make(DAILY)
    by_hand = await _make()
    await start_due(NOW + HOUR)
    await finish(await _live(once), OK, NOW + HOUR)
    await finish(await _live(asks), ASKED, NOW + HOUR)
    for task in (repeats, by_hand):
        await finish(await run_now(ME, task, NOW + HOUR), OK, NOW + HOUR)
    checks_of = await task_trigger_repository.for_tasks(ME, [once, asks, repeats, by_hand])
    planned = {
        task: [t.next_fire_at for t in found if t.set_by.value == "gaia"]
        for task, found in checks_of.items()
    }
    assert [len(planned.get(task, [])) for task in (once, asks, repeats, by_hand)] == [1, 0, 0, 0]
    (at,) = planned[once]
    assert at is not None
    assert at - NOW > timedelta(hours=20)


async def test_a_question_nobody_answers_keeps_a_one_time_task_on_the_list(
    db: AsyncEngine,
) -> None:
    """It neither runs again on its own nor loses its question, which an answer weeks later still goes on from."""
    task = await _make({"kind": "at", "run_at": (NOW + HOUR).isoformat()})
    await start_due(NOW + HOUR)
    question = await _ask(task)
    await finish(await _live(task), ASKED, NOW + HOUR)
    assert await start_due(NOW + timedelta(days=60)) == 0
    assert await resume_with_answer(question, "The work one", "reply")
    assert await start_due(datetime.now(UTC)) == 1


async def test_a_one_time_task_that_broke_off_waits_for_you_instead_of_doing_it_over(
    db: AsyncEngine,
) -> None:
    task = await _make({"kind": "at", "run_at": (NOW + HOUR).isoformat()})
    await start_due(NOW + HOUR)
    broke = RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR)
    await finish(await _live(task), broke, NOW + HOUR)
    assert await start_due(NOW + timedelta(days=60)) == 0


async def test_a_repeat_that_has_run_its_course_is_done(db: AsyncEngine) -> None:
    task = await _make({**DAILY, "max_fires": 1})
    due = await _due_at(task)
    await start_due(due)
    await finish(await _live(task), OK, due)
    done = await require_task(ME, task)
    assert done.completed_at is not None
    assert done.completed_by is not None
    assert done.completed_by.value == "gaia"


async def test_every_other_week_starts_in_the_weeks_that_count_and_keeps_to_them(
    db: AsyncEngine,
) -> None:
    monday = (NOW + timedelta(days=14 - NOW.weekday())).date()
    task = await _make(
        {
            "kind": "schedule",
            "cron": "0 9 * * 1",
            "timezone": "UTC",
            "every_weeks": 2,
            "weeks_from": (monday + timedelta(days=2)).isoformat(),
        }
    )
    trigger = await _trigger(task)
    # The Wednesday they named is past that week's Monday, so its first time is two weeks on.
    first = datetime.combine(monday + timedelta(weeks=2), time(9), tzinfo=UTC)
    assert (trigger.every_weeks, trigger.weeks_from, trigger.next_fire_at) == (2, monday, first)

    assert await start_due(first) == 1
    assert (await _trigger(task)).next_fire_at == first + timedelta(weeks=2)
