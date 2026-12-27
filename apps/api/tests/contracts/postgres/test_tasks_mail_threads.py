"""Followed mail threads: every message is read once, the user's own words are never touched, nothing is asked or told twice."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.mail_world import (
    CREATE,
    DELETE,
    OWNER,
    PRIYA,
    UPDATE,
    Mailbox,
    decision,
)
from tests.contracts.postgres.task_world import ME
from tests.helpers import connect_postgres_app, ensure_postgres_conversation
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
)

from app.agents.core.background.todo_run import FinishedTodoRun, TodoRunRequest
from app.agents.prompts.mail_thread_prompts import MAIL_THREAD_USER_WROTE_LAST
from app.constants.hil import HIL_JUDGE_MAX_USER_TURNS
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.mail_threads import BRIEF_IS_NEAR, THREAD_QUIET
from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.constants.task_work import TaskCompleter, WaitingOn
from app.constants.tasks import (
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskFlag,
    TaskOrigin,
    TriggerKind,
    TriggerSetter,
)
from app.constants.triggers import (
    GMAIL_EMAIL_SENT_TRIGGER_NAME,
    GMAIL_NEW_MESSAGE_TRIGGER_NAME,
)
from app.constants.user_activity import ActivityStatus
from app.constants.waits import AskAnnouncement, WaitCondition, WaiterKind
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.waits import wait_repository
from app.models.agent_config import AgentConfigurableView
from app.models.app_event_models import AppEvent
from app.models.brief_candidate_models import MustShowReason
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import Notice, UserMessage
from app.models.conversation_models import ConversationDocument
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.integration_models import IntegrationAccount
from app.models.mail_thread_models import MailThread
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    NotificationRequest,
    NotificationStatus,
    notification_id,
)
from app.models.outbox_models import TaskMessage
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
from app.models.typed_answer import TypedAnswer
from app.models.user_instructions_models import GLOBAL_INSTRUCTIONS_SCOPE
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.models.workflow_models import TriggerType
from app.schemas.tasks import (
    DueInput,
    EventTriggerInput,
    TaskCreateRequest,
    TaskUpdateRequest,
)
from app.services.briefing.candidates.tracked import waiting_candidates
from app.services.briefing.clock import UserClock
from app.services.briefing.fact_pool.must_show import must_show_reason
from app.services.briefing.held import HeldSource
from app.services.briefing.work import read_work
from app.services.canvas_markdown import CANVAS_TEMPLATE, section_body, starting_canvas
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation_service import get_or_create_task_conversation
from app.services.delivery.chat_channel import ChatChannel
from app.services.hil import notify
from app.services.hil.their_words import ByGaia, TheirWords
from app.services.mail import thread_reader
from app.services.question_service import (
    ask_for_task,
    ask_question,
    close_question,
    open_question_of,
    resume_with_answer,
)
from app.services.tasks import keeping_up, threads, writing
from app.services.tasks.desk import INBOX_DESK_REF
from app.services.tasks.engine import agent, checks, delivering, pipelines, prompt
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.engine.circumstances import account_removed
from app.services.tasks.engine.closing import close_if_open
from app.services.tasks.engine.expiring import end_expired
from app.services.tasks.engine.finishing import begin, close_lost
from app.services.tasks.engine.hearing import hear
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import run_now, start_due
from app.services.tasks.jobs import running as jobs_running
from app.services.tasks.jobs.mail_thread import asking, facts as mail_facts, sweep
from app.services.tasks.jobs.mail_thread.timing import nudge_at
from app.services.tasks.reading import require_task
from app.services.tasks.record import TaskRecord, keep_record
from app.services.tasks.ref_watch_spec import on_mail_thread
from app.services.tasks.threads import Opening
from app.utils.errors import AppError
from app.utils.timezone import Timezone
from shared.py.analytics.catalog.tasks import TaskResultDelivered
from shared.py.conversation_wire import ReplyOutcome
from shared.py.ids import new_object_id

KOLKATA = "Asia/Kolkata"
ZONE = Timezone.parse_strict(KOLKATA).tzinfo
NOW = datetime.now(UTC).replace(microsecond=0)
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
THREAD = "18c2f0a9b7d4e611"
#: Stands for the conversation runtime's connections.
PORTS = object()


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


async def _looks(task_id: str) -> list[tuple[str, datetime | None]]:
    """Return every look at the task there ever was a plan for: how it stands, and when it is."""
    triggers = (await task_trigger_repository.for_tasks(ME, [task_id])).get(task_id, [])
    return [(t.status.value, t.next_fire_at) for t in triggers if t.kind.value == "at"]


async def _question(task_id: str) -> str | None:
    asked = await open_question_of(ME, WaiterKind.TASK, task_id)
    return asked.subject_name if asked is not None else None


async def _owed(db: AsyncEngine, effect: str = "task_message") -> list[dict[str, object]]:
    async with db.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT payload FROM outbox WHERE effect = :effect AND user_id = :me"
                " ORDER BY created_at, id"
            ),
            {"effect": effect, "me": ME},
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
    gmail.says = [
        decision(question="Which floor plan does Priya mean?", choices=["The flat", "The loft"])
    ]
    await _hear(db, task, first)
    await _run(task)
    assert await _question(task) == "Which floor plan does Priya mean?"
    asked = await open_question_of(ME, WaiterKind.TASK, task)
    assert asked is not None and asked.choices == ["The flat", "The loft"]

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

    words = "The second floor"
    assert await resume_with_answer(question, words, "reply", typed=words)
    answered = (await _brief_of_the_agent(task)).answered
    assert answered is not None
    assert answered.words == words
    assert answered.question.endswith("Which floor plan does Priya mean?")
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


@pytest.mark.parametrize(
    ("brief_in", "told"),
    [(BRIEF_IS_NEAR, []), (BRIEF_IS_NEAR + MINUTE, ["She moved the visit to noon."])],
)
async def test_news_with_a_brief_about_to_come_waits_for_it(
    db: AsyncEngine,
    gmail: Mailbox,
    monkeypatch: pytest.MonkeyPatch,
    brief_in: timedelta,
    told: list[str],
) -> None:
    async def _brief(user_id: str) -> datetime | None:
        return NOW + brief_in if user_id == ME else None

    monkeypatch.setattr(mail_facts, "next_brief_at", _brief)
    monkeypatch.setattr(jobs_running, "datetime", SimpleNamespace(now=lambda _zone: NOW))
    task = await _follow()
    gmail.says = [decision(tell_now=True, message="She moved the visit to noon.")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    assert [owed["message"] for owed in await _owed(db)] == told


async def test_a_task_the_user_finishes_while_the_mail_is_read_keeps_nothing_of_it(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(question="Which floor plan?", tell_now=True, message="She asks.")]

    async def _finished() -> None:
        await writing.update_task(ME, task, TaskUpdateRequest(is_done=True), KOLKATA)

    gmail.while_it_thinks = _finished
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    assert await task_repository.mail_thread(task) is None
    assert await _question(task) is None
    assert await _owed(db) == []


async def test_a_message_is_asked_about_once_until_the_user_answers(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(question="Which floor plan?")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    question = await open_question_of(ME, WaiterKind.TASK, task)
    assert question is not None

    # The answer raises a question of its own about the same message, and that one is asked.
    gmail.says = [decision(question="With the balcony or without?")]
    await resume_with_answer(question, "The second floor", "reply")
    await _run(task)
    again = await open_question_of(ME, WaiterKind.TASK, task)
    assert again is not None and again.subject_name == "With the balcony or without?"

    # Let go unanswered, it is not asked again for that message.
    assert await close_question(again, "new_run")
    await _run_by_hand(task)
    assert len(gmail.prompts) == 3
    assert await _question(task) is None


@pytest.mark.parametrize(
    ("free", "offers", "takes"), [([], True, 30), ([], False, None), (None, True, None)]
)
async def test_a_question_about_when_can_be_answered_from_a_calendar_that_can_be_read(
    db: AsyncEngine,
    gmail: Mailbox,
    monkeypatch: pytest.MonkeyPatch,
    free: list[object] | None,
    offers: bool,
    takes: int | None,
) -> None:
    monkeypatch.setattr(mail_facts, "free_times", AsyncMock(return_value=free))
    offered = [{"day": "2027-01-07", "clock": "16:00", "fit": "not_free"}] if offers else []
    gmail.says = [decision(question="When suits you?", times_offered=offered)]
    task = await _follow()
    await _hear(db, task, gmail.receive(THREAD, NOW, body="Can we talk on Thursday at 4?"))
    await _run(task)
    kept = await task_ask_repository.get(task, user_id=ME)
    assert kept is not None
    assert (kept.question, kept.takes_minutes) == ("When suits you?", takes)


async def test_a_look_reads_the_thread_as_its_user_and_knows_all_that_is_known(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = make_integration_account(
        "ca_2", label="Work", identity={"id": "7", "mail": "Me@Acme.dev"}
    )
    record = make_integration_record(make_integration_account("ca_1"), work, user_id=ME)
    free = (NOW.astimezone(ZONE), (NOW + HOUR).astimezone(ZONE))
    asked: list[tuple[object, ...]] = []

    async def _record(user_id: str, integration_id: str) -> object:
        return record if (user_id, integration_id) == (ME, "gmail") else None

    async def _profile(user_id: str) -> str:
        return f"Knows of {user_id}: signs as Me"

    async def _instructions(user_id: str) -> dict[str, str]:
        assert user_id == ME
        return {GLOBAL_INSTRUCTIONS_SCOPE: "Always be brief", "gmail": "Sign mail as Me"}

    async def _free(*given: object) -> list[object]:
        asked.append(given)
        return [free]

    monkeypatch.setattr(thread_reader, "get_account_record", _record)
    monkeypatch.setattr(mail_facts, "get_account_record", _record)
    monkeypatch.setattr(mail_facts, "user_profile", _profile)
    monkeypatch.setattr(mail_facts, "free_times", _free)
    monkeypatch.setattr(jobs_running, "datetime", SimpleNamespace(now=lambda _zone: NOW))
    monkeypatch.setattr(mail_facts, "get_all_instructions", _instructions)
    trip = await writing.create_task(
        ME,
        TaskCreateRequest.model_validate({"title": "The move", "assignee": "gaia"}),
        KOLKATA,
        extras=TaskExtras(
            notes={TaskDocumentKind.CANVAS: "## Standing rules\n- Priya decides\n"},
            expires_at=NOW + DAY,
        ),
    )
    task = await _follow(body="Get the floor plan", parent_id=trip.id)
    canvas = "## Standing rules\n- No phone calls\n\n## Key Details\nflat: 4B\n\n## Current State\nShe asked.\n"
    await task_repository.write_note(task, TaskDocumentKind.CANVAS, canvas)
    async with db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET external_ref_account = 'ca_2' WHERE id = :id"), {"id": task}
        )
    gmail.says = [decision()]
    # Written to them and to someone else: they are not answered as one of the people on it.
    await _hear(db, task, gmail.receive(THREAD, NOW, headers={"To": "me@acme.dev, al@y.co"}))

    await _run(task)

    assert gmail.asked_as == {(ME, provider_account_id("ca_2"))}
    assert asked == [(ME, ZONE, NOW)]
    ((_, sent),) = gmail.writes
    assert (sent["recipient_email"], sent["cc"]) == ("priya@lakeside.in", ["al@y.co"])
    (prompt_read,) = gmail.prompts
    assert (
        "THEIR INSTRUCTIONS, later ones first when they disagree\n"
        "Always be brief\n---\nSign mail as Me\n---\n- Priya decides\n---\n- No phone calls\n---\n"
        "Get the floor plan\n\n"
        "NOTES FROM EARLIER LOOKS\nflat: 4B\nShe asked.\n\n"
    ) in prompt_read
    assert f"Knows of {ME}: signs as Me" in prompt_read
    assert mail_facts.written_times([free]) in prompt_read


@pytest.mark.parametrize(
    ("account", "in_copy"),
    [
        (make_integration_account("ca_1", label="Me@Acme.dev"), ["al@y.co"]),
        # Nothing says which address is theirs, so nobody is left out.
        (make_integration_account("ca_1", label="Work"), ["me@acme.dev", "al@y.co"]),
    ],
)
async def test_a_thread_in_no_named_account_is_in_the_users_main_one(
    db: AsyncEngine,
    gmail: Mailbox,
    monkeypatch: pytest.MonkeyPatch,
    account: IntegrationAccount,
    in_copy: list[str],
) -> None:
    record = make_integration_record(account, user_id=ME)
    monkeypatch.setattr(mail_facts, "get_account_record", AsyncMock(return_value=record))
    task = await _follow()
    gmail.says = [decision()]
    await _hear(db, task, gmail.receive(THREAD, NOW, headers={"To": "me@acme.dev, al@y.co"}))
    await _run(task)
    ((_, sent),) = gmail.writes
    assert sent["cc"] == in_copy


OFFICE = "office@lakeside.in"
ASK_THE_OFFICE = decision(
    write_to=f"Office <{OFFICE}>", draft_text="Hello, I rent 4B. Could I have the floor plan?"
)


@pytest.fixture
async def sent_on(db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch) -> str:
    """Follow a thread, both ways, whose newest mail sends the user on to somebody else."""
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    task = await _follow(TaskFlag.NEEDS_REPLY)
    for name in (GMAIL_NEW_MESSAGE_TRIGGER_NAME, GMAIL_EMAIL_SENT_TRIGGER_NAME):
        await task_trigger_repository.create(
            TaskTriggerDocument(
                id=new_object_id(),
                user_id=ME,
                task_id=task,
                kind=TriggerKind.EVENT,
                set_by=TriggerSetter.GAIA,
                trigger_name=name,
                integration_id=GMAIL_INTEGRATION_ID,
                conditions=[on_mail_thread(THREAD)],
            )
        )
    gmail.receive(THREAD, NOW, body=f"We do not keep those. Please write to {OFFICE}.")
    gmail.says = [ASK_THE_OFFICE]
    await _run_by_hand(task)
    return task


async def _new_mails_thread(task_id: str) -> str:
    draft = (await _kept(task_id)).draft
    assert draft is not None and draft.draft_thread_id is not None
    return draft.draft_thread_id


async def _heard_on(task_id: str) -> list[list[object]]:
    """Return the threads each of a task's listeners wakes it on."""
    triggers = (await task_trigger_repository.for_tasks(ME, [task_id])).get(task_id, [])
    return [[each.value for each in t.conditions] for t in triggers if t.kind is TriggerKind.EVENT]


async def test_a_mail_that_sends_the_user_on_gets_a_new_mail_drafted_to_whom_it_names(
    db: AsyncEngine, gmail: Mailbox, sent_on: str
) -> None:
    opened = await _new_mails_thread(sent_on)
    ((tool, saved),) = gmail.writes
    assert tool == CREATE
    assert (saved["recipient_email"], saved["subject"]) == (OFFICE, "Floor plan")
    assert (saved["cc"], saved["extra_recipients"], "thread_id" in saved) == ([], [], False)
    assert opened != THREAD
    assert gmail.drafts(THREAD) == []
    # The user has a mail to send, and nobody runs or tells them anything over it.
    task = await _task(sent_on)
    assert (task.completed_at, task.flags) == (None, [TaskFlag.NEEDS_REPLY])
    assert await task_event_repository.due_answers(datetime.now(UTC), limit=5) == []
    assert await _owed(db) == []
    assert await _heard_on(sent_on) == [[THREAD, opened]] * 2


async def test_a_new_mail_is_read_in_the_account_its_thread_is_in(
    db: AsyncEngine, gmail: Mailbox, sent_on: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = make_integration_record(make_integration_account("ca_2"), user_id=ME)
    monkeypatch.setattr(thread_reader, "get_account_record", AsyncMock(return_value=record))
    async with db.begin() as connection:
        await connection.execute(text("UPDATE tasks SET external_ref_account = 'ca_2'"))
    gmail.asked_as.clear()
    gmail.says = [decision()]
    await _run_by_hand(sent_on)
    assert gmail.asked_as == {(ME, provider_account_id("ca_2"))}


async def test_a_listener_of_the_users_own_hears_what_they_chose_whatever_is_drafted(
    db: AsyncEngine, gmail: Mailbox, sent_on: str
) -> None:
    """Only the listeners on the thread move with the draft; one for all their mail stays that."""
    await task_trigger_repository.create(
        TaskTriggerDocument(
            id=new_object_id(),
            user_id=ME,
            task_id=sent_on,
            kind=TriggerKind.EVENT,
            set_by=TriggerSetter.USER,
            trigger_name=GMAIL_NEW_MESSAGE_TRIGGER_NAME,
            integration_id=GMAIL_INTEGRATION_ID,
        )
    )
    gmail.receive(THREAD, datetime.now(UTC), body="Found it after all. Is A4 all right?")
    gmail.says = [decision(draft_text="A4 is fine.")]
    await _run_by_hand(sent_on)

    assert sorted(await _heard_on(sent_on)) == [[], [THREAD], [THREAD]]


async def test_the_thread_of_a_sent_mail_is_followed_as_the_first_one_was(
    db: AsyncEngine, gmail: Mailbox, sent_on: str, make_integration: MakeIntegration
) -> None:
    await make_integration("gmail")
    await connect_postgres_app(db, ME, "gmail", accounts=["a1"])
    whole = await writing.create_task(ME, REQUEST.model_copy(update={"title": "Move"}), KOLKATA)
    async with db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE tasks SET external_ref_account = 'a1', parent_id = :whole,"
                " reads_only_from_apps = true WHERE id = :id"
            ),
            {"whole": whole.id, "id": sent_on},
        )
    opened, sent_at = await _new_mails_thread(sent_on), datetime.now(UTC)
    gmail.send_draft(opened, sent_at)
    gmail.says = [decision(state="done", draft="keep")]
    await _run_by_hand(sent_on)

    ref = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=opened)
    onward = await task_repository.latest_about(ME, ref)
    assert onward is not None
    assert (onward.external_ref_account, onward.parent_id) == ("a1", whole.id)
    assert (onward.delivery, onward.reads_only_from_apps) == (TaskDelivery.BRIEF, True)
    assert onward.origin is TaskOrigin.SYSTEM
    (canvas,) = await task_repository.notes(onward.id)
    assert canvas.body == starting_canvas("Priya · floor plan")
    # It is let go a week after the nudge, which comes by day on the user's own clock.
    assert onward.expires_at == nudge_at(sent_at, sent_at, ZONE) + THREAD_QUIET


async def test_once_the_new_mail_is_sent_its_own_thread_is_followed_and_the_old_one_let_go(
    db: AsyncEngine, gmail: Mailbox, sent_on: str
) -> None:
    opened = await _new_mails_thread(sent_on)
    # They reword it first, which Gmail tells nobody of, and look again in between.
    gmail.edit_draft(opened)
    gmail.says = [decision(draft="keep")]
    await _run_by_hand(sent_on)
    assert "The user changed it" in gmail.prompts[-1]
    assert gmail.tools_used == [CREATE]

    message = gmail.send_draft(opened, datetime.now(UTC))
    payload: dict[str, object] = {"thread_id": opened, "message_id": message}
    event = AppEvent(GMAIL_EMAIL_SENT_TRIGGER_NAME, payload, message, ME)
    assert await hear(event, datetime.now(UTC)) == 1
    gmail.says = [decision(state="done", draft="keep")]
    assert (await _run(sent_on, datetime.now(UTC) + HOUR)).status == "success"
    assert "The user has sent the new mail" in gmail.prompts[-1]
    assert "I rent 4B" in gmail.prompts[-1]
    assert (await _task(sent_on)).completed_at is not None

    ref = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=opened)
    onward = await task_repository.latest_about(ME, ref)
    assert onward is not None
    assert (onward.title, onward.flags) == ("Priya · floor plan", [TaskFlag.WAITING_FOR_REPLY])
    gmail.says = [decision(state="waiting_for_reply", draft="keep")]
    await _run(onward.id, datetime.now(UTC) + HOUR)
    # From here it is a thread like any other: nobody answers, and a nudge is planned.
    planned = await _planned(onward.id)
    assert planned is not None and planned > datetime.now(UTC) + DAY


async def test_a_new_mail_whose_sending_no_event_told_of_is_found_at_dawn(
    db: AsyncEngine, gmail: Mailbox, sent_on: str
) -> None:
    dawn = _dawn() + DAY
    with patch("app.services.tasks.engine.one_by_one.log.error") as broke:
        assert await sweep.read_missed_mail(dawn) == 0
    broke.assert_not_called()
    gmail.send_draft(await _new_mails_thread(sent_on), datetime.now(UTC))
    assert await sweep.read_missed_mail(dawn) == 1
    gmail.says = [decision(state="waiting_for_reply", draft="keep")]
    await _run(sent_on, dawn)
    # Something is still awaited here; its own mail is all it listens for again.
    assert (await _task(sent_on)).completed_at is None
    assert (await _kept(sent_on)).draft is None
    assert await _heard_on(sent_on) == [[THREAD]] * 2


async def test_a_new_mail_the_user_threw_away_is_not_written_again(
    db: AsyncEngine, gmail: Mailbox, sent_on: str
) -> None:
    del gmail.threads[await _new_mails_thread(sent_on)]
    gmail.says = [ASK_THE_OFFICE]
    await _run_by_hand(sent_on)
    assert "The user threw away the draft" in gmail.prompts[-1]
    assert gmail.tools_used == [CREATE]


async def test_what_the_user_writes_on_the_thread_leaves_the_new_mail_alone(
    db: AsyncEngine, gmail: Mailbox, sent_on: str
) -> None:
    opened = await _new_mails_thread(sent_on)
    gmail.send(THREAD, datetime.now(UTC), body="Thanks, I will write to them.")
    gmail.says = [decision(draft="keep")]
    await _run_by_hand(sent_on)
    assert gmail.tools_used == [CREATE]
    assert await _new_mails_thread(sent_on) == opened


async def test_a_new_ask_changes_the_new_mail_in_place(
    db: AsyncEngine, gmail: Mailbox, sent_on: str
) -> None:
    opened = await _new_mails_thread(sent_on)
    gmail.receive(THREAD, datetime.now(UTC), body="Better: keys@lakeside.in, not the office.")
    gmail.says = [decision(write_to="keys@lakeside.in", draft_text="Hello, 4B again.")]
    await _run_by_hand(sent_on)
    tool, saved = gmail.writes[-1]
    assert (tool, saved["recipient_email"], saved["thread_id"]) == (
        UPDATE,
        "keys@lakeside.in",
        opened,
    )
    assert await _new_mails_thread(sent_on) == opened


async def test_a_reply_takes_the_place_of_a_new_mail_and_never_of_the_users_own_words(
    db: AsyncEngine, gmail: Mailbox, sent_on: str
) -> None:
    opened = await _new_mails_thread(sent_on)
    gmail.receive(THREAD, datetime.now(UTC), body="Found it after all. Is A4 all right?")
    theirs = gmail.receive(THREAD, datetime.now(UTC), sender=OWNER, labels=("DRAFT",), body="Yes")
    gmail.says = [decision(draft_text="A4 is fine.")]
    await _run_by_hand(sent_on)
    assert gmail.tools_used == [CREATE]
    assert [draft["id"] for draft in gmail.drafts(THREAD)] == [theirs]

    gmail.discard_draft(THREAD)
    await _run_by_hand(sent_on)
    assert gmail.tools_used == [CREATE, DELETE, CREATE]
    assert gmail.writes[-1][1]["thread_id"] == THREAD
    assert gmail.drafts(opened) == []
    assert (draft := (await _kept(sent_on)).draft) is not None and draft.draft_thread_id is None
    assert await _heard_on(sent_on) == [[THREAD]] * 2


async def test_a_new_mail_the_user_wants_to_be_asked_about_is_named_to_the_agent_as_a_draft(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    gmail.asks_before = {CREATE}
    task = await _follow()
    gmail.says = [ASK_THE_OFFICE]
    await _hear(db, task, gmail.receive(THREAD, NOW, body=f"Please write to {OFFICE}."))
    await _run(task)
    brief = await _brief_of_the_agent(task)
    assert f'Save this new mail "Floor plan" to {OFFICE} as a Gmail draft:' in brief.note


@pytest.mark.parametrize(
    ("said", "answered", "can_wait"),
    [
        ({}, False, True),
        ({"tell_now": True, "message": "Due today."}, False, False),
        ({}, True, False),
    ],
)
async def test_what_comes_of_left_over_work_waits_unless_the_user_does(
    db: AsyncEngine, gmail: Mailbox, said: dict[str, object], answered: bool, can_wait: bool
) -> None:
    task = await _follow()
    typed = TypedAnswer(question="Which account?", words="The business one") if answered else None
    if typed:
        yes = TaskAnswer(note="The user answered: Business", answered=typed)
        await task_event_repository.answer(ME, task, "question:1", yes, datetime.now(UTC))
        gmail.receive(THREAD, NOW - 3 * DAY)
    else:
        await _hear(db, task, gmail.receive(THREAD, NOW))
    gmail.says = [decision(work="Make a payment link", **said)]
    await _run(task)
    brief = await _brief_of_the_agent(task)
    assert brief.can_wait is can_wait
    # Their yes to the thread's question is their word for the work it leads to.
    assert brief.answered == typed


@pytest.mark.parametrize(
    ("delivery", "can_wait", "has_brief", "how"),
    [
        ("now", True, True, TaskDelivery.BRIEF),
        ("now", True, False, TaskDelivery.SILENT),
        ("brief", True, True, TaskDelivery.BRIEF),
        ("silent", True, True, TaskDelivery.SILENT),
        ("now", False, True, TaskDelivery.NOW),
        ("silent", False, True, TaskDelivery.SILENT),
    ],
)
async def test_a_result_nobody_waits_for_comes_with_the_brief_or_stays_in_the_task(
    db: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    delivery: str,
    can_wait: bool,
    has_brief: bool,
    how: TaskDelivery,
) -> None:
    held: list[str] = []
    sent: list[NotificationRequest] = []

    async def _hold(_user: str, source: HeldSource, texts: Iterable[str]) -> None:
        held.extend([source.id, *texts])

    async def _notify(request: NotificationRequest) -> SimpleNamespace:
        sent.append(request)
        record = SimpleNamespace(status=NotificationStatus.PENDING)
        return SimpleNamespace(record=record, chat_app=None, target=None)

    async def _brief_comes(user_id: str) -> bool:
        return has_brief and user_id == ME

    async def _is_gone_today(_user: str) -> bool:
        return False

    monkeypatch.setattr(delivering, "hold_for_brief", _hold)
    monkeypatch.setattr(delivering, "brief_will_carry", _brief_comes)
    # Today's went out already: what can wait still waits for the next.
    monkeypatch.setattr(delivering, "brief_carries_today", _is_gone_today)
    monkeypatch.setattr(delivering.notification_service, "notify", _notify)
    monkeypatch.setattr(delivering, "capture", lambda *_: None)
    task = await _follow(delivery=delivery)
    left = TaskAnswer(note="Make a payment link", is_left_over=True, can_wait=can_wait)
    await task_event_repository.answer(ME, task, "left_over:m1", left, datetime.now(UTC))
    assert await start_due(datetime.now(UTC)) == 1
    run = await task_run_repository.live(task)
    assert run is not None
    finished = FinishedTodoRun(
        run_id=run.id,
        todo_id=task,
        user_id=ME,
        conversation_id="c1",
        trigger_type=TriggerType.SCHEDULE,
        result_text="Made",
        write_up="Made the link",
        reply=ReplyOutcome.ANSWERED,
        message_class=ProactiveMessageClass.ROUTINE,
    )
    assert await delivering.deliver(await _task(task), finished, is_repeating=False) is how
    assert held == ([task, "Made the link"] if how is TaskDelivery.BRIEF else [])
    assert len(sent) == (how is TaskDelivery.NOW)


@pytest.mark.parametrize("can_wait", [True, False])
async def test_a_question_left_over_work_asks_waits_as_the_mail_steps_own_do(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch, can_wait: bool
) -> None:
    async def _telegram(_user: str) -> ChatChannel:
        return ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="1")

    async def _nobody_watches(*_: str) -> bool:
        return True

    queued: list[str] = []

    async def _queue(*waits: WaitDocument) -> None:
        queued.extend(wait.subject_name for wait in waits)

    monkeypatch.setattr(notify, "resolve_proactive_target", _telegram)
    monkeypatch.setattr(notify, "is_unwatched", _nobody_watches)
    monkeypatch.setattr(notify, "queue_for_ask_batch", _queue)
    task = await _follow()
    left = TaskAnswer(note="Make a payment link", is_left_over=True, can_wait=can_wait)
    await task_event_repository.answer(ME, task, "left_over:m1", left, datetime.now(UTC))
    assert await start_due(datetime.now(UTC)) == 1
    run = await task_run_repository.live(task)
    assert run is not None
    chat = await get_or_create_task_conversation(ME, task, "Priya")
    view = AgentConfigurableView(
        execution_mode="background", active_task_id=task, conversation_id=chat, stream_id="s1"
    )
    asked = await ask_question(view, ME, "For how much?", about="the link")
    assert asked is not None
    await notify.notify_question_pending(asked, task_run_id=run.id)
    assert queued == ([] if can_wait else ["For how much?"])
    (kept,) = await wait_repository.find_open(ME, WaitCondition.QUESTION_ANSWERED)
    assert kept.reply_to == (f"telegram:{ME}" if can_wait else None)


async def test_a_task_whose_user_is_gone_is_a_fault(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = await _task(await _follow())
    run = await run_now(ME, task.id, NOW)
    monkeypatch.setattr(jobs_running.user_repository, "get", AsyncMock(return_value=None))
    with pytest.raises(LookupError, match=f"^task {task.id} belongs to no user$"):
        await do_the_work(task, run, [])


async def test_a_look_the_user_planned_tells_them_and_one_tried_again_after_its_nudge_does_not(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    sent = gmail.send(THREAD, NOW - 6 * DAY)
    task = await _follow(TaskFlag.WAITING_FOR_REPLY)
    await task_repository.keep_mail_thread(task, MailThread(last_message_id=sent, nudged_for=sent))
    gmail.says = [decision(state="waiting_for_reply", tell_now=True, message="Still nothing.")]
    step = NextStep(waiting_on=WaitingOn.EVENT, check_at=NOW + MINUTE)
    await writing.wait_until(ME, task, step)
    run = await _run(task, NOW + 2 * MINUTE)
    assert "THEY WANT A LOOK NOW" in gmail.prompts[-1]
    assert len(await _owed(db)) == 1

    again = run.model_copy(update={"retry_of_id": run.id})
    result = await do_the_work(await _task(task), again, [])
    assert result is not None and result.summary == "Nothing new on the thread"
    assert len(gmail.prompts) == 1


async def test_a_thread_deleted_between_two_reads_is_let_go(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mail_facts, "read_whole", AsyncMock(return_value=None))
    task = await _follow()
    await _hear(db, task, gmail.receive(THREAD, NOW))
    run = await _run(task)
    assert (run.status, run.summary) == ("success", mail_facts.GONE)
    assert (await _task(task)).completed_by is TaskCompleter.SYSTEM


async def test_a_promise_the_user_made_gets_no_draft_and_is_in_the_brief_on_its_day(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    """Regression: GAIA drafted the promise the user had just sent, to the person they sent it to."""
    task = await _follow()
    gmail.says = [decision(draft="write", draft_text="Which numbers do you need?")]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR, body="Can you send the numbers?"))
    await _run(task)
    assert len(gmail.drafts(THREAD)) == 1

    friday = (NOW + 3 * DAY).astimezone(ZONE).date()
    repeats = decision(draft="write", draft_text="I will send them on Friday.", act_by=friday)
    owed = decision(
        draft="keep", act_by=friday, now_true=f"You promised Priya the numbers by {friday}."
    )
    gmail.says = [repeats, owed]
    await _hear(db, task, gmail.send(THREAD, NOW, body="I will send them on Friday."))
    await _run(task)

    # It is told so only once the user wrote last, and told again when it drafts all the same.
    assert [MAIL_THREAD_USER_WROTE_LAST in read for read in gmail.prompts] == [False, True, True]
    # What was drafted for the message they answered themselves goes, and nothing takes its place.
    assert gmail.tools_used == [CREATE, DELETE]
    assert gmail.drafts(THREAD) == []
    assert (await _kept(task)).draft is None
    stored = await _task(task)
    assert (stored.flags, stored.due_on) == ([TaskFlag.NEEDS_REPLY], friday)
    # No look of its own that day: their brief must say it, however often it did before.
    assert await _looks(task) == []
    work = (await read_work(ME, NOW - DAY)).tracked_work(NOW - DAY)
    (item,) = waiting_candidates(work)
    assert item.detail == f"You promised Priya the numbers by {friday}."
    that_morning = datetime.combine(friday, time(7), tzinfo=ZONE)
    shown_before = item.model_copy(update={"memory": MagicMock(), "moved": False})
    assert must_show_reason(shown_before, UserClock(ZONE, that_morning)) is MustShowReason.DUE_TODAY
    assert stored.expires_at is not None and stored.expires_at > that_morning + DAY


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


@pytest.mark.parametrize("why", [mail_facts.GONE, mail_facts.OWN_MAIL])
async def test_a_thread_with_nothing_to_follow_is_let_go(
    db: AsyncEngine, gmail: Mailbox, why: str
) -> None:
    if why == mail_facts.OWN_MAIL:
        gmail.receive(THREAD, NOW, sender="GAIA Support <support@heygaia.io>")
    task = await _follow(TaskFlag.NEEDS_REPLY)
    await _hear(db, task, "any")
    run = await _run(task)
    stored = await _task(task)
    assert (run.status, run.summary) == ("success", why)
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
    async def _yes(user_id: str) -> bool:
        return user_id == ME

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
    assert await _looks(opened.task.id) == [("active", at)]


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


async def test_a_thread_another_run_opened_first_is_that_ones(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    gmail.receive(THREAD, NOW)
    make = threads._make
    theirs: list[TaskDocument] = []

    async def _beaten(*asked: Any) -> TaskDocument:
        theirs.append(await make(*asked))
        raise AlreadyExistsError("tasks", "uq_tasks_open_external_ref")

    monkeypatch.setattr(threads, "_make", _beaten)
    opened = await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras()))
    assert (opened.task.id, opened.was_open, opened.came_back) == (theirs[0].id, True, False)


async def test_a_thread_opened_again_waits_and_is_looked_at_as_asked(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    heard: list[ExternalRef] = []

    def _messages_in(ref: ExternalRef) -> list[EventTriggerInput]:
        heard.append(ref)
        return []

    monkeypatch.setattr(threads, "_messages_in", _messages_in)
    gmail.send(THREAD, NOW)
    first = (await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras()))).task
    assert heard == [REF]
    await writing.update_task(ME, first.id, TaskUpdateRequest(is_done=True), KOLKATA)
    due = (NOW + 3 * DAY).astimezone(ZONE).date()
    step = NextStep(
        waiting_on=WaitingOn.EVENT, waiting_for="Rahul to answer", check_at=NOW + 20 * DAY
    )
    opened = await threads.open_thread(
        ME,
        REF,
        REQUEST.model_copy(update={"due": DueInput(on=due)}),
        KOLKATA,
        Opening(TaskExtras(), step),
    )
    back = opened.task
    assert (back.id, opened.came_back, back.waiting_on, back.waiting_for) == (
        first.id,
        True,
        WaitingOn.EVENT,
        "Rahul to answer",
    )
    assert (back.due_on, back.due_timezone) == (due, KOLKATA)
    assert back.expires_at == NOW + 20 * DAY + THREAD_QUIET
    # The look it had is the one that moves; it never has two.
    assert await _looks(first.id) == [("active", NOW + 20 * DAY)]


async def test_a_thread_that_was_never_looked_at_again_is_opened_with_the_look_asked_for(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    gmail.receive(THREAD, NOW)
    first = (await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras()))).task
    assert await _looks(first.id) == []
    await writing.update_task(ME, first.id, TaskUpdateRequest(is_done=True), KOLKATA)
    step = NextStep(waiting_on=WaitingOn.EVENT, check_at=NOW + 3 * DAY)
    await threads.open_thread(ME, REF, REQUEST, KOLKATA, Opening(TaskExtras(), step))
    assert await _looks(first.id) == [("active", NOW + 3 * DAY)]


async def test_two_users_without_a_brief_are_both_asked(
    db: AsyncEngine, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(asking, "queue_for_ask_batch", AsyncMock())
    other = "6812f0b3c9a14e2b7d5a9c01"
    await make_user(other)
    for owner in (ME, other):
        extras = TaskExtras(external_ref=REF)
        task = await writing.create_task(owner, REQUEST, KOLKATA, extras=extras)
        chat = await get_or_create_task_conversation(owner, task.id, "T")
        await ask_for_task(task, chat, "Which one?", about="it")
    tomorrow = (datetime.now(UTC) + 2 * DAY).replace(hour=10)
    assert await asking.ask_the_days_questions(tomorrow) == 2


async def test_what_an_opened_thread_asks_sets_its_last_day(
    gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    gmail.receive(THREAD, NOW)
    due = (NOW + 2 * DAY).astimezone(ZONE).date()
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


@pytest.mark.parametrize("body", ["He wants a call first", None], ids=["new words", "no words"])
async def test_a_thread_that_is_back_says_what_gaia_now_says_of_it_and_keeps_the_rest(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch, body: str | None
) -> None:
    monkeypatch.setattr(threads, "_messages_in", lambda _ref: [])
    gmail.receive(THREAD, NOW)
    begun = REQUEST.model_copy(update={"body": "Get his price"})
    first = (await threads.open_thread(ME, REF, begun, KOLKATA, Opening(TaskExtras()))).task
    trip = await writing.create_task(ME, REQUEST.model_copy(update={"title": "Trip"}), KOLKATA)
    await writing.update_task(ME, first.id, TaskUpdateRequest(is_done=True), KOLKATA)
    await ensure_postgres_conversation(db, "chat-b", ME)
    asked = {
        "title": "Rahul, call",
        "body": body,
        "priority": "high",
        "delivery": "silent",
        "reads_only_from_apps": True,
        "parent_id": trip.id,
    }
    request = TaskCreateRequest.model_validate({"assignee": "gaia", **asked})
    extras = TaskExtras(source_conversation_id="chat-b", flags=[TaskFlag.NEEDS_REPLY])

    back = (await threads.open_thread(ME, REF, request, KOLKATA, Opening(extras))).task

    assert (back.id, back.completed_at) == (first.id, None)
    assert back.model_dump(mode="json", include=set(asked)) == {
        **asked,
        "body": body or "Get his price",
    }
    assert back.flags == [TaskFlag.NEEDS_REPLY]
    # GAIA wrote its title in that chat, so only what they typed there counts as asked for.
    assert (back.source_conversation_id, back.worded_through_seq) == ("chat-b", 0)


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


async def _brief_of_the_agent(task_id: str) -> TaskAnswer:
    (left,) = await task_event_repository.due_answers(datetime.now(UTC), limit=5)
    assert left.task_id == task_id
    return TaskAnswer.model_validate(left.payload)


async def test_a_deadline_the_mail_names_becomes_the_tasks_day_until_the_thread_moves_it(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow(due={"on": "2027-02-01", "time": "10:00:00"})
    named = (NOW + 9 * DAY).astimezone(ZONE).date()
    ends = datetime.combine(named + 2 * DAY, time.min, tzinfo=ZONE)
    act = {"state": "action_needed", "draft": "keep", "act_by": named}
    gmail.says = [decision(**act)]
    await _hear(db, task, gmail.receive(THREAD, NOW - HOUR))
    await _run(task)
    stored = await _task(task)
    assert (stored.due_on, stored.due_time, stored.due_timezone) == (named, None, KOLKATA)
    assert (stored.flags, stored.expires_at) == ([TaskFlag.ACTION_NEEDED], ends)

    # The same day named again leaves what the user put beside it alone.
    await task_repository.update(task, user_id=ME, update=TaskUpdate(due_time=time(10, 0)))
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    assert (await _task(task)).due_time == time(10, 0)

    gmail.says = [decision(state="waiting_for_reply", waiting_for="Priya", act_by=named)]
    await _hear(db, task, gmail.receive(THREAD, NOW, body="Got it, will confirm"))
    await _run(task)
    stored = await _task(task)
    assert (stored.due_on, stored.due_timezone, stored.flags) == (
        None,
        None,
        [TaskFlag.WAITING_FOR_REPLY],
    )
    # Someone else wrote last, so there is no message of the user's to nudge.
    assert await _planned(task) is None


async def test_a_look_planned_before_goes_once_nobody_is_waited_for(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(state="waiting_for_reply", waiting_for="Priya")]
    await _hear(db, task, gmail.send(THREAD, NOW - HOUR))
    await _run(task)
    assert await _planned(task) == nudge_at(NOW - HOUR, NOW, ZONE)
    # They write once more: the wait starts over from that.
    await _hear(db, task, gmail.send(THREAD, NOW + 5 * DAY))
    await _run(task)
    assert await _looks(task) == [("active", nudge_at(NOW + 5 * DAY, NOW, ZONE))]

    # A time the user named stands while the thread does not move, and goes when it does.
    theirs = NOW + 30 * DAY
    step = NextStep(waiting_on=WaitingOn.EVENT, check_at=theirs)
    await writing.wait_until(ME, task, step)
    await _run_by_hand(task)
    stored = await _task(task)
    assert (await _planned(task), stored.expires_at) == (theirs, theirs + THREAD_QUIET)

    gmail.says = [decision()]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    assert await _looks(task) == [("ended", None)]


async def test_each_answer_and_each_message_may_leave_the_agent_work_of_its_own(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(question="Which account?", work="Look up the invoice")]
    await _hear(db, task, gmail.receive(THREAD, NOW))
    await _run(task)
    first = await _brief_of_the_agent(task)
    assert first.note.count("Look up the invoice") == 1
    # The thread is outside data in the agent's brief too.
    _, opened, rest = first.note.split("\n", 2)[2].partition("<<")
    assert opened and "Can you send the floor plan?" in rest
    async with db.begin() as connection:
        await connection.execute(text("UPDATE task_events SET handled_at = now(), payload = NULL"))

    question = await open_question_of(ME, WaiterKind.TASK, task)
    assert question is not None
    await resume_with_answer(question, "The business one", "reply")
    await _run(task)
    assert "Look up the invoice" in (await _brief_of_the_agent(task)).note


async def test_mail_that_broke_through_quiet_hours_is_told_through_them_too(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    gmail.says = [decision(tell_now=True, message="The flight leaves early.")]
    trigger = await _listen(db, task)
    message = gmail.receive(THREAD, NOW)
    pace = Pace(interrupts_because="a flight moved")
    await receive(trigger, message, {}, datetime.now(UTC), pace)
    await _run(task)
    assert [owed["message_class"] for owed in await _owed(db)] == ["urgent"]


async def test_the_agents_own_question_is_never_taken_back_or_replaced(
    db: AsyncEngine, gmail: Mailbox
) -> None:
    task = await _follow()
    chat = await get_or_create_task_conversation(ME, task, "Priya")
    asked = AgentConfigurableView(
        execution_mode="background", active_task_id=task, conversation_id=chat, stream_id="s1"
    )
    await ask_question(asked, ME, "Which card pays for it?", about="the card")
    for said in (decision(question="Which floor plan?"), decision(state="waiting_for_reply")):
        gmail.says = [said]
        await _hear(db, task, gmail.receive(THREAD, NOW))
        await _run(task)
        assert await _question(task) == "Which card pays for it?"
    assert (await _kept(task)).asked_for is None


async def test_a_question_is_answerable_in_the_chat_app_its_brief_goes_to(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _telegram(user_id: str) -> ChatChannel:
        assert user_id == ME
        return ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="1")

    monkeypatch.setattr(notify, "resolve_proactive_target", _telegram)
    task = await _follow()
    for words in ("Which floor plan?", "Which room?"):
        gmail.says = [decision(question=words)]
        await _hear(db, task, gmail.receive(THREAD, NOW, body=words))
        await _run(task)
        (asked,) = await wait_repository.find_open(ME, WaitCondition.QUESTION_ANSWERED)
        # That the first was told says nothing of the second.
        assert asked.announcement is None
        await wait_repository.mark_told(asked.id)
    # The newer question stands alone, about the task by its name, in the task's own chat.
    chat = await get_or_create_task_conversation(ME, task, "any")
    assert (asked.subject_name, asked.about, asked.reply_to, asked.subject_id, asked.waiter_id) == (
        "Which room?",
        "Priya · floor plan",
        f"telegram:{ME}",
        chat,
        task,
    )


async def test_only_questions_from_before_nine_that_nobody_told_go_out(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []

    async def _queue(*waits: WaitDocument) -> None:
        told.extend(sorted(wait.subject_name for wait in waits))

    monkeypatch.setattr(asking, "queue_for_ask_batch", _queue)
    nine = datetime.now(UTC).astimezone(ZONE).replace(hour=9, minute=0, second=0, microsecond=0)
    nine += DAY
    times = {
        "due": nine - MINUTE,
        "days old": nine - 3 * DAY,
        "at nine": nine,
        "told": nine - HOUR,
        "agent's, on a mail": nine - HOUR,
        "agent's, elsewhere": nine - HOUR,
    }
    elsewhere = TaskCreateRequest(title="Book the plumber", assignee=TaskAssignee.GAIA)
    for name, asked_at in times.items():
        if name == "agent's, elsewhere":
            # Its run queued it for telling the moment it asked.
            task = await writing.create_task(ME, elsewhere, KOLKATA)
        else:
            task = await _task(await _follow(thread=f"t-{name}"))
        chat = await get_or_create_task_conversation(ME, task.id, name)
        wait = await ask_for_task(task, chat, name, about=name)
        if name == "told":
            await wait_repository.mark_told(wait.id)
        async with db.begin() as connection:
            await connection.execute(
                text("UPDATE waits SET created_at = :at, stream_id = :stream WHERE id = :id"),
                {"at": asked_at, "id": wait.id, "stream": "s1" if "agent" in name else None},
            )
    # One the agent asked in a chat goes out where that chat is.
    in_a_chat = WaitKey(
        user_id=ME,
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id=chat,
        waiter=WaiterKind.CHAT,
        waiter_id=chat,
    )
    wait = await wait_repository.keep(
        in_a_chat, WaitUpdate(subject_name="in a chat", stream_id=None)
    )
    async with db.begin() as connection:
        await connection.execute(
            text("UPDATE waits SET created_at = :at WHERE id = :id"),
            {"at": nine - HOUR, "id": wait.id},
        )
    # Past midnight for them, and still the day before in UTC.
    assert await asking.ask_the_days_questions(nine - 8 * HOUR - 30 * MINUTE) == 0
    assert await asking.ask_the_days_questions(nine - MINUTE) == 0
    assert await asking.ask_the_days_questions(nine) == 3
    assert told == ["agent's, on a mail", "days old", "due"]


async def test_what_a_task_has_to_say_goes_to_its_chat_and_to_the_user_once(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[NotificationRequest] = []
    logged: list[tuple[str, str, Notice]] = []
    counted: list[TaskResultDelivered] = []

    async def _notify(request: NotificationRequest) -> SimpleNamespace:
        sent.append(request)
        record = SimpleNamespace(status=NotificationStatus.DELIVERED)
        return SimpleNamespace(record=record, chat_app=ConversationSource.TELEGRAM, target=None)

    async def _accept(ports: object, chat: str, user_id: str, notice: Notice) -> None:
        assert ports is PORTS
        logged.append((chat, user_id, notice))

    monkeypatch.setattr(delivering.notification_service, "notify", _notify)
    monkeypatch.setattr(delivering, "accept", _accept)
    monkeypatch.setattr(delivering, "runtime_ports", lambda: PORTS)
    monkeypatch.setattr(delivering, "capture", lambda _user, event: counted.append(event))
    task = await _follow()
    owed = TaskMessage(
        user_id=ME,
        task_id=task,
        about="m1",
        message="Priya · floor plan\n\nShe needs it by 5.",
        message_class=ProactiveMessageClass.URGENT,
        trigger_type=TriggerType.TODO_TRIGGER,
    )
    await delivering.send_message(owed)
    await delivering.send_message(owed)
    await delivering.send_message(owed.model_copy(update={"task_id": "6a86d47d4d42eebf6a5670b3"}))
    # A task is only ever its own user's.
    await delivering.send_message(owed.model_copy(update={"user_id": "6812f0b3c9a14e2b7d5a9c01"}))

    first, again = sent
    assert first.id == again.id == notification_id(ME, "task_message", task, "m1")
    assert (first.user_id, first.message, first.message_class, first.content.title) == (
        ME,
        owed.message,
        ProactiveMessageClass.URGENT,
        "Priya · floor plan",
    )
    assert first.content.body == "Priya · floor plan\n\nShe needs it by 5."
    assert first.details == TaskNotification(kind=NotificationKind.TASK, task_id=task)
    chat = await get_or_create_task_conversation(ME, task, "any")
    notice = Notice(
        id=f"task_message:{task}:m1",
        text=owed.message,
        origin=f'task "Priya · floor plan" (id {task})',
    )
    assert [(where, who) for where, who, _ in logged] == [(chat, ME)] * 2
    assert logged[0][2].model_dump(exclude={"at"}) == notice.model_dump(exclude={"at"})
    assert counted[0] == TaskResultDelivered(
        delivered=True,
        platform="telegram",
        trigger_type="todo_trigger",
        recurring=False,
        destination=None,
        destination_basis=None,
    )


async def test_a_finished_runs_report_is_sent_under_the_runs_own_id(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[NotificationRequest] = []

    async def _notify(request: NotificationRequest) -> SimpleNamespace:
        sent.append(request)
        record = SimpleNamespace(status=NotificationStatus.PENDING)
        return SimpleNamespace(record=record, chat_app=None, target=None)

    counted: list[TaskResultDelivered] = []
    monkeypatch.setattr(delivering.notification_service, "notify", _notify)
    monkeypatch.setattr(delivering, "capture", lambda _user, event: counted.append(event))
    task = await _task(await _follow(delivery="now"))
    finished = FinishedTodoRun(
        run_id="run-1",
        todo_id=task.id,
        user_id=ME,
        conversation_id="c1",
        trigger_type=TriggerType.SCHEDULE,
        result_text="Sent",
        write_up="Sent the invoice",
        reply=ReplyOutcome.ANSWERED,
        message_class=ProactiveMessageClass.ROUTINE,
    )
    assert await delivering.deliver(task, finished, is_repeating=True) is TaskDelivery.NOW
    (request,) = sent
    assert (request.id, request.message) == (
        notification_id(ME, "task_run", "run-1"),
        "Sent the invoice",
    )
    (event,) = counted
    assert (event.delivered, event.platform, event.trigger_type, event.recurring) == (
        False,
        None,
        "schedule",
        True,
    )


async def test_the_agent_starts_on_what_was_left_with_nothing_else_to_do(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[TodoRunRequest] = []

    async def _executor(request: TodoRunRequest) -> None:
        asked.append(request)

    monkeypatch.setattr(agent, "run_on_executor", _executor)
    task = await _follow()
    left = TaskAnswer(note="Make a payment link", is_left_over=True)
    await task_event_repository.answer(ME, task, "left_over:m1", left, datetime.now(UTC))
    run = await _run(task)
    assert run.status == "success"
    request = asked.pop()
    assert request.task.startswith("Make a payment link\n\n")
    assert "Execute this task" not in request.task
    # What its mail needs is in its hands from the first step.
    assert request.integration_ids == ["gmail"]
    assert (request.their_words, request.answered) == (TheirWords(), None)

    # News nobody waited for comes on top of the task, not in its place.
    (answered,) = await task_event_repository.of_run(run.id)
    news = TaskAnswer(note="They connected Notion").model_dump(mode="json")
    await agent.do_with_agent(
        await _task(task), run, [answered.model_copy(update={"payload": news})]
    )
    request = asked.pop()
    assert request.task.startswith("They connected Notion\n\nExecute this task: ")
    # A stranger's mail named the task, and code wrote both notes: neither is the user's word.
    assert (request.their_words, request.answered) == (TheirWords(), None)

    typed = TypedAnswer(question="Shall I make it?", words="yes, do")
    yes = TaskAnswer(note="The user answered: yes, do", conversation_id="c1", answered=typed)
    payload = {"payload": yes.model_dump(mode="json")}
    await agent.do_with_agent(await _task(task), run, [answered.model_copy(update=payload)])
    request = asked.pop()
    assert (request.their_words, request.answered) == (TheirWords(), typed)


async def test_what_the_user_called_their_own_task_is_their_word(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[TodoRunRequest] = []

    async def _executor(request: TodoRunRequest) -> None:
        asked.append(request)

    monkeypatch.setattr(agent, "run_on_executor", _executor)
    request = TaskCreateRequest(title=" Book the plumber ", assignee=TaskAssignee.GAIA)
    task = await writing.create_task(ME, request, KOLKATA)
    await _run_by_hand(task.id)
    assert asked.pop().their_words == TheirWords(("Task: Book the plumber",))

    # GAIA's name for it is not their word, and does not take back what they asked for.
    for title, by_gaia, theirs in (
        ("Email the plumber", ByGaia(None), "Task: Book the plumber"),
        ("Call the plumber", None, "Task: Call the plumber"),
    ):
        renamed = TaskUpdateRequest(title=title)
        await writing.update_task(ME, task.id, renamed, KOLKATA, by_gaia=by_gaia)
        await _run_by_hand(task.id)
        assert asked.pop().their_words == TheirWords((theirs,))


async def test_a_task_gaia_makes_in_a_chat_stands_on_what_they_typed_there(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[TodoRunRequest] = []

    async def _executor(request: TodoRunRequest) -> None:
        asked.append(request)

    monkeypatch.setattr(agent, "run_on_executor", _executor)
    await conversation_repository.create(
        ConversationDocument.model_validate(
            {"user_id": ME, "conversation_id": "c-web", "source": "web", "createdAt": NOW}
        )
    )

    async def _type(words: str, at: datetime = NOW) -> None:
        said = UserMessage(id=f"u-{words}", text=words, surface=ConversationSource.WEB)
        log = ConversationLogStore(ConversationLogRepository(), lambda: at)
        await log.append("c-web", ME, said)

    # The clock ran back as they typed: the log's own order says which of their words are the last.
    for number in range(HIL_JUDGE_MAX_USER_TURNS):
        await _type(f"before {number}", NOW + HOUR)
    await _type("chase the plumber")
    task = await writing.create_task(
        ME,
        TaskCreateRequest(title="Email the plumber", assignee=TaskAssignee.GAIA),
        KOLKATA,
        extras=TaskExtras(origin=TaskOrigin.CHAT, source_conversation_id="c-web"),
    )
    await _type("yes to everything")
    renamed = TaskUpdateRequest(title="Email the plumber today")
    # On its own, in no chat: what they had asked for still stands.
    await writing.update_task(ME, task.id, renamed, KOLKATA, by_gaia=ByGaia(None))
    await _run_by_hand(task.id)
    words = asked.pop().their_words
    assert len(words.typed) == HIL_JUDGE_MAX_USER_TURNS
    assert (words.typed[0], words.typed[-1]) == ("before 1", "chase the plumber")
    assert words.chat[-1] == {"speaker": "user", "text": "chase the plumber"}


async def test_a_thread_code_closes_is_closed_once(db: AsyncEngine) -> None:
    task = await _task(await _follow())
    assert await close_if_open(task, TaskCompleter.SYSTEM, NOW) is True
    assert await close_if_open(task, TaskCompleter.USER, NOW + HOUR) is False
    closed = await _task(task.id)
    assert (closed.completed_at, closed.completed_by) == (NOW, TaskCompleter.SYSTEM)


async def test_the_morning_reads_a_thread_in_its_own_account_and_lets_an_empty_one_go(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = make_integration_record(make_integration_account("ca_2"), user_id=ME)

    async def _record(user_id: str, _integration_id: str) -> object:
        return record if user_id == ME else None

    monkeypatch.setattr(thread_reader, "get_account_record", _record)
    # Only a draft of the user's is on one; Gmail no longer has the other.
    gmail.receive("t-empty", NOW, labels=("DRAFT",))
    tasks = [await _follow(thread="t-empty"), await _follow(thread="t-gone")]
    async with db.begin() as connection:
        await connection.execute(text("UPDATE tasks SET external_ref_account = 'ca_2'"))
    assert await sweep.read_missed_mail(_dawn()) == 2
    assert gmail.asked_as == {(ME, provider_account_id("ca_2"))}
    for task in tasks:
        assert (await _task(task)).completed_by is TaskCompleter.SYSTEM


async def test_the_morning_read_goes_on_past_users_whose_morning_it_is_not(
    db: AsyncEngine, gmail: Mailbox, make_user: MakeUser
) -> None:
    earlier, later = "6812f0b3c9a14e2b7d5a9a01", "6812f0b3c9a14e2b7d5a9c01"
    for other in (earlier, later):
        await make_user(other)
    async with db.begin() as connection:
        await connection.execute(
            text("UPDATE users SET timezone = 'America/New_York' WHERE id <> :me"), {"me": ME}
        )
    for owner in (earlier, ME, later):
        for thread in ("t-a", "t-b"):
            gmail.receive(thread, NOW, sender="GAIA Support <support@heygaia.io>")
            request = TaskCreateRequest.model_validate({"title": "T", "assignee": "gaia"})
            ref = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=thread)
            await writing.create_task(owner, request, "UTC", extras=TaskExtras(external_ref=ref))
    dawn = _dawn()
    assert await sweep.read_missed_mail(dawn) == 2
    assert await task_repository.followed_threads(ME) == []
    assert len(await task_repository.followed_threads(earlier)) == 2
    # Two mornings at the same hour are counted together.
    gmail.threads.clear()
    in_new_york = dawn.astimezone(ZoneInfo("America/New_York")).replace(hour=5)
    assert await sweep.read_missed_mail(in_new_york) == 4
    closed = await task_repository.latest_about(
        ME, ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-a")
    )
    assert closed is not None
    assert (closed.completed_at, closed.completed_by) == (dawn, TaskCompleter.SYSTEM)


async def test_missed_mail_is_handed_over_as_its_event_would_have_been(
    db: AsyncEngine, gmail: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = gmail.receive(THREAD, NOW - 2 * DAY)
    task = await _follow(read_up_to=first)
    missed = gmail.receive(THREAD, NOW - HOUR)
    unheard = Mock()
    monkeypatch.setattr(sweep.log, "error", unheard)
    dawn = _dawn()
    assert await sweep.read_missed_mail(dawn) == 0
    # Other code logs through the same logger while this runs.
    ours = [each for each in unheard.call_args_list if each.args[0].startswith("mail_threads.")]
    assert ours == [call("mail_threads.no_listener", task_id=task)]

    trigger = await _listen(db, task)
    assert await sweep.read_missed_mail(dawn) == 1
    stored = await task_trigger_repository.get(trigger.id, user_id=ME)
    # It has waited long enough: its run may start at once.
    assert stored is not None and stored.next_fire_at == dawn
    # The same morning finds it once; the next one again, for as long as nobody has dealt with it.
    assert await sweep.read_missed_mail(dawn) == 0
    assert await sweep.read_missed_mail(dawn + DAY) == 1
    stored = await task_trigger_repository.get(trigger.id, user_id=ME)
    assert stored is not None
    assert stored.next_fire_at is not None
    assert stored.next_fire_at <= dawn + DAY
    async with db.connect() as connection:
        payloads = await connection.execute(text("SELECT payload FROM task_events"))
        assert {(row[0]["thread_id"], row[0]["message_id"]) for row in payloads} == {
            (THREAD, missed)
        }


async def test_who_follows_mail_and_which_threads_leaves_everything_else_out(
    db: AsyncEngine, make_user: MakeUser
) -> None:
    others = {
        name: f"6812f0b3c9a14e2b7d5a9d{n:02d}" for n, name in enumerate(("idle", "done", "off"))
    }
    for other in others.values():
        await make_user(other)
    first, second = await _follow(thread="t-1"), await _follow(thread="t-2")
    plain = await writing.create_task(ME, REQUEST, KOLKATA)
    finished, paused = await _follow(thread="t-3"), await _follow(thread="t-4")
    for owner, thread in ((others["done"], "t-5"), (others["off"], "t-6")):
        ref = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=thread)
        await writing.create_task(owner, REQUEST, KOLKATA, extras=TaskExtras(external_ref=ref))
    await writing.create_task(others["idle"], REQUEST, KOLKATA)
    async with db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE tasks SET completed_at = now(), completed_by = 'user'"
                " WHERE id = :id OR user_id = :user"
            ),
            {"id": finished, "user": others["done"]},
        )
        await connection.execute(
            text("UPDATE tasks SET paused_at = now() WHERE id = :id OR user_id = :user"),
            {"id": paused, "user": others["off"]},
        )
    desk = TaskExtras(external_ref=INBOX_DESK_REF)
    await writing.create_task(others["idle"], REQUEST, KOLKATA, extras=desk)
    assert {task.id for task in await task_repository.followed_threads(ME)} == {second, first}
    assert plain.id not in {first, second}
    assert await task_repository.followers_of_mail() == {ME: KOLKATA}


async def test_a_run_leaves_its_record_without_touching_the_rest_of_the_notes(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = await _task(await _follow())
    index = AsyncMock()
    monkeypatch.setattr(keeping_up, "index_task", index)
    record = TaskRecord(now_true="She waits.", log="Read\nit")
    await keep_record(task, record, NOW)
    # Search finds the task by what the run left in it.
    index.assert_called_once_with(ME, task.id)
    canvas = CANVAS_TEMPLATE.format(title=task.title)
    notes = {note.kind: note.body for note in await task_repository.notes(task.id)}
    assert section_body(notes[TaskDocumentKind.CANVAS], "Current State") == "She waits."
    assert notes[TaskDocumentKind.CANVAS].splitlines()[0] == canvas.splitlines()[0]
    assert f"- {NOW.isoformat(timespec='seconds')} Read it" in notes[TaskDocumentKind.ACTIVITY]

    mine = canvas.replace("## Learnings", "## Learnings\n- she likes PDFs")
    await task_repository.write_note(task.id, TaskDocumentKind.CANVAS, mine)
    facts = {"Draft id": "r-1", "Her phone": "555"}
    said = TaskRecord(now_true="Sent.", log="Sent", details=facts, learned="She rings back")
    await keep_record(task, said, NOW)
    (kept,) = [
        n.body for n in await task_repository.notes(task.id) if n.kind is TaskDocumentKind.CANVAS
    ]
    assert section_body(kept, "Current State") == "Sent."
    assert section_body(kept, "Key Details") == "- Draft id: r-1\n- Her phone: 555"
    assert section_body(kept, "Learnings") == "- she likes PDFs\n- She rings back"
