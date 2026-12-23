"""Followed mail threads: every message is read once, the user's own words are never touched, nothing is asked or told twice."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.mail_world import (
    CREATE,
    DELETE,
    PRIYA,
    UPDATE,
    Mailbox,
    decision,
)
from tests.contracts.postgres.task_world import ME
from tests.integration_account_factories import make_integration_account, make_integration_record

from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.mail_threads import THREAD_QUIET
from app.constants.task_work import WaitingOn
from app.constants.tasks import TaskDocumentKind, TaskFlag
from app.constants.user_activity import ActivityStatus
from app.constants.waits import AskAnnouncement, WaiterKind
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.waits import wait_repository
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.mail_thread_models import MailThread
from app.models.task_models import (
    NextStep,
    TaskAnswer,
    TaskDocument,
    TaskEventDocument,
    TaskExtras,
    TaskRunDocument,
    TaskTriggerDocument,
    TaskUpdate,
)
from app.models.wait_models import WaitDocument
from app.schemas.tasks import DueInput, TaskCreateRequest
from app.services.canvas_markdown import section_body
from app.services.question_service import open_question_of, resume_with_answer
from app.services.tasks import threads, writing
from app.services.tasks.engine import checks, pipelines, prompt
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.engine.circumstances import account_removed
from app.services.tasks.engine.expiring import end_expired
from app.services.tasks.engine.finishing import begin, close_lost
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import run_now, start_due
from app.services.tasks.jobs.mail_thread import asking, sweep
from app.services.tasks.jobs.mail_thread.timing import nudge_at
from app.services.tasks.reading import require_task
from app.services.tasks.threads import Opening
from app.utils.errors import AppError
from app.utils.timezone import Timezone

KOLKATA = "Asia/Kolkata"
ZONE = Timezone.parse_strict(KOLKATA).tzinfo
NOW = datetime.now(UTC).replace(microsecond=0)
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
THREAD = "18c2f0a9b7d4e611"


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def db(pg_engine: AsyncEngine, make_user: MakeUser) -> AsyncEngine:
    await make_user(ME)
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = :zone"), {"zone": KOLKATA})
    return pg_engine


@pytest.fixture(autouse=True)
def _allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let runs through the checks about their owner, which have tests of their own."""
    for name, said in {
        "is_paid": True,
        "activity_status_of": ActivityStatus.ACTIVE,
        "_is_onboarded": True,
        "enforce_cost_budget": None,
    }.items():

        async def _answer(*_: object, _said: object = said, **__: object) -> object:
            return _said

        monkeypatch.setattr(checks, name, _answer)


@pytest.fixture
async def gmail(db: AsyncEngine) -> AsyncIterator[Mailbox]:
    box = Mailbox()
    with box.open():
        yield box


async def _follow(
    *flags: TaskFlag, read_up_to: str | None = None, thread: str = THREAD, **fields: object
) -> str:
    """Follow a thread from here on; read_up_to is the last message an earlier look dealt with."""
    request = TaskCreateRequest.model_validate(
        {"title": "Priya · floor plan", "assignee": "gaia", "delivery": "brief", **fields}
    )
    extras = TaskExtras(
        external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=thread),
        flags=list(flags),
        expires_at=NOW + THREAD_QUIET,
    )
    task = await writing.create_task(ME, request, KOLKATA, extras=extras)
    if read_up_to is not None:
        await task_repository.keep_mail_thread(task.id, MailThread(last_message_id=read_up_to))
    return task.id


async def _listen(db: AsyncEngine, task_id: str) -> TaskTriggerDocument:
    """Give a thread's task its listener, as following the thread does."""
    async with db.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, trigger_name,"
                " integration_id) VALUES (:id, :task, :me, 'event', 'gaia', 'gmail_new_message',"
                " 'gmail') ON CONFLICT DO NOTHING"
            ),
            {"id": f"mail-{task_id}", "task": task_id, "me": ME},
        )
    trigger = await task_trigger_repository.get(f"mail-{task_id}", user_id=ME)
    assert trigger is not None
    return trigger


async def _hear(db: AsyncEngine, task_id: str, message: str) -> None:
    """Tell the task of a message, as Gmail's event does."""
    trigger = await _listen(db, task_id)
    await receive(trigger, message, {"thread_id": THREAD}, datetime.now(UTC), Pace(is_urgent=True))


async def _run(task_id: str, at: datetime | None = None) -> TaskRunDocument:
    """Start what is due for the task, do it, and return how it went."""
    assert await start_due(at or datetime.now(UTC)) == 1
    live = await task_run_repository.live(task_id)
    assert live is not None
    await carry_out(live.id, do_the_work)
    run = await task_run_repository.get(live.id, user_id=ME)
    assert run is not None
    return run


async def _task(task_id: str) -> TaskDocument:
    return await require_task(ME, task_id)


async def _kept(task_id: str) -> MailThread:
    kept = await task_repository.mail_thread(task_id)
    assert kept is not None
    return kept


async def _planned(task_id: str) -> datetime | None:
    """Return when GAIA looks at the task again."""
    triggers = (await task_trigger_repository.for_tasks(ME, [task_id])).get(task_id, [])
    return next((t.next_fire_at for t in triggers if t.kind.value == "at"), None)


async def _question(task_id: str) -> str | None:
    asked = await open_question_of(ME, WaiterKind.TASK, task_id)
    return asked.subject_name if asked is not None else None


async def _owed(db: AsyncEngine, effect: str = "task_message") -> list[dict[str, object]]:
    async with db.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload FROM outbox WHERE effect = :effect ORDER BY created_at, id"),
            {"effect": effect},
        )
        return [dict(row[0]) for row in rows]


async def test_new_mail_is_answered_in_a_draft_and_the_thread_waits_for_the_user(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    message = gmail.receive(THREAD, NOW)
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="Hi Priya, attached. Me")]
    await _hear(db, task, message)

    run = await _run(task)

    assert (run.status, run.run_mode, run.summary) == (
        "success",
        "job",
        "Priya asked for the floor plan; you owe her an answer.",
    )
    ((tool, sent),) = gmail.writes
    assert tool == CREATE
    assert (sent["recipient_email"], sent["subject"], sent["thread_id"], sent["body"]) == (
        "priya@lakeside.in",
        "Re: Floor plan",
        THREAD,
        "Hi Priya, attached. Me",
    )
    kept = await _kept(task)
    assert kept.last_message_id == message
    assert kept.draft is not None
    assert (kept.draft.draft_for, kept.draft.draft_message_id) == (
        message,
        gmail.drafts(THREAD)[0]["id"],
    )
    stored = await _task(task)
    assert (stored.flags, stored.waiting_on, stored.waiting_for) == (
        [TaskFlag.NEEDS_REPLY],
        WaitingOn.EVENT,
        "your answer to Priya",
    )
    assert await _planned(task) is None
    notes = {note.kind: note.body for note in await task_repository.notes(task)}
    canvas = notes[TaskDocumentKind.CANVAS]
    assert section_body(canvas, "Current State") == run.summary
    assert "Read Priya's mail" in notes[TaskDocumentKind.ACTIVITY]
    # Nothing urgent: the brief lists the thread, and no message goes out.
    assert await _owed(db) == []


async def test_a_look_with_nothing_new_asks_no_model(db: AsyncEngine, gmail: Mailbox) -> None:
    message = gmail.receive(THREAD, NOW)
    task = await _follow(TaskFlag.NEEDS_REPLY, read_up_to=message)
    await _hear(db, task, message)

    run = await _run(task)

    assert (run.status, run.summary) == ("success", "Nothing new on the thread")
    assert gmail.prompts == []
    assert gmail.writes == []


async def test_mail_that_comes_while_a_question_is_open_is_read_with_it(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    first = gmail.receive(THREAD, NOW - HOUR)
    task = await _follow()
    gmail.says = [decision(question="Which floor plan does Priya mean?")]
    await _hear(db, task, first)
    await _run(task)
    assert await _question(task) == "Which floor plan does Priya mean?"

    gmail.says = [decision(log="She wrote again")]
    await _hear(db, task, gmail.receive(THREAD, NOW, body="Any update?"))
    await _run(task)

    assert "Which floor plan does Priya mean?" in gmail.prompts[-1]
    # It still holds, so it is still there to answer and was not asked again.
    assert await _question(task) == "Which floor plan does Priya mean?"
    assert (await _kept(task)).asked_for == first


async def test_a_question_the_user_no_longer_owes_an_answer_to_is_dropped(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(question="Which floor plan does Priya mean?")]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR))
    await _run(task)

    gmail.says = [decision(state="waiting_for_reply", waiting_for="Priya to confirm")]
    await _hear(db, task, gmail.send(THREAD, NOW))
    await _run(task)

    assert await _question(task) is None


async def test_an_answer_goes_to_the_mail_code_and_is_told_what_came_of_it(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    message = gmail.receive(THREAD, NOW)
    task = await _follow()
    gmail.says = [decision(question="Which floor plan does Priya mean?")]
    await _hear(db, task, message)
    await _run(task)
    question = await open_question_of(ME, WaiterKind.TASK, task)
    assert question is not None

    assert await resume_with_answer(question, "The second floor", "reply")
    gmail.says = [
        decision(draft="write", draft_text="Second floor.", tell_now=True, message="Draft saved.")
    ]
    run = await _run(task)

    assert run.run_mode == "job"
    assert "The second floor" in gmail.prompts[-1]
    assert gmail.tools_used == [CREATE]
    assert [owed["message"] for owed in await _owed(db)] == ["Draft saved."]


async def test_what_cannot_wait_is_told_once_however_often_the_message_is_heard(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    message = gmail.receive(THREAD, NOW)
    task = await _follow()
    gmail.says = [decision(tell_now=True, message="Priya · floor plan\nShe needs it by 5 today.")]
    await _hear(db, task, message)
    await _run(task)
    await _hear(db, task, f"sweep of {message}")
    await _run(task)

    (owed,) = await _owed(db)
    assert (owed["about"], owed["message"], owed["message_class"]) == (
        message,
        "Priya · floor plan\nShe needs it by 5 today.",
        "routine",
    )


async def test_a_silent_thread_tells_nobody(db: AsyncEngine, gmail: Mailbox) -> None:
    task = await _follow(delivery="silent")
    gmail.says = [decision(tell_now=True, message="Priya needs it today.")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    assert await _owed(db) == []


async def test_an_urgent_question_goes_out_as_one_message_with_its_news(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [
        decision(tell_now=True, message="Priya needs it by 5.", question="Which floor plan?")
    ]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)

    (owed,) = await _owed(db)
    assert owed["message"] == "Priya needs it by 5.\n\nWhich floor plan?"
    asked = await open_question_of(ME, WaiterKind.TASK, task)
    assert asked is not None
    assert (asked.subject_name, asked.announcement) == ("Which floor plan?", AskAnnouncement.SENT)


async def test_a_draft_the_user_edited_is_never_touched_again(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="First try.")]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR))
    await _run(task)
    gmail.edit_draft(THREAD)

    for word in ("write", "remove"):
        gmail.says = [decision(draft=word, draft_text="Second try.")]
        await _hear(db, task, gmail.receive(THREAD, NOW, body=word))
        await _run(task)

    assert gmail.tools_used == [CREATE]
    assert (await _kept(task)).draft is None


async def test_a_draft_the_user_edits_while_the_model_thinks_stays_theirs(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="First.")]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR))
    await _run(task)

    async def _edit() -> None:
        gmail.edit_draft(THREAD)

    gmail.while_it_thinks = _edit
    gmail.says = [decision(draft="write", draft_text="Second.")]
    await _hear(db, task, gmail.receive(THREAD, NOW, body="And the price?"))
    assert (await _run(task)).status == "success"
    assert gmail.tools_used == [CREATE]


async def test_mail_found_at_dawn_while_a_look_goes_on_is_looked_at_next(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    late: list[str] = []

    async def _sweep() -> None:
        gmail.while_it_thinks = None
        late.append(gmail.receive(THREAD, NOW, body="One more thing"))
        assert await sweep.read_missed_mail(_dawn()) == 1

    gmail.while_it_thinks = _sweep
    gmail.says = [decision()]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR))
    await _run(task)
    await _run(task)
    assert (await _kept(task)).last_message_id == late[0]


async def test_a_new_ask_changes_the_draft_in_place(db: AsyncEngine, gmail: Mailbox) -> None:
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="First.")]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR))
    await _run(task)
    first = (await _kept(task)).draft
    assert first is not None

    second = gmail.receive(THREAD, NOW, body="And the price?")
    gmail.says = [decision(draft="write", draft_text="Second.")]
    await _hear(db, task, second)
    await _run(task)

    assert gmail.tools_used == [CREATE, UPDATE]
    assert gmail.writes[-1][1]["draft_id"] == first.draft_id
    assert len(gmail.drafts(THREAD)) == 1
    now_kept = (await _kept(task)).draft
    assert now_kept is not None
    assert (now_kept.draft_id, now_kept.draft_for) == (first.draft_id, second)


async def test_a_draft_the_user_answered_around_is_removed_whatever_the_model_forgets(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="First.")]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR))
    await _run(task)

    sent = gmail.send(THREAD, NOW)
    gmail.says = [decision(state="waiting_for_reply", waiting_for="Priya to confirm")]
    await _hear(db, task, sent)
    await _run(task)

    assert gmail.tools_used == [CREATE, DELETE]
    assert (await _kept(task)).draft is None


async def test_a_draft_the_user_threw_away_is_not_written_again_for_the_same_message(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="First.")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    gmail.discard_draft(THREAD)

    await run_now(ME, task, datetime.now(UTC))
    live = await task_run_repository.live(task)
    assert live is not None
    await carry_out(live.id, do_the_work)

    assert gmail.tools_used == [CREATE]


async def test_a_crash_after_the_draft_leaves_one_draft_and_reads_the_message_again(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    message = gmail.receive(THREAD, NOW)
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="First.")]
    await _hear(db, task, message)

    def _die() -> None:
        raise RuntimeError("the worker died")

    gmail.after_write = _die
    assert await start_due(datetime.now(UTC)) == 1
    live = await task_run_repository.live(task)
    assert live is not None
    with pytest.raises(RuntimeError, match="the worker died"):
        await carry_out(live.id, do_the_work)
    broken = await task_run_repository.get(live.id, user_id=ME)
    assert broken is not None
    assert (broken.status, broken.changed_something) == ("failed", False)
    assert await task_repository.mail_thread(task) is None

    gmail.after_write = None
    run = await _run(task, NOW + 2 * HOUR)

    assert run.status == "success"
    # The one it had saved now reads as the user's: it stays, and no second one is written.
    assert gmail.tools_used == [CREATE]
    assert (await _kept(task)).last_message_id == message


async def test_a_job_whose_worker_died_is_done_again(db: AsyncEngine, gmail: Mailbox) -> None:
    message = gmail.receive(THREAD, NOW)
    task = await _follow()
    await _hear(db, task, message)
    assert await start_due(datetime.now(UTC)) == 1
    live = await task_run_repository.live(task)
    assert live is not None
    await begin(live.id, datetime.now(UTC))
    async with db.begin() as connection:
        await connection.execute(text("UPDATE task_runs SET run_mode = 'job'"))
    later = datetime.now(UTC) + 2 * HOUR
    assert await close_lost(later) == 1
    gmail.says = [decision()]
    assert (await _run(task, later + 2 * HOUR)).status == "success"
    assert (await _kept(task)).last_message_id == message


async def test_work_beyond_the_mail_goes_to_the_agent_once_a_message(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    briefs: list[TaskAnswer] = []

    async def _agent(_task: object, _run: object, events: list[TaskEventDocument]) -> object:
        briefs.extend(TaskAnswer.model_validate(event.payload) for event in events)
        raise RuntimeError("no agent here")

    monkeypatch.setattr(pipelines, "do_with_agent", _agent)
    message = gmail.receive(THREAD, NOW)
    task = await _follow()
    gmail.says = [decision(work="Make a payment link for 4,000 rupees")]
    await _hear(db, task, message)
    assert (await _run(task)).status == "success"
    assert await start_due(datetime.now(UTC)) == 1
    live = await task_run_repository.live(task)
    assert live is not None
    with pytest.raises(RuntimeError, match="no agent here"):
        await carry_out(live.id, do_the_work)
    (brief,) = briefs
    assert "Make a payment link for 4,000 rupees" in brief.note
    assert "Can you send the floor plan?" in brief.note

    # Asked to look again, it finds the same work; the agent has it already.
    await _run_by_hand(task)
    waiting = await task_event_repository.due_answers(datetime.now(UTC), limit=5)
    assert waiting == []


async def test_a_draft_tool_the_user_wants_asked_about_is_left_to_the_agents_gate(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    gmail.asks_before = {CREATE}
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="Thursday works.")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    assert (await _run(task)).status == "success"
    (left,) = await task_event_repository.due_answers(datetime.now(UTC), limit=5)
    brief = TaskAnswer.model_validate(left.payload)
    assert brief.is_left_over
    assert 'Save this reply to priya@lakeside.in as a Gmail draft:\n"Thursday works."' in brief.note
    assert gmail.writes == []


async def _run_by_hand(task_id: str) -> None:
    run = await run_now(ME, task_id, datetime.now(UTC))
    await carry_out(run.id, do_the_work)


async def test_a_finished_thread_closes_and_new_mail_no_longer_reaches_it(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow(TaskFlag.NEEDS_REPLY)
    gmail.says = [decision(state="done", waiting_for="")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    stored = await _task(task)
    assert (stored.completed_by is not None and stored.completed_by.value) == "gaia"


async def test_an_unanswered_message_of_the_users_is_nudged_once(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    sent = gmail.send(THREAD, NOW)
    task = await _follow()
    gmail.says = [decision(state="waiting_for_reply", waiting_for="Priya to confirm")]
    await _hear(db, task, sent)
    await _run(task)
    due = nudge_at(NOW, NOW, ZONE)
    assert await _planned(task) == due
    stored = await _task(task)
    assert stored.expires_at == due + THREAD_QUIET

    gmail.says = [
        decision(
            state="waiting_for_reply",
            waiting_for="Priya to confirm",
            draft="write",
            draft_text="Any news?",
            tell_now=True,
            message="I wrote a nudge.",
        )
    ]
    await _run(task, due)

    assert "A NUDGE IS DUE" in gmail.prompts[-1]
    assert gmail.writes[-1][1]["recipient_email"] == "priya@lakeside.in"
    assert (await _kept(task)).nudged_for == sent
    assert await _planned(task) is None
    # The user finds it in their brief; it is not worth a message of its own.
    assert await _owed(db) == []


@pytest.mark.parametrize("what", ["gone", "gaias"])
async def test_a_thread_with_nothing_to_follow_is_let_go(
    db: AsyncEngine, gmail: Mailbox, what: str
) -> None:
    if what == "gaias":
        gmail.receive(THREAD, NOW, sender="GAIA Support <support@heygaia.io>")
    task = await _follow(TaskFlag.NEEDS_REPLY)
    await _hear(db, task, "any")
    run = await _run(task)
    stored = await _task(task)
    assert run.status == "success"
    assert stored.completed_by is not None
    assert stored.completed_by.value == "system"
    assert gmail.prompts == []


def _dawn() -> datetime:
    """Return the last time the sweep's hour came on the user's clock."""
    today = NOW.astimezone(ZONE).replace(hour=5, minute=10, second=0)
    return (today if today <= NOW else today - DAY).astimezone(UTC)


async def test_mail_no_event_told_of_is_found_at_dawn_and_read_once(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    first = gmail.receive(THREAD, NOW - 2 * DAY)
    task = await _follow(TaskFlag.NEEDS_REPLY, read_up_to=first)
    await _listen(db, task)
    dawn = _dawn()
    assert await sweep.read_missed_mail(dawn) == 0
    missed = gmail.receive(THREAD, NOW - HOUR)
    assert await sweep.read_missed_mail(dawn + 3 * HOUR) == 0
    assert await sweep.read_missed_mail(dawn) == 1
    # Its event comes after all, beside the sweep's look.
    await _hear(db, task, missed)
    gmail.says = [decision()]
    await _run(task)
    if await start_due(datetime.now(UTC)):
        live = await task_run_repository.live(task)
        assert live is not None
        await carry_out(live.id, do_the_work)
    assert len(gmail.prompts) == 1
    assert (await _kept(task)).last_message_id == missed


@pytest.mark.parametrize(
    ("flags", "days_quiet", "due_in", "closes"),
    [
        ((TaskFlag.NEEDS_REPLY,), 8, None, True),
        ((TaskFlag.NEEDS_REPLY,), 6, None, False),
        ((TaskFlag.WAITING_FOR_REPLY,), 16, None, True),
        ((TaskFlag.WAITING_FOR_REPLY,), 8, None, False),
        ((TaskFlag.ACTION_NEEDED,), 8, None, True),
        ((TaskFlag.ACTION_NEEDED,), 8, 3, False),
        ((), 8, None, True),
    ],
)
async def test_threads_from_before_close_exactly_when_the_rule_says(
    db: AsyncEngine,
    gmail: Mailbox,
    flags: tuple[TaskFlag, ...],
    days_quiet: int,
    due_in: int | None,
    closes: bool,
) -> None:
    gmail.receive(THREAD, NOW - days_quiet * DAY)
    task = await _follow(*flags)
    await _listen(db, task)
    if due_in is not None:
        due: date = (NOW + due_in * DAY).astimezone(ZONE).date()
        await task_repository.update(
            task, user_id=ME, update=TaskUpdate(due_on=due, due_timezone=KOLKATA)
        )
    dawn = _dawn()
    assert await sweep.read_missed_mail(dawn) == 1
    assert ((await _task(task)).completed_at is not None) is closes
    # One that stays is read once by the new code, which then knows where it stands.
    assert await task_event_repository.is_anything_waiting(task) is not closes


async def test_an_open_thread_closes_on_its_last_day_whoever_owes_a_reply(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow(TaskFlag.NEEDS_REPLY)
    assert await end_expired(NOW + THREAD_QUIET - MINUTE) == 0
    assert await end_expired(NOW + THREAD_QUIET) == 1
    stored = await _task(task)
    assert stored.completed_by is not None
    assert stored.completed_by.value == "system"


async def test_the_threads_of_a_removed_account_are_let_go(db: AsyncEngine) -> None:
    gone, stays = await _follow(thread="t-gone"), await _follow(thread="t-stays")
    async with db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE tasks SET external_ref_account = CASE id WHEN :gone THEN 'a1' ELSE 'a2' END"
            ),
            {"gone": gone},
        )
    await account_removed(ME, GMAIL_INTEGRATION_ID, "a1")
    assert (await _task(gone)).completed_at is not None
    assert (await _task(stays)).completed_at is None


async def test_the_days_questions_go_out_once_after_nine_to_a_user_with_no_brief(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []

    async def _queue(*waits: WaitDocument) -> None:
        for wait in waits:
            told.append(wait.subject_name)
            assert await wait_repository.queue_announcement(wait)

    monkeypatch.setattr(asking, "queue_for_ask_batch", _queue)
    task = await _follow()
    gmail.says = [decision(question="Which floor plan does Priya mean?")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    assert told == []

    tomorrow = (datetime.now(UTC) + DAY).astimezone(ZONE)
    nine = tomorrow.replace(hour=9, minute=10)
    assert await asking.ask_the_days_questions(nine - HOUR) == 0
    assert await asking.ask_the_days_questions(nine) == 1
    assert await asking.ask_the_days_questions(nine + HOUR) == 0
    assert told == ["Which floor plan does Priya mean?"]


async def test_a_user_whose_brief_will_ask_is_not_asked_twice(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _yes(_user_id: str) -> bool:
        return True

    monkeypatch.setattr(asking, "brief_will_carry", _yes)
    task = await _follow()
    gmail.says = [decision(question="Which floor plan does Priya mean?")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    tomorrow = (datetime.now(UTC) + DAY).astimezone(ZONE).replace(hour=9, minute=10)
    assert await asking.ask_the_days_questions(tomorrow) == 0


REF = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=THREAD)
REQUEST = TaskCreateRequest.model_validate({"title": "Rahul · quote", "assignee": "gaia"})


async def test_following_a_thread_the_user_wrote_last_on_looks_for_an_answer(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    sent = gmail.send(THREAD, NOW)
    opened = await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras()))
    due = nudge_at(NOW, NOW, ZONE)
    assert opened.task.flags == [TaskFlag.WAITING_FOR_REPLY]
    assert await _planned(opened.task.id) == due
    assert opened.task.expires_at == due + THREAD_QUIET
    # Whoever opened it had read this far.
    assert (await _kept(opened.task.id)).last_message_id == sent


async def test_a_follow_up_time_the_user_named_stands(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    gmail.send(THREAD, NOW)
    at = NOW + 20 * DAY
    step = NextStep(waiting_on=WaitingOn.EVENT, waiting_for="Rahul to answer", check_at=at)
    opened = await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras(), step))
    assert await _planned(opened.task.id) == at
    assert opened.task.expires_at == at + THREAD_QUIET
    assert opened.task.waiting_for == "Rahul to answer"


@pytest.mark.parametrize(
    ("sender", "says"),
    [
        (None, "Gmail has no thread with that id. Pass the thread id, not a message id"),
        (
            "GAIA Support <support@heygaia.io>",
            "Only GAIA itself wrote on this thread, so there is nothing to follow",
        ),
    ],
)
async def test_a_thread_with_nothing_to_follow_is_refused(
    gmail: Mailbox, sender: str | None, says: str
) -> None:
    if sender is not None:
        gmail.receive(THREAD, NOW, sender=sender)
    with pytest.raises(AppError) as refused:
        await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras()))
    assert (refused.value.message, refused.value.status_code) == (says, 422)


async def test_a_thread_has_one_task_however_often_it_is_opened(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    gmail.receive(THREAD, NOW)
    first, second = await asyncio.gather(
        *(threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras())) for _ in range(2))
    )
    third = await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras()))
    assert first.task.id == second.task.id == third.task.id
    assert sorted([first.was_open, second.was_open]) == [False, True]
    assert third == threads.OpenedThread(third.task, was_open=True)
    assert (third.task.external_ref_source, third.task.external_ref_id) == (REF.source, THREAD)


async def test_what_an_opened_thread_asks_sets_its_last_day(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    gmail.receive(THREAD, NOW)
    due = (NOW + 20 * DAY).astimezone(ZONE).date()
    request = REQUEST.model_copy(update={"due": DueInput(on=due)})
    opened = await threads.open_thread(
        ME, REF, request, KOLKATA, Opening(TaskExtras(flags=[TaskFlag.ACTION_NEEDED]))
    )
    assert opened.task.expires_at == datetime.combine(due + 2 * DAY, time.min, tzinfo=ZONE)
    assert await _planned(opened.task.id) is None

    gmail.receive("t-2", NOW)
    ref = REF.model_copy(update={"id": "t-2"})
    owed = await threads.open_thread(ME, ref, REQUEST, KOLKATA, Opening(TaskExtras()))
    assert owed.task.flags == []
    assert owed.task.expires_at is not None
    assert abs(owed.task.expires_at - (datetime.now(UTC) + THREAD_QUIET)) < MINUTE

    gmail.receive("t-3", NOW)
    ref = REF.model_copy(update={"id": "t-3"})
    step = NextStep(waiting_on=WaitingOn.EVENT, check_at=NOW + 3 * DAY)
    looked = await threads.open_thread(ME, ref, REQUEST, KOLKATA, Opening(TaskExtras(), step))
    # A look somebody asked for keeps the thread open a week past it.
    assert looked.task.expires_at == NOW + 3 * DAY + THREAD_QUIET


async def test_a_person_writing_from_gaias_support_thread_is_followed(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    gmail.receive(THREAD, NOW - HOUR, sender="GAIA Support <support@heygaia.io>")
    gmail.receive(THREAD, NOW, sender=PRIYA)
    opened = await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras()))
    assert opened.was_open is False


async def test_a_thread_that_comes_back_keeps_its_task_and_its_draft(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="First.")]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR))
    await _run(task)
    draft = (await _kept(task)).draft
    assert await end_expired(NOW + 8 * DAY) == 1

    back = gmail.receive(THREAD, NOW)
    opened = await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras()))
    assert (opened.task.id, opened.came_back, opened.task.completed_at) == (task, True, None)
    assert (await _kept(task)) == MailThread(last_message_id=back, draft=draft)
    assert opened.task.flags == []


async def test_a_look_the_user_asked_for_tells_them_with_no_news(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    message = gmail.receive(THREAD, NOW)
    task = await _follow(TaskFlag.NEEDS_REPLY, read_up_to=message)
    gmail.says = [decision(tell_now=True, message="Priya still waits for the floor plan.")]
    await _run_by_hand(task)
    assert "THEY WANT A LOOK NOW" in gmail.prompts[-1]
    assert [owed["message"] for owed in await _owed(db)] == [
        "Priya still waits for the floor plan."
    ]


async def test_the_agent_is_told_only_what_was_left_to_it_and_which_account_the_thread_is_in(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = make_integration_record(make_integration_account("ca_1"), user_id=ME)
    (account,) = record.accounts

    async def _record(*_: object) -> object:
        return record

    monkeypatch.setattr(prompt, "get_account_record", _record)
    task_id = await _follow(TaskFlag.NEEDS_REPLY)
    async with db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET external_ref_account = :account"), {"account": account.id}
        )
    task = await _task(task_id)
    run = await run_now(ME, task_id, datetime.now(UTC))

    left = TaskAnswer(note="Make a payment link", is_left_over=True)
    told = await prompt.brief_run(task, run, [], opens_with=left)
    assert told.startswith("Make a payment link\n\n")
    assert "Execute this task" not in told
    assert "GAIA's mail code reads the thread, writes and keeps its reply draft" in told
    assert f'pass account="{account.id}" to execute' in told

    answered = await prompt.brief_run(task, run, [], opens_with=TaskAnswer(note="They said yes"))
    assert answered.startswith("They said yes\n\nExecute this task: Priya · floor plan\n\n")
    assert (await prompt.brief_run(task, run, [])).startswith("Execute this task: ")
