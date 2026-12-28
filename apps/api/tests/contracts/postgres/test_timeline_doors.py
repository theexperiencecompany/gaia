"""Work that has no row of its own, on real Postgres: every way a job, a chat, a tool call or a schedule can go wrong is told.

Jobs run through the real envelope, so what is proven is what a registered job gets for free.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from arq import Retry
import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.chat import ConversationSource
from app.constants.delivery_alerts import DeliveryFailureKind
from app.constants.notifications import NotificationChannel
from app.constants.outbox import OutboxEffect
from app.constants.timeline import TIMELINE_SWEEP_GRACE, Kind, Result, Who, Why
from app.core.websocket_manager import websocket_manager
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.reminders import reminder_repository
from app.db.repositories.timeline_entries import TimelineFilter, timeline_entries_repository
from app.db.tables.productivity import ReminderRow
from app.db.timeline_context import caused_by, current_cause
from app.models.conversation_log_models import (
    Notice,
    Reply,
    ReplySettled,
    UserMessage,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
    work_entry_id,
)
from app.models.email_models import EmailMessage
from app.models.execute_models import DispatchError, DispatchErrorKind
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationType,
)
from app.models.outbox_models import InboxDeskProvision, OutboundEmail, Owed
from app.models.reminder_models import ReminderDocument, StaticReminderPayload
from app.models.timeline_models import Attempt, Outcome, TimelineEntry, done, nothing
from app.schemas.delivery_failures import DeliveryFailure
from app.services.conversation.log_store import ConversationLogStore
from app.services.notification.orchestrator import NotificationOrchestrator
from app.services.outbox.drain import drain_outbox
from app.services.outbox.effects import EFFECTS, Effect
from app.services.outbox.errors import EffectGivenUpError
from app.services.timeline.chat import log_key, record_delivered, record_undelivered
from app.services.timeline.job import NoProof, Work
from app.services.timeline.sweep import fold_unmatched_events, sweep_timeline
from app.services.timeline.tools import record_failed_call, record_refused_call
from app.workers.queue import TIMELINE_CAUSE_KWARG
from app.workers.task_envelope import arq_task
from shared.py.conversation_wire import FailureReason, ReplyOutcome

USER = "6812f0b3c9a14e2b7d5a9e01"
OTHER = "6812f0b3c9a14e2b7d5a9e02"
REMINDER = "66f000000000000000000001"
ENQUEUED = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
ALL = TimelineFilter(since=datetime(2020, 1, 1, tzinfo=UTC))

Job = Callable[[object, str], Coroutine[object, object, Outcome]]


@pytest.fixture(autouse=True)
async def _people(make_user: MakeUser) -> None:
    await make_user(USER)
    await make_user(OTHER)


async def _told(what: str, user_id: str = USER) -> list[TimelineEntry]:
    entries = await timeline_entries_repository.list_asked(user_id, ALL, limit=100)
    return [entry for entry in reversed(entries) if entry.what == what]


def _ctx(job_try: int = 1, *, job_id: str = "job-1") -> dict[str, object]:
    due = ENQUEUED + timedelta(minutes=5)
    return {
        "job_id": job_id,
        "job_try": job_try,
        "enqueue_time": ENQUEUED,
        "score": int(due.timestamp() * 1000),
    }


def _job(body: Job, *, proof: tuple[Kind, ...] | NoProof = NoProof("a test"), limit: float = 60):
    return arq_task(body, timeline=Work(Kind.INBOX_SCANNED, proof=proof), timeout_seconds=limit)


async def _says(_ctx: object, user_id: str) -> Outcome:
    return done(pages=2)


class TestJobs:
    async def test_a_job_that_worked_says_when_it_was_due_what_caused_it_and_what_it_did(
        self,
    ) -> None:
        await _job(_says)(_ctx(), USER, **{TIMELINE_CAUSE_KWARG: "log:m1"})
        (entry,) = await _told(Kind.INBOX_SCANNED)
        assert (entry.result, entry.cause, entry.tries) == (Result.DONE, "log:m1", 1)
        assert entry.due_at == ENQUEUED + timedelta(minutes=5)
        assert entry.details == {"about": {"pages": 2}}
        assert entry.ended_at is not None

    @pytest.mark.parametrize(
        ("error", "why", "code"),
        [
            (TimeoutError("slow"), Why.TIMED_OUT, None),
            (ConnectionError("gone"), Why.SERVICE_DOWN, None),
            (KeyError("nope"), Why.OUR_ERROR, None),
            (
                httpx.HTTPStatusError(
                    "Client error '401 Unauthorized'",
                    request=httpx.Request("GET", "https://x.test"),
                    response=httpx.Response(401),
                ),
                Why.SIGN_IN_EXPIRED,
                "401",
            ),
        ],
    )
    async def test_a_job_that_raised_says_why_in_the_errors_own_words(
        self, error: Exception, why: Why, code: str | None
    ) -> None:
        async def breaks(_ctx: object, user_id: str) -> Outcome:
            raise error

        with pytest.raises(type(error)):
            await _job(breaks)(_ctx(), USER)
        (entry,) = await _told(Kind.INBOX_SCANNED)
        assert (entry.result, entry.why, entry.details.get("code")) == (Result.FAILED, why, code)
        assert type(error).__name__ in str(entry.details["message"])

    async def test_a_secret_in_an_error_never_reaches_the_timeline(self) -> None:
        async def leaks(_ctx: object, user_id: str) -> Outcome:
            raise RuntimeError(
                "GET /x?api_key=sk_live_abcdef failed, Bearer eyJhbGciOi.payload.sig"
            )

        with pytest.raises(RuntimeError):
            await _job(leaks)(_ctx(), USER)
        (entry,) = await _told(Kind.INBOX_SCANNED)
        said = str(entry.details["message"])
        assert "sk_live" not in said
        assert "eyJhbGciOi" not in said
        assert "GET /x" in said

    async def test_a_job_past_its_limit_timed_out(self) -> None:
        async def hangs(_ctx: object, user_id: str) -> Outcome:
            await asyncio.Event().wait()
            return done()

        with pytest.raises(TimeoutError):
            await _job(hangs, limit=0.01)(_ctx(), USER)
        (entry,) = await _told(Kind.INBOX_SCANNED)
        assert (entry.result, entry.why) == (Result.FAILED, Why.TIMED_OUT)

    async def test_a_retried_job_is_one_entry_open_between_tries(self) -> None:
        tries = iter((1, 2))

        async def flaky(_ctx: object, user_id: str) -> Outcome:
            if next(tries) == 1:
                raise Retry(defer=30) from ConnectionError("fax line busy")
            return done()

        with pytest.raises(Retry):
            await _job(flaky)(_ctx(1), USER)
        (between,) = await _told(Kind.INBOX_SCANNED)
        assert between.result is Result.OPEN
        assert "fax line busy" in str(between.details["message"])

        await _job(flaky)(_ctx(2), USER)
        (after,) = await _told(Kind.INBOX_SCANNED)
        assert (after.id, after.result, after.tries) == (between.id, Result.DONE, 2)

    async def test_one_job_id_used_for_two_runs_is_two_entries(self) -> None:
        await _job(_says)(_ctx(), USER)
        await _job(_says)({**_ctx(), "enqueue_time": ENQUEUED + timedelta(days=1)}, USER)
        assert len(await _told(Kind.INBOX_SCANNED)) == 2

    async def test_a_worker_killed_mid_job_leaves_it_open_and_the_sweep_calls_it_dead(self) -> None:
        async def killed(_ctx: object, user_id: str) -> Outcome:
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await _job(killed, limit=1)(_ctx(), USER)
        (open_entry,) = await _told(Kind.INBOX_SCANNED)
        assert open_entry.result is Result.OPEN

        assert await sweep_timeline() == (0, 0), "it still has time"
        await _age_open_entries()
        assert await sweep_timeline() == (1, 0)
        (dead,) = await _told(Kind.INBOX_SCANNED)
        assert (dead.result, dead.why) == (Result.DIED, Why.LOST)

        await _job(_says)(_ctx(2), USER)
        (healed,) = await _told(Kind.INBOX_SCANNED)
        assert (healed.id, healed.result) == (dead.id, Result.DONE), "the next worker finished it"

    async def test_a_success_nothing_shows_is_unconfirmed(self) -> None:
        await _job(_says, proof=(Kind.MESSAGE_SENT,))(_ctx(), USER)
        (entry,) = await _told(Kind.INBOX_SCANNED)
        assert entry.result is Result.UNCONFIRMED
        assert Kind.MESSAGE_SENT in str(entry.details["message"])

    async def test_a_success_its_proof_followed_is_done(self) -> None:
        async def sends(_ctx: object, user_id: str) -> Outcome:
            sent = Attempt(Kind.MESSAGE_SENT, "message.sent:1", Who.GAIA, cause=current_cause())
            await timeline_entries_repository.tell(user_id, sent, done())
            return done()

        await _job(sends, proof=(Kind.MESSAGE_SENT,))(_ctx(), USER)
        (entry,) = await _told(Kind.INBOX_SCANNED)
        assert entry.result is Result.DONE

    async def test_what_a_job_changes_is_caused_by_it(self) -> None:
        async def reminds(_ctx: object, user_id: str) -> Outcome:
            await _remind(user_id)
            return done()

        await _job(reminds)(_ctx(), USER)
        (job,) = await _told(Kind.INBOX_SCANNED)
        (made,) = await _told("reminder.created")
        assert made.cause == job.key

    async def test_a_job_about_a_thing_finds_its_owner_and_its_name(self) -> None:
        await _remind(USER)

        async def fires(_ctx: object, reminder_id: str) -> Outcome:
            return nothing(Why.ALREADY_HANDLED)

        job = arq_task(fires, timeline=Work(Kind.REMINDER_SENT, NoProof("a test"), on=ReminderRow))
        await job(_ctx(), REMINDER)
        (entry,) = await _told(Kind.REMINDER_SENT)
        assert (entry.user_id, entry.on_id, entry.on_name) == (USER, REMINDER, "Pay rent")
        assert (entry.result, entry.why) == (Result.NOTHING, Why.ALREADY_HANDLED)

    async def test_a_job_for_a_user_who_is_gone_still_runs(self) -> None:
        ran: list[str] = []

        async def runs(_ctx: object, user_id: str) -> Outcome:
            ran.append(user_id)
            return done()

        await _job(runs)(_ctx(), "6812f0b3c9a14e2b7d5a9eff")
        assert ran


class TestOutboxEffects:
    """An effect that declares Work is told like a job, whatever its handler does."""

    @pytest.fixture
    def effect(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        """Return the handler of an effect declared as work, for the test to script."""
        handler = AsyncMock(return_value=done(sent=1))
        declared = Effect(handler, Work(Kind.HELLO_SENT, NoProof("a test")))
        monkeypatch.setitem(EFFECTS, OutboxEffect.INBOX_DESK_PROVISION, declared)
        return handler

    async def _owe(self) -> None:
        owed = Owed(payload=InboxDeskProvision(user_id=USER), key="k1")
        with caused_by("log:m1"):
            await outbox_repository.add([owed], user_id=USER)

    async def test_it_is_told_with_what_owed_it_and_what_it_said(self, effect: AsyncMock) -> None:
        await self._owe()
        await drain_outbox()
        (entry,) = await _told(Kind.HELLO_SENT)
        assert (entry.result, entry.cause, entry.details) == (
            Result.DONE,
            "log:m1",
            {"about": {"sent": 1}},
        )

    async def test_a_failure_stays_open_until_the_outbox_gives_up(self, effect: AsyncMock) -> None:
        effect.side_effect = ConnectionError("line busy")
        await self._owe()
        await drain_outbox()
        (waiting,) = await _told(Kind.HELLO_SENT)
        assert waiting.result is Result.OPEN
        assert "line busy" in str(waiting.details["message"])

        effect.side_effect = EffectGivenUpError("no such chat")
        async with (await _engine()).begin() as connection:
            await connection.execute(text("UPDATE outbox SET run_after = now() - interval '1s'"))
        await drain_outbox()
        (ended,) = await _told(Kind.HELLO_SENT)
        assert (ended.id, ended.result, ended.tries) == (waiting.id, Result.FAILED, 2)

    async def test_an_email_is_told_by_its_row_alone(self) -> None:
        message = EmailMessage(
            sender="g@x.test", to=["u@x.test"], subject="Hi", html="<p>x</p>", idempotency_key="k"
        )
        with caused_by("log:m1"):
            await outbox_repository.add(
                [Owed(payload=OutboundEmail(message=message), key="k")], user_id=USER
            )
        (email,) = await _told(Kind.EMAIL_SENT)
        assert (email.result, email.on_name, email.cause) == (Result.OPEN, "Hi", "log:m1")


async def _remind(user_id: str) -> None:
    await reminder_repository.create(
        ReminderDocument(
            id=REMINDER,
            user_id=user_id,
            scheduled_at=datetime(2030, 1, 1, tzinfo=UTC),
            payload=StaticReminderPayload(title="Pay rent", body="It is due"),
        )
    )


async def _age_open_entries() -> None:
    from_now = TIMELINE_SWEEP_GRACE + timedelta(minutes=2)
    engine = await _engine()
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE timeline_entries SET ends_by = ends_by - CAST(:by AS interval)"),
            {"by": from_now},
        )


async def _engine() -> AsyncEngine:
    from app.db.postgresql import get_postgresql_engine

    return await get_postgresql_engine()


CHAT = "c-timeline"


@pytest.fixture
async def chat() -> ConversationLogStore:
    """Return the real log over a WhatsApp chat of USER's."""
    engine = await _engine()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO conversations (conversation_id, user_id, source)"
                " VALUES (:id, :user, 'whatsapp')"
            ),
            {"id": CHAT, "user": USER},
        )
    await bot_session_repository.claim_session(
        session_key="whatsapp:1555",
        platform="whatsapp",
        platform_user_id="1555",
        channel_id=None,
        candidate_conversation_id=CHAT,
    )
    return ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))


def _message(entry_id: str) -> UserMessage:
    return UserMessage(id=entry_id, text="hi", surface=ConversationSource.WHATSAPP)


async def _answer(
    chat: ConversationLogStore,
    asked: str,
    outcome: ReplyOutcome = ReplyOutcome.ANSWERED,
    failure: FailureReason | None = None,
) -> int:
    await chat.append(CHAT, USER, Reply(id=f"r-{asked}", reply_id=f"r-{asked}", attempt_id="a"))
    settled = await chat.append(
        CHAT,
        USER,
        ReplySettled(
            id=f"s-{asked}",
            reply_id=f"r-{asked}",
            outcome=outcome,
            answers=(asked,),
            through=1,
            quote_target=None,
            failure=failure,
        ),
    )
    return settled.logged.seq


class TestChats:
    async def test_a_message_is_open_until_it_is_answered_and_sent_until_the_app_shows_it(
        self, chat: ConversationLogStore
    ) -> None:
        await chat.append(CHAT, USER, _message("m1"))
        (asked,) = await _told(Kind.MESSAGE_ANSWERED)
        assert (asked.result, asked.who, asked.on_name) == (Result.OPEN, Who.USER, "whatsapp")

        seq = await _answer(chat, "m1")
        (answered,) = await _told(Kind.MESSAGE_ANSWERED)
        (sent,) = await _told(Kind.MESSAGE_SENT)
        assert (answered.result, sent.result) == (Result.DONE, Result.OPEN)
        assert sent.cause == log_key("m1")

        await record_delivered(CHAT, seq - 1)
        assert (await _told(Kind.MESSAGE_SENT))[0].result is Result.OPEN
        await record_delivered(CHAT, seq)
        assert (await _told(Kind.MESSAGE_SENT))[0].result is Result.DONE

    async def test_a_reply_on_gaias_own_screen_is_told_only_when_a_job_waits_on_it(
        self, chat: ConversationLogStore, pg_engine: AsyncEngine
    ) -> None:
        async with pg_engine.begin() as connection:
            await connection.execute(text("UPDATE conversations SET source = 'web'"))
        await chat.append(CHAT, USER, _message("m1"))
        await _answer(chat, "m1")
        assert await _told(Kind.MESSAGE_SENT) == []
        assert (await _told(Kind.MESSAGE_ANSWERED))[0].result is Result.DONE

        await chat.append(CHAT, USER, _message("m2"))
        with caused_by("result.told:job"):
            await _answer(chat, "m2")
        (sent,) = await _told(Kind.MESSAGE_SENT)
        assert (sent.result, sent.cause) == (Result.DONE, "result.told:job")

    async def test_a_reply_that_failed_says_so(self, chat: ConversationLogStore) -> None:
        await chat.append(CHAT, USER, _message("m1"))
        await _answer(chat, "m1", ReplyOutcome.FAILED, FailureReason.MODEL_ERROR)
        (answered,) = await _told(Kind.MESSAGE_ANSWERED)
        assert (answered.result, answered.why) == (Result.FAILED, Why.MODEL_FAILED)
        assert await _told(Kind.MESSAGE_SENT) == []

    async def test_a_message_the_app_refuses_after_taking_it_is_failed_with_the_apps_words(
        self, chat: ConversationLogStore
    ) -> None:
        notice = await chat.append(CHAT, USER, Notice(id="n1", text="Your brief", origin="brief"))
        await record_delivered(CHAT, notice.logged.seq)
        await record_undelivered(
            DeliveryFailure(
                platform=ConversationSource.WHATSAPP,
                kind=DeliveryFailureKind.PLATFORM_REJECTED,
                reason="destination_blocked",
                error_code="130497",
                error_message="Business account is restricted from messaging users in this country.",
                destination_id="1555",
                reporter="whatsapp-bot",
            )
        )
        (sent,) = await _told(Kind.MESSAGE_SENT)
        assert (sent.result, sent.why) == (Result.FAILED, Why.SERVICE_REJECTED)
        assert sent.details["code"] == "130497"
        assert "restricted" in str(sent.details["message"])

    async def test_a_direct_chat_kept_under_the_users_own_id_is_failed_too_and_a_group_is_not(
        self, chat: ConversationLogStore, pg_engine: AsyncEngine
    ) -> None:
        await chat.append(CHAT, USER, Notice(id="n1", text="Your brief", origin="brief"))
        refused_there = DeliveryFailure(
            platform=ConversationSource.WHATSAPP,
            kind=DeliveryFailureKind.PLATFORM_REJECTED,
            reason="destination_blocked",
            destination_id="1555",
            reporter="whatsapp-bot",
        )
        for channel, result in (("team", Result.OPEN), ("1555", Result.FAILED)):
            async with pg_engine.begin() as connection:
                await connection.execute(
                    text("UPDATE bot_sessions SET channel_id = :channel"), {"channel": channel}
                )
            await record_undelivered(refused_there)
            (sent,) = await _told(Kind.MESSAGE_SENT)
            assert sent.result is result

    async def test_background_work_is_caused_by_the_message_that_asked_for_it(
        self, chat: ConversationLogStore
    ) -> None:
        await chat.append(CHAT, USER, _message("m1"))
        await chat.append(
            CHAT,
            USER,
            WorkStarted(id=work_entry_id("t1"), task_id="t1", cause_through=1, answers=("m1",)),
        )
        (ran,) = await _told(Kind.WORK_RAN)
        assert (ran.result, ran.cause) == (Result.OPEN, log_key("m1"))

        await chat.append(
            CHAT,
            USER,
            WorkFinished(id="f1", task_id="t1", outcome=WorkOutcome.FAILED, report="Gmail said no"),
        )
        (ended,) = await _told(Kind.WORK_RAN)
        assert (ended.result, ended.details["message"]) == (Result.FAILED, "Gmail said no")


class TestToolCalls:
    @pytest.mark.parametrize(
        ("said", "why", "code"),
        [
            ("Error: HTTP 403 insufficient scope", Why.NOT_ALLOWED, "403"),
            ("invalid_grant: Token has been expired or revoked", Why.SIGN_IN_EXPIRED, None),
            ("Rate limit exceeded", Why.LIMIT_REACHED, None),
            ("the moon is in the wrong place", Why.UNKNOWN, None),
        ],
    )
    async def test_a_failed_call_keeps_the_services_words(
        self, said: str, why: Why, code: str | None
    ) -> None:
        with caused_by("log:m1"):
            await record_failed_call(USER, "GMAIL_SEND_EMAIL", said)
        (entry,) = await _told(Kind.TOOL_CALLED)
        assert (entry.why, entry.details.get("code"), entry.cause) == (why, code, "log:m1")
        assert entry.details["message"] == said

    @pytest.mark.parametrize("kind", DispatchErrorKind)
    async def test_every_way_a_call_is_turned_down_is_told(self, kind: DispatchErrorKind) -> None:
        await record_refused_call(USER, "T", DispatchError(kind=kind, detail="no", hint=""))
        (entry,) = await _told(Kind.TOOL_CALLED)
        assert entry.result in {Result.REFUSED, Result.UNCONFIRMED}
        assert entry.why is not None


class TestTheSweep:
    async def test_a_reminder_nobody_queued_is_missed_once(self) -> None:
        await _remind(USER)
        engine = await _engine()
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE reminders SET scheduled_at = now() - interval '1 hour'")
            )
        assert await sweep_timeline() == (0, 1)
        assert await sweep_timeline() == (0, 0)
        (missed,) = await _told(Kind.REMINDER_SENT)
        assert (missed.result, missed.why, missed.on_name) == (
            Result.MISSED,
            Why.NEVER_QUEUED,
            "Pay rent",
        )

    async def test_work_waiting_on_a_question_is_not_dead(self) -> None:
        soon = datetime.now(UTC) + timedelta(seconds=1)
        await timeline_entries_repository.start(
            USER, Attempt(Kind.WORKFLOW_RAN, "workflow.ran:1", Who.SCHEDULE, ends_by=soon)
        )
        await timeline_entries_repository.start(
            USER, Attempt(Kind.APPROVAL_ASKED, "approval.asked:1", Who.GAIA, cause="workflow.ran:1")
        )
        await _age_open_entries()
        assert await sweep_timeline() == (0, 0)

    async def test_old_events_that_matched_nothing_become_one_count_a_day(self) -> None:
        for number in range(5):
            event = Attempt(Kind.EVENT_RECEIVED, f"event:{number}", Who.APP, on_name="new_email")
            await timeline_entries_repository.tell(USER, event, nothing(Why.NO_MATCH))
        await timeline_entries_repository.tell(
            USER, Attempt(Kind.EVENT_RECEIVED, "event:kept", Who.APP), done(workflows=1)
        )
        engine = await _engine()
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE timeline_entries SET at = date_trunc('day', now()) - interval '3 days'"
                )
            )
        assert await fold_unmatched_events() == 5
        assert await fold_unmatched_events() == 0
        folded, kept = sorted(await _told(Kind.EVENT_RECEIVED), key=lambda entry: entry.result)[
            ::-1
        ]
        assert (folded.details, kept.result) == ({"folded": 5}, Result.DONE)
        events = ALL.model_copy(update={"what": ("event.*",)})
        counts = await timeline_entries_repository.count_asked(USER, events)
        assert [(count.result, count.count) for count in counts] == [
            (Result.NOTHING, 5),
            (Result.DONE, 1),
        ]


class TestPrivacy:
    async def test_two_users_never_see_each_other_even_with_the_same_key(self) -> None:
        for user_id in (USER, OTHER):
            attempt = Attempt(Kind.INBOX_SCANNED, "same-key", Who.GAIA, on_name=user_id)
            await timeline_entries_repository.start(user_id, attempt)
        await timeline_entries_repository.end(USER, "same-key", done())

        (mine,), (theirs,) = await _told(Kind.INBOX_SCANNED), await _told(Kind.INBOX_SCANNED, OTHER)
        assert (mine.result, theirs.result) == (Result.DONE, Result.OPEN)
        assert await timeline_entries_repository.get_entry(USER, theirs.id) is None
        found = await timeline_entries_repository.get_by_key(OTHER, "same-key")
        assert found is not None
        assert found.user_id == OTHER
        assert await timeline_entries_repository.list_caused(USER, "same-key", limit=10) == []


async def test_a_notification_asked_for_twice_says_why_the_second_was_silent() -> None:
    request = NotificationRequest(
        id="notif-twice",
        user_id=USER,
        source=NotificationSourceEnum.AI_TODO_ADDED,
        type=NotificationType.INFO,
        channels=[ChannelConfig(channel_type=NotificationChannel.INAPP)],
        content=NotificationContent(title="Rent is due", body="Today"),
    )
    orchestrator = NotificationOrchestrator(email_renderers={})
    with patch.object(websocket_manager, "broadcast_to_user", AsyncMock()) as shown:
        await orchestrator.notify(request)
        assert [entry.why for entry in await _told(Kind.NOTIFICATION_SENT)].count(
            Why.DUPLICATE
        ) == 0
        await orchestrator.notify(request)
    assert shown.await_count == 1
    [repeat] = [e for e in await _told(Kind.NOTIFICATION_SENT) if e.why is Why.DUPLICATE]
    assert (repeat.result, repeat.on_id) == (Result.NOTHING, "notif-twice")
