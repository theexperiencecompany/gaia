"""What a finished tracked todo run's write-up sends, and the note its write-up is written under.

The run through the step runs end to end in tests/integration/real/test_conversation_runtime_real.py.
"""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import time_machine

from app.agents.core.background import todo_run_delivery as trd
from app.agents.core.background.todo_run_delivery import (
    FinishedTodoRun,
    finish_todo_run,
    hand_unfinished_run_to_job,
    write_up_note,
)
from app.agents.prompts.comms_prompts import tracked_todo_delivery_note
from app.config.settings import settings
from app.constants import todos as todo_constants
from app.constants.briefing import DAILY_BRIEFING_WORKFLOW_KEY, BriefItemSource
from app.constants.log_tags import LogTag
from app.constants.notifications import NotificationChannel, NotificationKind, ProactiveMessageClass
from app.constants.todos import TodoRunDeliveryOutcome
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.errors import RepositoryError
from app.db.repositories.pending_brief_items import pending_brief_items_repository
from app.db.repositories.workflows import workflow_repository
from app.models import todo_models
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import TodoRun
from app.models.notification.details_models import TodoNotification
from app.models.notification.notification_models import (
    ChannelDeliveryStatus,
    NotificationRecord,
    NotificationRequest,
    NotificationStatus,
    NotificationType,
    notification_id,
)
from app.models.short_link_models import RecordTarget, ShortLink, ShortLinkTargetType
from app.models.todo_models import TodoDocument
from app.models.user_models import AuthenticatedUser
from app.models.workflow_models import TriggerType
from app.services.delivery.chat_channel import ChatChannel, InApp, ProactiveTarget
from app.services.links.placeholders import link_placeholder
from app.services.notification.orchestrator import Notified
from app.services.notification_service import notification_service
from app.services.todo_activity import activity_facts, run_finished_marker
from app.services.tracked_todo_service import CANVAS_TEMPLATE
from app.utils import auth_utils
from app.workers.tasks import tracked_todo_tasks
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import TodosRunResultDelivered
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER, ReplyOutcome
from tests.briefing_helpers import brief_loop_awake
from tests.factories import closed_when_completed
from tests.helpers import captured_wide_event, last_await
from tests.unit.services.conversation.log_helpers import todo_run as typed_todo_run

pytestmark = pytest.mark.unit

_DELIVERY = "app.agents.core.background.todo_run_delivery"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
OWNER_ID = "6812f0b3c9a14e2b7d5a91cd"
USER = AuthenticatedUser(user_id=USER_ID)
_RUN = typed_todo_run()
SCHEDULED = _RUN.model_copy(
    update={
        "todo_id": "d7071d09ca908f903e13d1b4",
        "title": "Watch the deploy",
        "trigger_type": TriggerType.SCHEDULED_TODO,
        "runs_once": True,
    }
)
WATCHING = SCHEDULED.model_copy(
    update={"trigger_type": TriggerType.TODO_TRIGGER, "runs_once": False}
)


@dataclass
class _Seams:
    todo: TodoDocument | None
    write_up: str
    #: notification_service.notify; send and in_app name the same one call.
    send: AsyncMock
    activity: AsyncMock
    capture: MagicMock
    in_app: AsyncMock
    #: Where the pipeline routed the result.
    target: MagicMock
    read_todo: AsyncMock
    #: workflow_repository.find_system_workflow: the daily brief that would carry a held result.
    daily_brief: AsyncMock
    #: pending_brief_items_repository.create: one call per result line held for the brief.
    hold: AsyncMock
    #: The note the run's write-up was written under, as the turn builder reads it.
    note: str = ""

    def entry(self) -> str:
        return last_await(self.activity).args[3]

    def event(self) -> TodosRunResultDelivered:
        return self.capture.call_args.args[1]


@contextmanager
def _seams(
    *,
    todo: TodoDocument | None,
    write_up: str = "Deploy failed.",
    sent_on: object = None,
    daily_brief: SimpleNamespace | None = None,
) -> Generator[_Seams]:
    target = MagicMock(return_value=InApp())
    notify = AsyncMock(side_effect=lambda request: _notified(request, sent_on, target()))
    seams = _Seams(
        todo=todo,
        write_up=write_up,
        send=notify,
        activity=AsyncMock(return_value=True),
        capture=MagicMock(),
        in_app=notify,
        target=target,
        read_todo=AsyncMock(return_value=todo),
        # No daily brief unless a test turns one on, so nothing is held for it.
        daily_brief=AsyncMock(return_value=daily_brief),
        hold=AsyncMock(),
    )
    repo = MagicMock()
    repo.get_by_id = seams.read_todo
    with (
        patch.object(trd, "todo_repository", repo),
        patch.object(trd, "record_run_finished", seams.activity),
        patch.object(trd, "capture", seams.capture),
        patch.object(notification_service, "notify", seams.in_app),
        patch.object(workflow_repository, "find_system_workflow", seams.daily_brief),
        brief_loop_awake(),
        patch.object(pending_brief_items_repository, "create", seams.hold),
    ):
        yield seams


def _notified(request: NotificationRequest, sent_on: object, target: ProactiveTarget) -> Notified:
    """Answer as the pipeline does: the inbox always took it, a chat app when sent_on names one."""
    channels = [
        ChannelDeliveryStatus(
            channel_type=NotificationChannel.INAPP, status=NotificationStatus.DELIVERED
        )
    ]
    if isinstance(sent_on, ConversationSource):
        channels.append(
            ChannelDeliveryStatus(
                channel_type=NotificationChannel(sent_on.value), status=NotificationStatus.DELIVERED
            )
        )
    record = NotificationRecord(
        id=request.id,
        user_id=request.user_id,
        status=NotificationStatus.DELIVERED,
        created_at=request.created_at,
        channels=channels,
        original_request=request,
    )
    return Notified(record=record, target=target)


async def deliver(
    seams: _Seams,
    kind: TodoRun,
    report: str,
    *,
    nothing_for_user: bool = False,
    reply: ReplyOutcome = ReplyOutcome.ANSWERED,
    message_class: ProactiveMessageClass = ProactiveMessageClass.ROUTINE,
) -> None:
    """Write the run up as the step does, under its note, then hand what its reply settled to delivery."""
    seams.note = await write_up_note(kind)
    finished = FinishedTodoRun(
        run_id="s1",
        todo_id=kind.todo_id,
        user_id=USER_ID,
        conversation_id="run-conv",
        trigger_type=kind.trigger_type,
        result_text=report,
        write_up=seams.write_up if reply is ReplyOutcome.ANSWERED else "",
        reply=reply,
        nothing_for_user=nothing_for_user,
        message_class=message_class,
    )
    if (undone := await finish_todo_run(finished)) is not None:
        await hand_unfinished_run_to_job(undone)


def _todo(**fields: object) -> TodoDocument:
    return TodoDocument.model_validate(
        closed_when_completed(
            {
                "id": "d7071d09ca908f903e13d1b4",
                "user_id": USER_ID,
                "title": "Watch the deploy",
                **fields,
            }
        )
    )


def _thread_todo(**fields: object) -> TodoDocument:
    ref = todo_models.ExternalRef(source=todo_models.ExternalRefSource.GMAIL_THREAD, id="t1")
    return _todo(external_ref=ref, **fields)


class TestALinkInTheWriteUp:
    async def test_reaches_the_user_as_its_live_link(self) -> None:
        """The write-up carries a placeholder; delivery is where it becomes the URL."""
        target = RecordTarget(
            type=ShortLinkTargetType.TODO_DELIVERABLE, id="d7071d09ca908f903e13d1b4"
        )
        live = ShortLink(slug="loglink1234", user_id=USER_ID, target=target)
        with (
            _seams(
                todo=_todo(), write_up=f"Deploy failed. [The log]({link_placeholder(target)})"
            ) as seams,
            patch(
                "app.services.links.placeholders.short_link_repository.live_by_short_ids",
                AsyncMock(return_value=[live]),
            ),
        ):
            await deliver(seams, SCHEDULED, "report")

        body = last_await(seams.in_app).args[0].content.body
        assert body == f"Deploy failed. [The log]({settings.SHORTLINK_BASE_URL}/loglink1234)"


class TestTheRunsMessageClassReachesThePipeline:
    @pytest.mark.parametrize("message_class", list(ProactiveMessageClass))
    async def test_quiet_hours_see_what_woke_the_run(
        self, message_class: ProactiveMessageClass
    ) -> None:
        with _seams(todo=_todo()) as seams:
            await deliver(seams, WATCHING, "report", message_class=message_class)

        assert last_await(seams.in_app).args[0].message_class is message_class


class TestResultsThatReachNobody:
    async def test_a_failed_write_up_sends_nothing_and_is_recorded(self) -> None:
        told = AsyncMock()
        with _seams(todo=_todo()) as seams, patch(f"{_DELIVERY}.record_run_result", told):
            await deliver(seams, SCHEDULED, "report", reply=ReplyOutcome.FAILED)

        told.assert_awaited_once_with(
            "d7071d09ca908f903e13d1b4", USER_ID, TodoRunDeliveryOutcome.NARRATION_FAILED
        )
        seams.send.assert_not_awaited()
        assert seams.entry().startswith("outcome=narration_failed ")
        assert seams.event().outcome == "narration_failed"

    async def test_with_no_linked_chat_app_the_result_arrives_in_the_app(self) -> None:
        """A web-only user never received a tracked todo's result before."""
        with _seams(todo=_todo(), sent_on=None) as seams:
            await deliver(seams, SCHEDULED, "report")

        request = last_await(seams.in_app).args[0]
        assert request.user_id == USER_ID
        assert request.type is NotificationType.INFO
        assert request.content.title == "Watch the deploy"
        assert request.content.body == "Deploy failed."
        assert request.details == TodoNotification(
            kind=NotificationKind.TODO, todo_id="d7071d09ca908f903e13d1b4"
        )
        assert seams.entry() == "outcome=delivered summary=report"
        assert seams.event().outcome == "delivered"
        assert seams.event().platform is None

    @pytest.mark.regression
    async def test_an_in_app_result_keeps_its_lines_and_turns_bubble_breaks_into_paragraphs(
        self,
    ) -> None:
        """Regression: the raw break token reached the in-app body, which no client splits on."""
        narrated = (
            f"Here's today's briefing.{NEW_MESSAGE_BREAKER}Needs you\n- Sam: the lease, by Friday"
        )
        with _seams(todo=_todo(), write_up=narrated, sent_on=None) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert last_await(seams.in_app).args[0].content.body == (
            "Here's today's briefing.\n\nNeeds you\n- Sam: the lease, by Friday"
        )

    async def test_a_result_neither_a_chat_app_nor_the_app_took_is_undelivered(self) -> None:
        """Counting a delivery that reached nobody as sent hides the failure."""
        with _seams(todo=_todo(), sent_on=None) as seams:
            seams.in_app.side_effect = None
            seams.in_app.return_value = Notified(
                record=MagicMock(status=NotificationStatus.FAILED, channels=[]),
                target=InApp(),
            )
            await deliver(seams, SCHEDULED, "report")

        assert seams.event().outcome == "undelivered"
        assert seams.event().delivered is False
        assert (seams.event().destination, seams.event().destination_basis) == (
            "in_app",
            "no_chat_app",
        )


class TestEveryReportReachesTheUserOnlyAsItsWriteUp:
    """The run's own report is its record; what the user reads is always the write-up."""

    REPORT = (
        "Relevant event: two duplicate github_pr_event synchronize payloads for PR 55. "
        "CI run 48468047788 passed lint. No reply is needed on the Vercel alert threads."
    )
    WRITE_UP = "The Vercel build on PR 55 is still running; lint and types passed."

    @pytest.mark.parametrize(
        "source",
        [todo_models.ExternalRefSource.GMAIL_THREAD, todo_models.ExternalRefSource.INBOX_DESK],
    )
    @pytest.mark.parametrize("sent_on", [None, ConversationSource.TELEGRAM])
    async def test_a_mail_todos_raw_report_is_never_sent(
        self, source: todo_models.ExternalRefSource, sent_on: ConversationSource | None
    ) -> None:
        """Regression, seen live on Dec 10: a thread todo's raw run report reached Telegram as written."""
        todo = _todo(external_ref=todo_models.ExternalRef(source=source, id="ref-1"))
        with _seams(todo=todo, write_up=self.WRITE_UP, sent_on=sent_on) as seams:
            await deliver(seams, WATCHING, self.REPORT)

        request = last_await(seams.send).args[0]
        assert (request.content.body, request.message) == (self.WRITE_UP, self.WRITE_UP)

    async def test_a_finish_job_queued_with_the_old_report_form_still_sends_the_write_up(
        self,
    ) -> None:
        """A durable job queued before the deploy carries the retired field; it must still load."""
        with _seams(todo=_thread_todo(), write_up=self.WRITE_UP) as seams:
            await finish_todo_run(
                _finished(report_form="as_written", result_text=self.REPORT, write_up=self.WRITE_UP)
            )

        assert last_await(seams.send).args[0].message == self.WRITE_UP

    async def test_its_write_up_can_still_keep_a_mail_todo_quiet(self) -> None:
        with _seams(todo=_thread_todo()) as seams:
            await deliver(seams, WATCHING, self.REPORT, reply=ReplyOutcome.SILENT)

        seams.send.assert_not_awaited()
        assert seams.event().outcome == "silenced"


class TestARunThatFoundNothingForTheUser:
    """A run declares it; its note is the run's record, never a message."""

    NOTE = "Nothing needs the user now; the next briefing lists this open Stripe thread."

    @pytest.mark.parametrize(
        ("source", "delivery"),
        [
            (todo_models.ExternalRefSource.GMAIL_THREAD, WorkflowDelivery.NOW),
            (todo_models.ExternalRefSource.INBOX_DESK, WorkflowDelivery.NOW),
            (todo_models.ExternalRefSource.APP_LEARNER, WorkflowDelivery.BRIEF),
        ],
    )
    async def test_its_note_is_sent_nowhere_whatever_comms_would_have_said(
        self, source: todo_models.ExternalRefSource, delivery: WorkflowDelivery
    ) -> None:
        """Regression, seen live: comms answered the note instead of silencing it, and the note was sent."""
        todo = _todo(
            external_ref=todo_models.ExternalRef(source=source, id="ref-1"), delivery=delivery
        )
        with _seams(
            todo=todo,
            write_up="Nothing new.",
            sent_on=ConversationSource.TELEGRAM,
            daily_brief=_LIVE_BRIEF,
        ) as seams:
            await deliver(seams, WATCHING, self.NOTE, nothing_for_user=True)
        seams.target.assert_not_called()
        seams.send.assert_not_awaited()
        seams.in_app.assert_not_awaited()
        seams.hold.assert_not_awaited()
        assert seams.entry() == activity_facts(
            {"outcome": "nothing_to_report", "summary": self.NOTE}
        )
        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosRunResultDelivered(
                outcome="nothing_to_report",
                delivered=False,
                trigger_type=TriggerType.TODO_TRIGGER.value,
                recurring=False,
            ),
        )

    async def test_a_run_that_did_not_declare_it_is_still_left_to_comms(self) -> None:
        with _seams(todo=_thread_todo()) as seams:
            await deliver(seams, WATCHING, "Priya · pitch deck")
        assert last_await(seams.in_app).args[0].content.body == "Deploy failed."

    async def test_any_todos_run_that_declares_it_sends_nothing(self) -> None:
        """A watch check with nothing for the user is never a message, whatever its todo's kind."""
        with _seams(todo=_todo()) as seams:
            await deliver(seams, WATCHING, self.NOTE, nothing_for_user=True)
        seams.send.assert_not_awaited()
        assert seams.event().outcome == "nothing_to_report"

    async def test_with_delivery_off_the_run_is_recorded_as_delivery_off(self) -> None:
        with _seams(todo=_thread_todo(delivery=WorkflowDelivery.SILENT)) as seams:
            await deliver(seams, WATCHING, self.NOTE, nothing_for_user=True)

        assert seams.event().outcome == "notify_off"
        assert seams.entry().startswith("outcome=notify_off ")

    async def test_the_wide_event_names_the_outcome(self) -> None:
        with _seams(todo=_thread_todo()) as seams:
            async with captured_wide_event() as event:
                await deliver(seams, WATCHING, self.NOTE, nothing_for_user=True)

        assert event["todo_delivery"] == {
            "todo_id": "d7071d09ca908f903e13d1b4",
            "reply": "answered",
            "outcome": "nothing_to_report",
        }

    async def test_the_durable_job_keeps_the_declaration(self) -> None:
        """A store failure hands the run to a job, which must not then ask comms about the note."""
        with _seams(todo=_thread_todo()) as seams, patch.object(trd, "enqueue_worker_job") as queue:
            seams.activity.side_effect = RepositoryError("primary stepped down")
            with patch.object(trd, "RedisPoolManager", MagicMock(get_pool=AsyncMock())):
                await deliver(seams, WATCHING, self.NOTE, nothing_for_user=True)

        assert last_await(queue).args[2].nothing_for_user is True


class TestARunThatAskedTheUser:
    async def test_its_write_up_is_not_sent_again_beside_its_question(self) -> None:
        """The question went to the user when it was asked; the run's write-up of it would be a second copy."""
        with _seams(todo=_todo()) as seams:
            await finish_todo_run(_finished(result_text="Which Notion database?", asked=True))

        seams.in_app.assert_not_awaited()
        assert seams.event().outcome == "asked"
        assert seams.entry().startswith("outcome=asked ")


class TestAOneTimeTodoAlwaysAnswers:
    """A one-time check the user asked for was silenced when its answer was 'no'."""

    @pytest.mark.regression
    async def test_a_todo_with_no_schedule_or_watch_is_written_up_as_its_answer(self) -> None:
        with _seams(todo=_todo()) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert "This todo runs once" in seams.note

    @pytest.mark.regression
    async def test_a_watching_todo_that_completes_itself_keeps_the_silence_rule(self) -> None:
        """Regression: completing a todo tore its watch down before delivery read it."""
        completed_thread = _todo(
            completed=True,
            external_ref=todo_models.ExternalRef(
                source=todo_models.ExternalRefSource.GMAIL_THREAD, id="t1"
            ),
        )
        watching = SCHEDULED.model_copy(
            update={"trigger_type": TriggerType.TODO_TRIGGER, "runs_once": False}
        )
        with _seams(todo=completed_thread) as seams:
            await deliver(seams, watching, "report")

        preamble = seams.note
        assert "Nobody asked for it just now" in preamble
        assert "This todo runs once" not in preamble


class TestAttribution:
    async def test_the_event_names_what_woke_the_run_and_whose_it_is(self) -> None:
        triggered = SCHEDULED.model_copy(
            update={"trigger_type": TriggerType.TODO_TRIGGER, "runs_once": False}
        )
        with _seams(todo=_todo(recurrence="daily", user_id=OWNER_ID)) as seams:
            await deliver(seams, triggered, "report")

        user_id, event = seams.capture.call_args.args
        assert user_id == UserId(OWNER_ID)
        assert event.trigger_type == TriggerType.TODO_TRIGGER.value
        assert event.recurring is True

    async def test_the_activity_entry_lands_on_the_todos_owner(self) -> None:
        with _seams(todo=_todo(user_id=OWNER_ID)) as seams:
            await deliver(seams, SCHEDULED, "a\nlong\nreport")

        todo_id, user_id, run_id, detail = last_await(seams.activity).args
        assert (todo_id, user_id, run_id) == ("d7071d09ca908f903e13d1b4", OWNER_ID, "s1")
        assert detail == 'outcome=delivered summary="a long report"'


class TestTheEventSaysWhereTheResultWasRouted:
    """Routing is measurable: the event names the destination kind and the rule that chose it."""

    async def test_a_result_sent_where_the_user_is_active_names_that_chat_app(self) -> None:
        active = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1")
        with _seams(todo=_todo(), sent_on=ConversationSource.TELEGRAM) as seams:
            seams.target.return_value = active
            await deliver(seams, SCHEDULED, "report")

        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosRunResultDelivered(
                outcome="delivered",
                delivered=True,
                trigger_type=TriggerType.SCHEDULED_TODO.value,
                recurring=False,
                platform="telegram",
                destination="chat_app",
                destination_basis="priority",
            ),
        )

    async def test_a_result_kept_in_the_app_for_an_active_user_says_so(self) -> None:
        with _seams(todo=_todo()) as seams:
            seams.target.return_value = InApp()
            await deliver(seams, SCHEDULED, "report")

        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosRunResultDelivered(
                outcome="delivered",
                delivered=True,
                trigger_type=TriggerType.SCHEDULED_TODO.value,
                recurring=False,
                destination="in_app",
                destination_basis="no_chat_app",
            ),
        )

    async def test_a_retried_finish_sends_under_the_runs_one_notification_id(self) -> None:
        with _seams(todo=_todo()) as seams:
            await deliver(seams, SCHEDULED, "report")

        sent = last_await(seams.in_app).args[0]
        assert sent.id == notification_id(USER_ID, "todo_run", "s1")


class TestTheWideEventSaysWhatHappened:
    """The executor_run event is where an operator reads why a todo did or did not message."""

    async def test_a_delivered_result_names_its_todo_and_outcome(self) -> None:
        with _seams(todo=_todo(), sent_on=ConversationSource.TELEGRAM) as seams:
            async with captured_wide_event() as event:
                await deliver(seams, SCHEDULED, "report")

        assert event["todo_delivery"] == {
            "todo_id": "d7071d09ca908f903e13d1b4",
            "reply": "answered",
            "outcome": "delivered",
        }

    async def test_a_deleted_todo_is_a_warning_naming_it(self) -> None:
        with _seams(todo=None) as seams:
            async with captured_wide_event() as event:
                await deliver(seams, SCHEDULED, "report")

        (warning,) = event["warnings"]
        assert warning["msg"] == f"{LogTag.AGENT} todo run finished for a deleted todo"
        assert warning["todo_id"] == "d7071d09ca908f903e13d1b4"


class TestTheDecisionSeesTheStandingRules:
    async def test_the_standing_rules_reach_the_write_up_bounded(self) -> None:
        long_rules = (
            "- 2026-09-28: tell me every time.\n" + "x" * todo_constants.STANDING_RULES_MAX_CHARS
        )
        todo = _todo(
            canvas_content=f"## Standing rules\n{long_rules}\n\n## Key Details\n- thread abc\n"
        )
        with _seams(todo=todo) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert {read.args for read in seams.read_todo.await_args_list} == {
            ("d7071d09ca908f903e13d1b4",)
        }
        assert seams.note == tracked_todo_delivery_note(
            "Watch the deploy",
            long_rules[: todo_constants.STANDING_RULES_MAX_CHARS],
            "- thread abc",
            runs_once=True,
            run_history=(),
        )

    async def test_key_details_reach_the_write_up_as_details_not_rules(self) -> None:
        todo = _todo(canvas_content="## Standing rules\n\n## Key Details\n- thread abc\n")
        with _seams(todo=todo) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert seams.note == tracked_todo_delivery_note(
            "Watch the deploy",
            None,
            "- thread abc",
            runs_once=True,
            run_history=(),
        )

    @pytest.mark.regression
    async def test_a_request_an_older_todo_kept_in_key_details_still_reaches_the_write_up(
        self,
    ) -> None:
        details = "- tell me every time.\n" + "x" * todo_constants.DELIVERY_KEY_DETAILS_MAX_CHARS
        todo = _todo(canvas_content=f"## Key Details\n{details}\n\n## Current State\n- ok\n")
        with _seams(todo=todo) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert seams.note == tracked_todo_delivery_note(
            "Watch the deploy",
            None,
            details[: todo_constants.DELIVERY_KEY_DETAILS_MAX_CHARS],
            runs_once=True,
            run_history=(),
        )

    @pytest.mark.regression
    async def test_a_new_todo_template_carries_no_rules(self) -> None:
        todo = _todo(canvas_content=CANVAS_TEMPLATE.format(title="Watch the deploy"))
        with _seams(todo=todo) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert seams.note == tracked_todo_delivery_note(
            "Watch the deploy",
            None,
            None,
            runs_once=True,
            run_history=(),
        )

    @pytest.mark.regression
    async def test_a_title_cased_heading_still_reaches_the_write_up(self) -> None:
        todo = _todo(canvas_content="## Standing Rules\n- 2026-09-28: tell me every time.\n")
        with _seams(todo=todo) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert seams.note == tracked_todo_delivery_note(
            "Watch the deploy",
            "- 2026-09-28: tell me every time.",
            None,
            runs_once=True,
            run_history=(),
        )

    async def test_a_todo_without_standing_rules_gets_the_defaults_alone(self) -> None:
        with _seams(todo=_todo(canvas_content="## Current State\n- ok\n")) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert seams.note == tracked_todo_delivery_note(
            "Watch the deploy",
            None,
            None,
            runs_once=True,
            run_history=(),
        )

    async def test_a_todo_with_no_canvas_gets_the_defaults_alone(self) -> None:
        with _seams(todo=_todo(canvas_content=None)) as seams:
            await deliver(seams, SCHEDULED, "report")

        assert seams.note == tracked_todo_delivery_note(
            "Watch the deploy",
            None,
            None,
            runs_once=True,
            run_history=(),
        )


class TestTheWriteUpSeesWhatEarlierRunsSent:
    """Seen live: a nudge was silenced as already sent; comms never saw that nothing went out."""

    async def test_the_todos_record_of_earlier_runs_reaches_the_write_up(self) -> None:
        log = (
            "- 2026-11-06T05:31:00+00:00 [reminder_issued] Reminder delivered.\n"
            "- 2026-11-06T05:32:00+00:00 [run_finished] run r1: kept quiet: routine check\n"
        )
        with _seams(todo=_todo(recurrence="every_1h", activity_content=log)) as seams:
            await deliver(seams, SCHEDULED, "report")

        preamble = seams.note
        assert "[run_finished] run r1: kept quiet: routine check" in preamble
        assert "Reminder delivered." not in preamble


def _finished(**fields: object) -> FinishedTodoRun:
    return FinishedTodoRun.model_validate(
        {
            "run_id": "run-1",
            "todo_id": "d7071d09ca908f903e13d1b4",
            "user_id": USER_ID,
            "conversation_id": "run-conv",
            "trigger_type": TriggerType.SCHEDULED_TODO,
            "result_text": "report",
            "write_up": "Deploy failed.",
            "reply": ReplyOutcome.ANSWERED,
            **fields,
        }
    )


@contextmanager
def _job_seams() -> Generator[AsyncMock]:
    """Queue finish jobs into a recorder and skip the store retry's backoff sleeps."""
    enqueue = AsyncMock()
    with (
        patch.object(trd, "enqueue_worker_job", enqueue),
        patch.object(trd, "RedisPoolManager", MagicMock(get_pool=AsyncMock())),
        patch("app.db.repositories.retry.TRANSIENT_STORE_RETRY.sleep", AsyncMock()),
        patch.object(auth_utils, "load_user_context", AsyncMock(return_value=USER)),
    ):
        yield enqueue


def _queued(enqueue: AsyncMock, undone: str) -> FinishedTodoRun:
    """Return the payload of the one finish job queued, checking its key."""
    _pool, task, payload = last_await(enqueue).args
    assert task == todo_constants.TODO_RUN_FINISH_TASK
    assert last_await(enqueue).kwargs["_job_id"] == (
        f"{todo_constants.TODO_RUN_FINISH_JOB_PREFIX}{payload.run_id}:{undone}"
    )
    return payload


class TestAFinishedRunIsNeverRunAgainForItsDelivery:
    """The work is done, so a store failure is retried as delivery, never as the todo."""

    async def test_a_read_that_keeps_failing_is_delivered_by_the_runs_job(self) -> None:
        with (
            _seams(todo=_todo(), sent_on=ConversationSource.TELEGRAM) as seams,
            _job_seams() as enqueue,
        ):
            repo_read = seams.read_todo
            repo_read.side_effect = RepositoryError("primary stepped down")
            undone = await finish_todo_run(_finished())
            assert undone is not None
            await hand_unfinished_run_to_job(undone)
            seams.send.assert_not_awaited()
            payload = _queued(enqueue, "todo_run_result_not_delivered")

            repo_read.side_effect = None
            await tracked_todo_tasks.finish_tracked_todo_run({"job_try": 2}, payload)

        seams.send.assert_awaited_once()
        assert last_await(seams.send).args[0].message == "Deploy failed."
        assert seams.entry() == "outcome=delivered summary=report platform=telegram"

    async def test_an_entry_that_keeps_failing_is_written_by_its_job_without_a_second_send(
        self,
    ) -> None:
        with (
            _seams(todo=_todo(), sent_on=ConversationSource.TELEGRAM) as seams,
            _job_seams() as enqueue,
        ):
            seams.activity.side_effect = RepositoryError("primary stepped down")
            undone = await finish_todo_run(_finished())
            assert undone is not None
            await hand_unfinished_run_to_job(undone)
            payload = _queued(enqueue, "todo_run_result_not_recorded")

            seams.activity.side_effect = None
            await tracked_todo_tasks.finish_tracked_todo_run({"job_try": 1}, payload)

        seams.send.assert_awaited_once()
        assert "outcome=delivered " in seams.entry() and "platform=telegram" in seams.entry()

    async def test_the_job_keeps_what_the_runs_reply_settled_to(self) -> None:
        """A retried job must not send a write-up its run's reply settled silent."""
        with _seams(todo=_todo()) as seams, _job_seams() as enqueue:
            seams.activity.side_effect = RepositoryError("primary stepped down")
            undone = await finish_todo_run(_finished(reply=ReplyOutcome.SILENT, write_up=""))
            assert undone is not None
            await hand_unfinished_run_to_job(undone)

        assert _queued(enqueue, "todo_run_result_not_recorded").reply is ReplyOutcome.SILENT
        seams.send.assert_not_awaited()
        seams.in_app.assert_not_awaited()

    async def test_a_job_for_a_run_already_finished_sends_nothing(self) -> None:
        todo = _todo(activity_content=f"- t {run_finished_marker('run-1')}outcome=delivered")
        with _seams(todo=todo) as seams, _job_seams():
            await tracked_todo_tasks.finish_tracked_todo_run({"job_try": 1}, _finished())

        seams.send.assert_not_awaited()
        seams.activity.assert_not_awaited()


# A desk run at 9:07 IST, the user's clock being UTC here; today's brief is still to come.
_DESK_RAN_AT = datetime(2026, 12, 2, 3, 37, tzinfo=UTC)
_LIVE_BRIEF = SimpleNamespace(
    id="brief-wf",
    activated=True,
    trigger_config=SimpleNamespace(next_run=_DESK_RAN_AT + timedelta(hours=2)),
)
# One finding per line, as the desk's run guidance writes them; a stray blank line holds nothing.
_DESK_FINDINGS = (
    'Arjun call Tue 4pm · say "add Arjun call" to add it\n'
    "\n"
    "3 product updates · Linear, Vercel pricing, Notion AI\n"
)


def _desk(**fields: object) -> TodoDocument:
    ref = todo_models.ExternalRef(source=todo_models.ExternalRefSource.INBOX_DESK, id="int-1")
    return _todo(
        **{"title": "Inbox desk", "external_ref": ref, "delivery": WorkflowDelivery.BRIEF, **fields}
    )


class TestABriefTodoFeedsTheMorningBrief:
    """The todo's stored delivery alone decides whether its result waits for the next brief."""

    @pytest.fixture(autouse=True)
    def _at_the_desks_run(self) -> Iterator[None]:
        with time_machine.travel(_DESK_RAN_AT, tick=False):
            yield

    @pytest.mark.regression
    async def test_findings_made_after_todays_brief_went_are_sent_now(self) -> None:
        """Regression: a 9:00 desk after a 7:12 brief held its findings a day, behind the next run's."""
        brief_went = SimpleNamespace(
            id="brief-wf",
            activated=True,
            trigger_config=SimpleNamespace(next_run=_DESK_RAN_AT + timedelta(hours=22)),
        )
        with _seams(todo=_desk(), write_up=_DESK_FINDINGS, daily_brief=brief_went) as seams:
            await deliver(seams, SCHEDULED, "report")

        seams.hold.assert_not_awaited()
        assert last_await(seams.send).args[0].message == _DESK_FINDINGS
        assert seams.event().outcome == "delivered"

    async def test_each_finding_is_held_as_one_brief_item_and_nothing_is_sent(self) -> None:
        with _seams(todo=_desk(), write_up=_DESK_FINDINGS, daily_brief=_LIVE_BRIEF) as seams:
            await deliver(seams, SCHEDULED, "report")

        seams.send.assert_not_awaited()
        held = [call.args[0] for call in seams.hold.await_args_list]
        assert [item.text for item in held] == [
            'Arjun call Tue 4pm · say "add Arjun call" to add it',
            "3 product updates · Linear, Vercel pricing, Notion AI",
        ]
        assert {
            (item.user_id, item.source, item.todo_id, item.source_title, item.conversation_id)
            for item in held
        } == {(USER_ID, BriefItemSource.TODO, "d7071d09ca908f903e13d1b4", "Inbox desk", "run-conv")}
        assert seams.event().outcome == "held_for_brief"
        assert seams.entry().startswith("outcome=held_for_brief summary=")
        seams.daily_brief.assert_awaited_once_with(USER_ID, DAILY_BRIEFING_WORKFLOW_KEY)

    async def test_a_silent_write_up_holds_nothing(self) -> None:
        with _seams(todo=_todo(delivery=WorkflowDelivery.BRIEF), daily_brief=_LIVE_BRIEF) as seams:
            await deliver(seams, SCHEDULED, "report", reply=ReplyOutcome.SILENT)

        seams.hold.assert_not_awaited()
        seams.send.assert_not_awaited()

    @pytest.mark.parametrize(
        "daily_brief", [None, SimpleNamespace(activated=False)], ids=["no-brief", "brief-off"]
    )
    async def test_without_a_live_daily_brief_the_result_is_sent(
        self, daily_brief: SimpleNamespace | None
    ) -> None:
        """Holding for a brief that never runs would mean nobody sees the result."""
        with _seams(todo=_desk(), daily_brief=daily_brief) as seams:
            await deliver(seams, SCHEDULED, _DESK_FINDINGS)

        seams.send.assert_awaited_once()
        seams.hold.assert_not_awaited()

    @pytest.mark.parametrize("kind", [SCHEDULED, WATCHING], ids=["schedule", "watch"])
    async def test_a_brief_todos_written_up_result_is_held_however_its_run_was_woken(
        self, kind: TodoRun
    ) -> None:
        with _seams(
            todo=_todo(delivery=WorkflowDelivery.BRIEF),
            write_up=_DESK_FINDINGS,
            daily_brief=_LIVE_BRIEF,
        ) as seams:
            await deliver(seams, kind, "report")

        seams.send.assert_not_awaited()
        assert len(seams.hold.await_args_list) == 2
        assert seams.event().outcome == "held_for_brief"

    async def test_a_now_todo_is_sent_with_a_live_brief(self) -> None:
        with _seams(todo=_desk(delivery=WorkflowDelivery.NOW), daily_brief=_LIVE_BRIEF) as seams:
            await deliver(seams, SCHEDULED, _DESK_FINDINGS)

        seams.send.assert_awaited_once()
        seams.hold.assert_not_awaited()


def test_a_queued_finish_still_carries_the_form_a_worker_from_before_the_change_requires() -> None:
    """A rollout runs old workers beside new ones; they reject a finish job with no report_form."""
    assert _finished().model_dump(mode="json")["report_form"] == "write_up"
