"""The outbox as a user lives it: events on a clock, asserted on the ledger rows they leave.

Scenarios from the outbound-layer catalogue that need no holds: B3, B4, B8, B9, B16 and the
record-is-not-alert and one-destination rules, then the executor, workflow and tracked-todo
producers run through their real report builders (A1, A2, A8-A11, A13, B1, B15-B17, B21). Needs USE_REAL_SERVICES=1 (real Mongo for the
two outbox collections); the model, transports, thread and clock are doubled (see the harness).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from datetime import datetime, timedelta
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.context.section_context import SectionContext
from app.agents.context.tiers import AgentTier
from app.agents.context.work_state import build_work_state_block
from app.agents.core.background import todo_run_delivery as trd
from app.agents.core.background.run_report import (
    RunOutcome,
    failed_outcome,
    finished_outcome,
    interrupting_policy,
    run_report,
    workflow_series,
)
from app.agents.core.background.session import ExecutorRun, RunKind, TodoRun
from app.agents.core.background.todo_run_delivery import deliver_todo_run_result
from app.agents.core.outcome_review import OutcomeReview
from app.agents.prompts.compose_prompts import OUTCOME_REPLY_SHAPES
from app.agents.tools.outbox_tool import describe_outbox
from app.constants.agents import OutcomeState
from app.constants.outbound import OUTBOUND_TTL_SECONDS_DEFAULT, OUTBOUND_TTL_SECONDS_GREETING
from app.constants.outbox import (
    ITEMS_COLLECTION,
    LIVE_WATCH_WINDOW_SECONDS,
    OUTBOX_BATCHED_JOB_ID_SUFFIX,
    OUTBOX_RECOVERY_AFTER_SECONDS,
    OUTBOX_RECOVERY_MAX_ATTEMPTS,
)
from app.constants.outbox_attention import (
    DIGEST_MAX_ATTEMPTS,
    DIGEST_RETRY_DELAY_SECONDS,
    FLUSH_MAX_ITEMS_PER_RUN,
    RUN_REPORT_GRACE_SECONDS,
    HoldReason,
)
from app.constants.task_report import FactKind, NeedsYouKind
from app.constants.websocket import ReportSettledOutcome
from app.db.repositories.attention_settings import attention_settings_repository
from app.db.repositories.outbox_items import outbox_items_repository
from app.models.attention_settings_models import AttentionSettings
from app.models.chat_models import ConversationSource, WorkRunOutcome
from app.models.ownership_models import DeliveryPolicy, DeliveryTiming
from app.models.platform_models import PlatformLinkResult
from app.models.reminder_models import ReminderModel, StaticReminderPayload
from app.models.task_report_models import (
    FinishTaskArgs,
    ReportFact,
    ReportNeedsYou,
    ReportScope,
    TaskReport,
)
from app.models.todo_models import TodoDocument
from app.models.updates_models import UpdateFilter, UpdateOutcome
from app.models.user_models import AuthenticatedUser
from app.models.workflow_models import TriggerType
from app.schemas.outbound import OutboundAttachment
from app.services.attention_settings_service import set_attention_settings
from app.services.email.models import EmailRejectedError
from app.services.outbox import attention
from app.services.outbox.approvals import ApprovalAsk, ApprovalNoticeState, approval_notice
from app.services.outbox.deliver import flush_subject
from app.services.outbox.flush import release_on_return, sweep_lost_flushes
from app.services.outbox.judge_context import user_clock
from app.services.outbox.judge_context_models import RunView
from app.services.outbox.judge_models import (
    Deadline,
    JudgePass,
    JudgeVerdict,
    Moment,
    ReasoningAnswer,
    Relevance,
    Sensitivity,
)
from app.services.outbox.judge_verdict import answers_from_reasoning, build_verdict, fact_key_of
from app.services.outbox.models import (
    ComposeResult,
    DropReason,
    Initiative,
    ItemFailure,
    ItemState,
    MessageState,
    NoticeOutcome,
    NoticeReport,
    OutboxReport,
    ProducerKind,
    RunReport,
    Subject,
    SubjectKind,
    SubjectMerge,
    UrgencyClass,
)
from app.services.outbox.overview import read_outbox_overview
from app.services.outbox.system_notices import NoticeOccurrence, system_notice
from app.services.outbox.transport.bot_queue import OutboundResult
from app.services.outbox.updates import read_updates
from app.services.outbox.user_actions import cancel_update, send_now, tell_at
from app.services.platform_link_completion import complete_platform_link
from app.services.platform_link_service import PlatformLinkService
from app.tasks.reminder_tasks import execute_reminder_by_agent
from app.workers.tasks.outbox_tasks import outbox_flush, outbox_intake
from shared.py.analytics.catalog.delivery import DeliveryDigestSent
from tests._harness.judge import ScriptedJudge, verdict
from tests.e2e._harness.outbox_timeline import (
    DELIVER,
    T0,
    OutboxTimeline,
    ScriptedCompose,
    World,
    outbox_timeline,
    prepare_collections,
)

pytestmark = pytest.mark.e2e

USER = "6812f0b3c9a14e2b7d5a91cc"
WORK_STATE = "app.agents.context.work_state"


def _reminder(
    n: int = 1, *, owner: str | None = "web-1", minutes: float = 0, **overrides: object
) -> NoticeReport:
    fields: dict[str, object] = {
        "report_id": f"rem:r{n}:1",
        "recipient": USER,
        "producer": ProducerKind.REMINDER,
        "subject": Subject(
            kind=SubjectKind.REMINDER, id=f"r{n}:1", owner_conversation_id=owner, label="Standup"
        ),
        "occurred_at": T0 + timedelta(minutes=minutes),
        "initiative": Initiative.USER_SCHEDULED,
        "delivery_policy": DeliveryPolicy(timing=DeliveryTiming.AT_TIME, may_wake=True),
        "outcome": NoticeOutcome.INFO,
        "facts": ["Standup", "Join now"],
    }
    return NoticeReport.model_validate({**fields, **overrides})


def _run(
    report_id: str,
    outcome: OutcomeState,
    *,
    subject_id: str = "todo-1",
    merge: SubjectMerge = SubjectMerge.REPLACE,
    minutes: float = 0,
    initiative: Initiative = Initiative.SELF_INITIATED,
) -> RunReport:
    return RunReport(
        report_id=report_id,
        recipient=USER,
        producer=ProducerKind.TODO,
        subject=Subject(
            kind=SubjectKind.TODO_RUN,
            id=subject_id,
            owner_conversation_id="web-1",
            label="Inbox check",
            merge=merge,
        ),
        occurred_at=T0 + timedelta(minutes=minutes),
        initiative=initiative,
        report=TaskReport(outcome=outcome),
    )


@pytest.fixture
async def world(mongo_db) -> World:
    await prepare_collections(mongo_db)
    world = World(user_id=USER)
    world.link("telegram", "tg-1")
    world.link("whatsapp", "wa-1")
    world.priority = ["whatsapp", "telegram"]
    world.app_chat("web-1")
    world.dm("telegram", "tg-dm")
    world.dm("whatsapp", "wa-dm")
    return world


@pytest.fixture
async def tl(
    mongo_db, world: World, fake_redis, real_tool_registry
) -> AsyncIterator[OutboxTimeline]:
    with outbox_timeline(mongo_db, world, fake_redis) as timeline:
        yield timeline
    for name in ("outbox_items", "outbox_messages"):
        await mongo_db[name].drop()


async def test_b3_a_reminder_at_2am_is_sent_at_its_time_as_an_interrupt(tl: OutboxTimeline) -> None:
    tl.clock.current = T0.replace(hour=2)
    await tl.submit(_reminder())
    await tl.drain()

    [message] = await tl.ledger()
    assert message.state is MessageState.SENT
    assert message.max_class is UrgencyClass.INTERRUPT
    assert message.mode.value == "interrupt"
    assert message.sent_at == tl.clock.current
    [event] = tl.sinks.analytics
    assert (event.producer, event.mode, event.max_class) == ("reminder", "interrupt", "interrupt")


async def test_b16_the_same_report_twice_is_one_message(tl: OutboxTimeline) -> None:
    tl.world.linked.clear()
    await tl.submit(_reminder())
    await tl.submit(_reminder())
    await tl.drain()
    await tl.submit(_reminder())
    await tl.drain()

    assert len(await tl.ledger()) == 1
    assert len(await tl.items()) == 1
    assert len(tl.sinks.ws) == 1


async def test_a_rerun_of_a_job_a_crash_left_queued_still_tells_the_user_once(
    tl: OutboxTimeline,
) -> None:
    report = _reminder()
    from app.workers.tasks.outbox_tasks import outbox_intake

    with pytest.MonkeyPatch.context() as mp:

        async def crash(*_: object, **__: object) -> None:
            raise RuntimeError("worker died")

        mp.setattr("app.services.outbox.intake.flush_subject", crash)
        with pytest.raises(RuntimeError):
            await outbox_intake({}, report.model_dump(mode="json"))
    [item] = await tl.items()
    assert item.state is ItemState.QUEUED

    await outbox_intake({}, report.model_dump(mode="json"))
    await outbox_intake({}, report.model_dump(mode="json"))

    assert len(await tl.ledger()) == 1
    assert [i.state for i in await tl.items()] == [ItemState.SENT]


async def test_b4_nothing_new_is_recorded_and_never_alerted(tl: OutboxTimeline) -> None:
    await tl.submit(_run("run-1", OutcomeState.NOTHING_NEW))
    await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.NOTHING_NEW)
    assert await tl.ledger() == []
    assert tl.sinks.bot == [] and tl.sinks.ws == []


async def test_nothing_new_the_user_asked_about_is_told(tl: OutboxTimeline) -> None:
    await tl.submit(_run("run-1", OutcomeState.NOTHING_NEW, initiative=Initiative.ASKED))
    await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.SENT
    assert len(await tl.ledger()) == 1
    assert len(tl.sinks.bot) + len(tl.sinks.ws) == 1


async def test_b8_a_newer_report_of_a_replace_subject_supersedes_the_one_not_yet_told(
    tl: OutboxTimeline, mongo_db
) -> None:
    older = _run("run-1", OutcomeState.PARTIAL, minutes=0, initiative=Initiative.ASKED)
    await _park_queued(tl, older)
    await tl.submit(_run("run-2", OutcomeState.DONE, minutes=5, initiative=Initiative.ASKED))
    await tl.drain()

    states = {i.report_id: i.state for i in await tl.items()}
    assert states == {"run-1": ItemState.SUPERSEDED, "run-2": ItemState.SENT}
    [message] = await tl.ledger()
    assert message.report_ids == ["run-2"]


async def test_an_update_nobody_asked_for_waits_out_the_batch_window_as_a_deferred_job(
    tl: OutboxTimeline,
) -> None:
    report = _run("run-1", OutcomeState.DONE, initiative=Initiative.SELF_INITIATED)
    tl.judge.verdicts["run-1"] = verdict(urgency=UrgencyClass.TIMELY)
    await tl.submit(report)

    await tl.drain()
    assert await tl.ledger() == []
    assert list(tl.arq.jobs) == [f"outbox:run-1{OUTBOX_BATCHED_JOB_ID_SUFFIX}"]

    await tl.at(1)
    await tl.drain()
    assert len(await tl.ledger()) == 1


async def test_a_late_run_and_the_next_runs_failure_are_one_message_in_the_order_they_happened(
    tl: OutboxTimeline,
) -> None:
    """Regression: the 12:00 failure was told first, then the 11:00 late report, as two messages."""
    tl.world.app_chat("wf-chat")
    late = NoticeReport(
        report_id="wf:late-11",
        recipient=USER,
        producer=ProducerKind.WORKFLOW,
        subject=Subject(
            kind=SubjectKind.WORKFLOW_RUN,
            id="wf-1:exec-11",
            owner_conversation_id="wf-chat",
            label="Morning briefing",
            series=workflow_series("wf-1"),
        ),
        occurred_at=T0,
        initiative=Initiative.USER_SCHEDULED,
        outcome=NoticeOutcome.LATE,
        facts=["The 11:00 briefing ran an hour late."],
    )
    tl.judge.verdicts[late.report_id] = verdict(urgency=UrgencyClass.TIMELY)
    await tl.at(60)
    await tl.submit(late)
    await tl.drain()
    assert await tl.ledger() == []

    failed = run_report(
        _workflow_run(stream_id="w12", execution_id="exec-12"), failed_outcome(None)
    )
    await tl.submit(failed)
    await tl.drain()
    await tl.at(61)
    await tl.drain()

    [message] = await tl.ledger()
    assert message.report_ids == ["wf:late-11", failed.report_id]


async def test_b9_accumulating_reports_of_a_subject_are_one_message(tl: OutboxTimeline) -> None:
    for report_id in ("run-1", "run-2"):
        tl.judge.verdicts[report_id] = verdict(urgency=UrgencyClass.TIMELY)
    first = _run("run-1", OutcomeState.DONE, merge=SubjectMerge.ACCUMULATE, minutes=0)
    await _park_queued(tl, first)
    await tl.submit(_run("run-2", OutcomeState.DONE, merge=SubjectMerge.ACCUMULATE, minutes=5))
    await tl.drain()
    await tl.at(1)
    await tl.drain()

    [message] = await tl.ledger()
    assert sorted(message.report_ids) == ["run-1", "run-2"]
    assert tl.sinks.analytics[0].items_count == 2


async def test_record_is_not_alert_a_web_reminder_is_recorded_where_set_and_alerted_once_elsewhere(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_reminder(owner="web-1"))
    await tl.drain()

    [message] = await tl.ledger()
    assert message.destination == "chat_app"
    assert message.conversation_id == "tg-dm"
    assert message.recorded_in == ["tg-dm", "web-1"]
    assert [source for source, _ in tl.sinks.bot] == ["telegram"]
    assert tl.sinks.ws == []
    assert tl.world.saved.keys() == {"tg-dm", "web-1"}
    assert tl.world.unread == {"web-1"}
    assert {t for t, _, _ in tl.graph.writes} == {"tg-dm", "web-1"}


async def test_one_destination_the_active_chat_app_beats_the_priority_order(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_reminder(owner=None))
    await tl.drain()

    assert [source for source, _ in tl.sinks.bot] == ["telegram"]
    assert tl.sinks.ws == []


async def test_an_answer_goes_back_to_the_dm_that_asked_when_nobody_is_active(
    tl: OutboxTimeline,
) -> None:
    await tl.submit(_reminder(owner="tg-dm"))
    await tl.drain()

    [message] = await tl.ledger()
    assert message.destination_basis == "owner_chat"
    assert [source for source, _ in tl.sinks.bot] == ["telegram"]


async def test_an_app_alert_is_recorded_in_the_chat_and_pushed_to_open_clients(
    tl: OutboxTimeline,
) -> None:
    tl.world.linked.clear()
    await tl.active_on(ConversationSource.WEB)
    await tl.submit(_reminder(owner="web-1"))
    await tl.drain()

    [message] = await tl.ledger()
    assert (message.destination, message.recorded_in) == ("in_app", ["web-1"])
    assert tl.sinks.bot == []
    assert [c for c, _ in tl.sinks.ws] == ["web-1"]


async def test_the_composed_message_joins_the_thread_under_the_thread_lock_and_nothing_else_runs(
    tl: OutboxTimeline,
) -> None:
    tl.world.linked.clear()
    await tl.submit(_reminder(owner="web-1"))
    await tl.drain()

    [(thread, node, lock_held)] = tl.graph.writes
    assert (thread, node, lock_held) == ("web-1", "tools", True)
    [message] = tl.graph.threads["web-1"]
    assert message.type == "ai"


async def test_a_composer_that_drops_a_must_say_item_is_asked_again_once(
    tl: OutboxTimeline,
) -> None:
    tl.compose.script = [
        ComposeResult.model_validate(
            {
                "dispositions": [{"item_id": "rem:r1:1", "action": "skip", "reason": "x"}],
                "parts": [],
            }
        )
    ]
    await tl.submit(_reminder())
    await tl.drain()

    assert len(tl.compose.calls) == 2
    assert "broke a rule" in str(tl.compose.calls[1][-1].content)
    [message] = await tl.ledger()
    assert message.degraded is False


async def test_a_composer_that_breaks_the_contract_twice_gets_the_plain_render_sent(
    tl: OutboxTimeline,
) -> None:
    bad = ComposeResult.model_validate({"dispositions": [], "parts": []})
    tl.compose.script = [bad, bad]
    await tl.submit(_reminder())
    await tl.drain()

    [message] = await tl.ledger()
    assert message.degraded is True
    assert message.parts[0] == "Standup\nJoin now"
    assert tl.sinks.analytics[0].degraded is True


async def test_a_chat_app_that_skips_the_message_fails_the_item_and_logs_it(
    tl: OutboxTimeline,
) -> None:
    tl.sinks.bot_result = OutboundResult.SKIPPED
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_reminder(owner=None))
    await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.FAILED
    [message] = await tl.ledger()
    assert message.state is MessageState.FAILED
    assert tl.sinks.analytics == []
    assert tl.graph.writes == []
    assert tl.world.saved == {}


async def test_a_broker_that_comes_back_is_retried_and_the_message_goes_out_once(
    tl: OutboxTimeline,
) -> None:
    tl.sinks.bot_result = OutboundResult.BROKER_UNAVAILABLE
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_reminder(owner=None))
    await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.QUEUED
    assert tl.world.saved == {}

    tl.sinks.bot_result = OutboundResult.PUBLISHED
    await tl.at(5)
    await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.SENT
    assert tl.world.saved == {"tg-dm": ["Standup: said"]}
    assert sorted(m.state for m in await tl.ledger()) == [MessageState.FAILED, MessageState.SENT]


async def test_a_broker_that_stays_down_gets_the_message_in_the_app_instead_of_failing_it(
    tl: OutboxTimeline,
) -> None:
    tl.sinks.bot_result = OutboundResult.BROKER_UNAVAILABLE
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_reminder(owner=None))
    for minute in range(8):
        await tl.at(minute)
        await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.SENT
    assert tl.sinks.ws == [("web-1", "Standup: said")]
    assert tl.world.saved == {"web-1": ["Standup: said"]}


async def test_a_publish_that_may_have_reached_the_broker_is_never_resent_under_new_words(
    tl: OutboxTimeline,
) -> None:
    tl.sinks.bot_result = OutboundResult.FAILED
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_reminder(owner=None))
    for minute in range(8):
        await tl.at(minute)
        await tl.drain()

    assert len(tl.sinks.bot) == 1
    [item] = await tl.items()
    assert item.state is ItemState.FAILED
    assert item.failure is ItemFailure.TRANSPORT_FAILED


async def test_a_message_a_down_broker_refused_is_told_again_within_minutes_whatever_its_subjects(
    tl: OutboxTimeline,
) -> None:
    await _held_overnight(tl, "run-1", "run-2")
    await tl.active_on(ConversationSource.TELEGRAM)
    tl.sinks.bot_result = OutboundResult.BROKER_UNAVAILABLE
    await tl.at(1400)
    await tl.drain()
    assert await _states(tl) == dict.fromkeys(("run-1", "run-2"), ItemState.QUEUED)

    tl.sinks.bot_result = OutboundResult.PUBLISHED
    await tl.at(1402)
    await tl.drain()

    assert await _states(tl) == dict.fromkeys(("run-1", "run-2"), ItemState.SENT)
    assert len(tl.sinks.bot) == 2
    assert tl.sinks.bot[-1][1] == ["Inbox check: said", "Inbox check: said"]


async def test_a_photo_a_chat_app_refuses_does_not_undo_the_text_that_was_sent(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)
    photo = OutboundAttachment(
        url="https://cdn.example.com/1.jpg", filename="1.jpg", caption="Step 1"
    )

    async def refuse(*_: object, **__: object) -> bool:
        return False

    await _park_queued(tl, _browser_notice("done", NoticeOutcome.INFO))
    await _park_queued(tl, _browser_notice("shot", NoticeOutcome.INFO, artifacts=[photo]))
    with patch(f"{DELIVER}.publish_outbound_photo", refuse):
        await flush_subject(USER, "job-1")

    assert {i.state for i in await tl.items()} == {ItemState.SENT}
    [message] = await tl.ledger()
    assert message.state is MessageState.SENT
    assert tl.world.saved == {"tg-dm": ["Browser task: said"]}
    assert [thread for thread, _, _ in tl.graph.writes] == ["tg-dm"]
    assert ("telegram", ["Step 1"]) in tl.sinks.bot
    thread = str(tl.graph.threads["tg-dm"][-1].content)
    assert "[File not delivered: 1.jpg]" in thread
    assert "Step 1" in thread
    assert "Attached file" not in thread


async def test_two_flushers_on_one_queued_item_send_one_message(tl: OutboxTimeline) -> None:
    await _park_queued(tl, _reminder(owner=None))

    await asyncio.gather(flush_subject(USER, "r1:1"), flush_subject(USER, "r1:1"))

    assert len(await tl.ledger()) == 1
    assert len(tl.compose.calls) == 1
    assert len(tl.sinks.bot) + len(tl.sinks.ws) == 1


def _browser_notice(
    report_id: str,
    outcome: NoticeOutcome,
    *,
    owner: str = "tg-dm",
    subject_id: str = "job-1",
    minutes: float = 0,
    **overrides: object,
) -> NoticeReport:
    fields: dict[str, object] = {
        "report_id": report_id,
        "recipient": USER,
        "producer": ProducerKind.BROWSER,
        "subject": Subject(
            kind=SubjectKind.BROWSER_JOB,
            id=subject_id,
            owner_conversation_id=owner,
            label="Browser task",
            merge=SubjectMerge.REPLACE,
        ),
        "occurred_at": T0 + timedelta(minutes=minutes),
        "initiative": Initiative.ASKED,
        "outcome": outcome,
        "facts": [f"fact of {report_id}"],
    }
    return NoticeReport.model_validate({**fields, **overrides})


def _step_photo(n: int, *, owner: str = "tg-dm") -> NoticeReport:
    photo = OutboundAttachment(
        url=f"https://cdn.example.com/{n}.jpg",
        filename=f"browser-step-{n}.jpg",
        caption=f"Step {n}",
    )
    return _browser_notice(
        f"browser:job-1:progress:{n}",
        NoticeOutcome.PROGRESS,
        owner=owner,
        minutes=n / 10,
        artifacts=[photo],
    )


async def test_b18_twelve_browser_steps_nobody_watches_leave_the_final_result_only(
    tl: OutboxTimeline,
) -> None:
    for n in range(1, 13):
        await tl.at(n / 10)
        await tl.submit(_step_photo(n))
    await tl.drain()

    items = await tl.items()
    assert {(i.state, i.drop_reason) for i in items} == {
        (ItemState.DROPPED, DropReason.NOT_WATCHING)
    }
    assert len(items) == 12
    assert await tl.ledger() == []
    assert (tl.sinks.bot, tl.sinks.files, tl.sinks.ws) == ([], [], [])

    await tl.at(3)
    await tl.submit(
        _run("final", OutcomeState.DONE, subject_id="ask-1", initiative=Initiative.ASKED)
    )
    await tl.drain()

    [message] = await tl.ledger()
    assert message.report_ids == ["final"]
    assert len(tl.sinks.bot) == 1
    assert tl.sinks.files == []


async def test_b18_a_user_watching_live_is_shown_each_step_as_a_photo_without_a_model_call(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)
    for n in range(1, 4):
        await tl.at(n / 10)
        await tl.submit(_step_photo(n))
        await tl.drain()

    assert tl.sinks.files == [
        ("telegram", f"https://cdn.example.com/{n}.jpg", f"Step {n}") for n in (1, 2, 3)
    ]
    assert tl.sinks.bot == []
    assert tl.compose.calls == []
    assert [m.parts for m in await tl.ledger()] == [[], [], []]


async def test_b18_a_user_who_stopped_watching_stops_being_shown_steps(tl: OutboxTimeline) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.at(1)
    await tl.submit(_step_photo(1))
    await tl.drain()
    await tl.at(1 + LIVE_WATCH_WINDOW_SECONDS / 60 + 1)
    await tl.submit(_step_photo(2))
    await tl.drain()

    assert [f[1] for f in tl.sinks.files] == ["https://cdn.example.com/1.jpg"]
    states = {i.report_id: i.drop_reason for i in await tl.items()}
    assert states["browser:job-1:progress:2"] is DropReason.NOT_WATCHING


async def test_b19_a_handoff_while_the_user_is_away_is_timely_and_goes_to_the_dm_that_asked(
    tl: OutboxTimeline,
) -> None:
    handoff = _browser_notice(
        "browser:job-1:handoff:h1",
        NoticeOutcome.NEEDS_YOU,
        subject_id="job-1:handoff:h1",
        facts=["Sign in to finish.", "Open the live browser: https://live.example.com/x"],
        valid_until=T0 + timedelta(minutes=10),
    )
    await tl.submit(handoff)
    await tl.drain()

    [message] = await tl.ledger()
    assert (message.max_class, message.destination_basis) == (UrgencyClass.TIMELY, "owner_chat")
    assert [source for source, _ in tl.sinks.bot] == ["telegram"]
    assert tl.sinks.bot_ttls == [OUTBOUND_TTL_SECONDS_DEFAULT]
    assert "Open the live browser" in json.dumps(tl.compose.context)


async def test_b19_a_handoff_that_expires_before_it_can_be_told_is_recorded_not_sent(
    tl: OutboxTimeline,
) -> None:
    handoff = _browser_notice(
        "browser:job-1:handoff:h1",
        NoticeOutcome.NEEDS_YOU,
        subject_id="job-1:handoff:h1",
        valid_until=T0 + timedelta(minutes=10),
    )
    await tl.submit(handoff)
    await tl.at(11)
    await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.EXPIRED)
    assert await tl.ledger() == []
    assert tl.compose.calls == []


async def test_h1_an_unsolicited_notice_for_a_user_active_in_a_group_never_goes_into_the_group(
    tl: OutboxTimeline,
) -> None:
    tl.world.conversations["tg-group"] = "telegram"
    tl.world.sessions["tg-group"] = ("telegram", "tg-1", "group-chat-9")
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_reminder(owner="tg-group", initiative=Initiative.SELF_INITIATED))
    await tl.drain()

    assert tl.sinks.bot_destinations == ["tg-1"]
    assert "tg-group" not in tl.world.saved
    assert "tg-group" not in {thread for thread, _, _ in tl.graph.writes}
    [message] = await tl.ledger()
    assert message.conversation_id == "tg-dm"


async def test_h2_a_browser_run_asked_for_in_a_group_shows_its_steps_and_handoff_only_in_the_dm(
    tl: OutboxTimeline,
) -> None:
    tl.world.conversations["tg-group"] = "telegram"
    tl.world.sessions["tg-group"] = ("telegram", "tg-1", "group-chat-9")
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_step_photo(1, owner="tg-group"))
    await tl.submit(
        _browser_notice(
            "browser:job-1:handoff:h1",
            NoticeOutcome.NEEDS_YOU,
            owner="tg-group",
            subject_id="job-1:handoff:h1",
            facts=["Open the live browser: https://live.example.com/x"],
            minutes=1,
        )
    )
    await tl.drain()

    assert tl.sinks.bot_destinations == ["tg-1"]
    assert tl.sinks.files == [("telegram", "https://cdn.example.com/1.jpg", "Step 1")]
    assert {m.conversation_id for m in await tl.ledger()} == {"tg-dm"}
    assert "tg-group" not in tl.world.saved
    assert tl.sinks.ws == []


def _artifact(path: str = "out/report.pdf", **overrides: object) -> NoticeReport:
    fields: dict[str, object] = {
        "report_id": f"artifact:tg-dm:{path}:1.0",
        "recipient": USER,
        "producer": ProducerKind.ARTIFACT,
        "subject": Subject(
            kind=SubjectKind.ASK,
            id=f"tg-dm:artifact:{path}",
            owner_conversation_id="tg-dm",
            label=path,
        ),
        "occurred_at": T0,
        "initiative": Initiative.ASKED,
        "outcome": NoticeOutcome.INFO,
        "artifacts": [
            OutboundAttachment(conversation_id="tg-dm", path=path, filename=path.rsplit("/", 1)[-1])
        ],
    }
    return NoticeReport.model_validate({**fields, **overrides})


async def test_a_file_the_agent_writes_reaches_the_bot_user_by_reference_with_no_words(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_artifact())
    await tl.drain()

    assert tl.sinks.files == [("telegram", "out/report.pdf", None)]
    assert (tl.sinks.bot, tl.compose.calls) == ([], [])
    assert [thread for thread, _, _ in tl.graph.writes] == ["tg-dm"]
    assert "[Attached file: report.pdf (artifact out/report.pdf)]" in str(
        tl.graph.threads["tg-dm"][-1].content
    )
    [message] = await tl.ledger()
    assert (message.state, message.parts) == (MessageState.SENT, [])
    assert tl.sinks.file_parts == [(message.compose_attempt_id, 1)]


async def test_a_file_a_chat_app_refuses_fails_the_item_loudly(tl: OutboxTimeline) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)

    async def refuse(*_: object, **__: object) -> bool:
        return False

    with patch(f"{DELIVER}.publish_outbound_file", refuse):
        await tl.submit(_artifact())
        await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.FAILED
    assert tl.graph.threads == {}


async def _link_discord(tl: OutboxTimeline, first_contact: list[str] | None = None) -> None:
    """Complete a discord link for the user, who is on the web, with the outbox real and only the link write doubled."""
    tl.world.link("discord", "dc-1")
    tl.world.dm("discord", "dc-dm")
    await tl.active_on(ConversationSource.WEB)
    link = PlatformLinkResult(
        status="linked",
        platform="discord",
        platform_user_id="dc-1",
        connected_at="2026-11-10T09:00:00Z",
        is_new_link=True,
    )
    with (
        patch.object(PlatformLinkService, "link_account", AsyncMock(return_value=link)),
        patch("app.services.platform_link_completion.schedule_account_sync"),
        patch("app.services.platform_link_completion.capture"),
        patch(
            "app.services.platform_link_completion.complete_onboarding_on_platform_link",
            AsyncMock(),
        ),
    ):
        await complete_platform_link(USER, "discord", "dc-1", first_contact=first_contact)
    await tl.drain()


async def test_i1_a_first_contact_after_linking_is_the_prerendered_bubbles_in_the_linked_dm(
    tl: OutboxTimeline,
) -> None:
    bubbles = ["Hey Aryan, I'm with you on Discord now.", "Tell me one thing off your plate."]
    await _link_discord(tl, bubbles)

    assert tl.sinks.bot == [("discord", bubbles)]
    assert tl.sinks.bot_destinations == ["dc-1"]
    assert tl.sinks.bot_ttls == [OUTBOUND_TTL_SECONDS_GREETING]
    assert tl.compose.calls == []
    [message] = await tl.ledger()
    assert message.destination_basis == "requested_channel"
    assert message.conversation_id == "dc-dm"
    assert [i.state for i in await tl.items()] == [ItemState.SENT]
    assert tl.world.saved["dc-dm"] == bubbles


async def test_i1_a_new_link_without_a_first_contact_is_the_connected_confirmation(
    tl: OutboxTimeline,
) -> None:
    await _link_discord(tl)

    [(platform, [text])] = tl.sinks.bot
    assert platform == "discord"
    assert "Your Discord account is linked." in text
    assert tl.compose.calls == []
    assert tl.sinks.ws == []


async def _park_queued(tl: OutboxTimeline, report: NoticeReport | RunReport) -> None:
    """Leave a report queued but untold, as a flusher that has not run yet would."""
    from app.db.repositories.outbox_items import outbox_items_repository
    from app.services.outbox.policy import decide

    stored = await outbox_items_repository.insert_if_new(
        report, expires_at=tl.clock.now() + timedelta(days=1)
    )
    assert stored.created
    decision = decide(report, None)
    await outbox_items_repository.queue(
        USER, report.report_id, urgency=decision.urgency, mode=decision.mode
    )


# ---------------------------------------------------------------------------
# Executor, workflow and tracked-todo results, reported by the real run builders
# ---------------------------------------------------------------------------


def _executor_run(
    owner: str = "web-1", *, task_id: str = "task-1", stream_id: str = "s1", **fields: Any
) -> ExecutorRun:
    return ExecutorRun(
        stream_id=stream_id,
        conversation_id=owner,
        user=AuthenticatedUser(user_id=USER),
        kind=RunKind.LIVE,
        task_id=task_id,
        user_message_id=None,
        request_excerpt="send priya the invoice",
        **fields,
    )


def _workflow_run(
    owner: str = "wf-chat",
    *,
    stream_id: str = "w1",
    notify: bool = True,
    execution_id: str = "exec-1",
) -> ExecutorRun:
    return _executor_run(
        owner,
        task_id=None,
        stream_id=stream_id,
        workflow_id="wf-1",
        workflow_title="Morning briefing",
        workflow_execution_id=execution_id,
        workflow_notify_on_completion=notify,
    )


def _filed(outcome: OutcomeState, *, result: str = "Invoice 42 went to Priya.", **fields: Any):
    return OutcomeReview(
        outcome,
        None,
        FinishTaskArgs(
            result=result,
            outcome=outcome,
            facts=[ReportFact(text="Sent the invoice", kind=FactKind.DID, source_call_ids=["c1"])],
            **fields,
        ),
    )


async def _report(tl: OutboxTimeline, run: ExecutorRun, outcome: RunOutcome) -> RunReport:
    report = run_report(run, outcome)
    await tl.submit(report)
    await tl.drain()
    return report


def _told(tl: OutboxTimeline) -> dict[str, Any]:
    """Return the one item the composer was shown last, as the model saw it."""
    [item] = tl.compose.context["items"]
    return item


async def test_a1_a_quick_task_on_web_is_one_message_in_the_conversation_it_was_asked_in(
    tl: OutboxTimeline,
) -> None:
    await tl.focus_on(ConversationSource.WEB)

    await _report(tl, _executor_run("web-1"), finished_outcome(_filed(OutcomeState.DONE), "x"))

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("in_app", "active_in_app")
    assert (message.conversation_id, message.recorded_in) == ("web-1", ["web-1"])
    assert (message.mode.value, message.max_class) == ("answer", UrgencyClass.ROUTINE)
    assert [c for c, _ in tl.sinks.ws] == ["web-1"] and tl.sinks.bot == []
    assert _told(tl)["result"] == "Invoice 42 went to Priya."
    assert _told(tl)["subject"] == "send priya the invoice"


async def test_a2_the_same_on_whatsapp_is_one_message_in_that_chat(tl: OutboxTimeline) -> None:
    await tl.active_on(ConversationSource.WHATSAPP)

    await _report(tl, _executor_run("wa-dm"), finished_outcome(_filed(OutcomeState.DONE), "x"))

    [message] = await tl.ledger()
    assert (message.destination, message.recorded_in) == ("chat_app", ["wa-dm"])
    assert [source for source, _ in tl.sinks.bot] == ["whatsapp"] and tl.sinks.ws == []


async def test_a8_an_executor_that_files_no_report_is_unverified_never_done(
    tl: OutboxTimeline,
) -> None:
    problem = "the run ended without a finish_task report that declares an outcome"
    await tl.active_on(ConversationSource.WEB)

    await _report(
        tl, _executor_run(), finished_outcome(OutcomeReview(None, problem), "I think it worked")
    )

    told = _told(tl)
    assert told["report"]["outcome"] == "unverified"
    assert told["review_problem"] == problem
    assert told["how_to_say"] == OUTCOME_REPLY_SHAPES[OutcomeState.UNVERIFIED]
    assert told["must_say"] is True
    [message] = await tl.ledger()
    assert message.max_class is UrgencyClass.TIMELY


async def test_a9_a_sent_email_with_no_write_behind_it_is_unverified(tl: OutboxTimeline) -> None:
    problem = "done was declared but no work call succeeded"
    review = OutcomeReview(OutcomeState.DONE, problem, _filed(OutcomeState.DONE).report)
    await tl.active_on(ConversationSource.WEB)

    await _report(tl, _executor_run(), finished_outcome(review, "x"))

    told = _told(tl)
    assert (told["report"]["outcome"], told["review_problem"]) == ("unverified", problem)
    assert told["report"]["facts"][0]["text"] == "Sent the invoice"


async def test_a10_a_conditional_task_with_nothing_to_do_is_still_told_to_the_user_who_asked(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.WEB)
    review = _filed(OutcomeState.NO_ACTION_NEEDED, result="Nothing urgent in your inbox.")

    await _report(tl, _executor_run(), finished_outcome(review, "x"))

    assert _told(tl)["must_say"] is True
    assert _told(tl)["how_to_say"] == OUTCOME_REPLY_SHAPES[OutcomeState.NO_ACTION_NEEDED]
    [message] = await tl.ledger()
    assert message.state is MessageState.SENT


async def test_a11_two_of_three_emails_sent_is_partial_and_timely(tl: OutboxTimeline) -> None:
    await tl.active_on(ConversationSource.WEB)
    review = _filed(OutcomeState.PARTIAL)
    partial = review.report.model_copy(
        update={
            "facts": [
                *review.report.facts,
                ReportFact(text="The email to Sam bounced", kind=FactKind.NOT_DONE),
            ]
        }
    )

    await _report(
        tl,
        _executor_run(),
        finished_outcome(OutcomeReview(OutcomeState.PARTIAL, None, partial), "x"),
    )

    assert [f["kind"] for f in _told(tl)["report"]["facts"]] == ["did", "not_done"]
    [message] = await tl.ledger()
    assert message.max_class is UrgencyClass.TIMELY


async def test_a_failed_run_is_told_with_its_reason_and_never_its_raw_error(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.WEB)

    await _report(tl, _executor_run(), failed_outcome("RuntimeError"))

    told = _told(tl)
    assert told["report"]["failure"] == {"reason": "crash", "recovery": "user_can_rerun"}
    assert told["result"] == ""
    assert "RuntimeError" not in json.dumps(tl.compose.context)


async def test_a13_tell_me_on_slack_when_done_asked_on_web_alerts_slack_only(
    tl: OutboxTimeline,
) -> None:
    tl.world.link("slack", "sl-1")
    tl.world.dm("slack", "sl-dm")
    await tl.active_on(ConversationSource.WEB)
    run = _executor_run(delivery_policy=DeliveryPolicy(channel=ConversationSource.SLACK))

    await _report(tl, run, finished_outcome(_filed(OutcomeState.DONE), "x"))

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("chat_app", "requested_channel")
    assert (message.conversation_id, message.recorded_in) == ("sl-dm", ["sl-dm", "web-1"])
    assert [source for source, _ in tl.sinks.bot] == ["slack"]
    assert tl.sinks.ws == []
    assert tl.world.unread == {"web-1"}
    assert "requested_channel_unavailable" not in tl.compose.context


async def test_a13_a_requested_chat_app_the_user_has_not_linked_is_said_so_and_the_user_is_told_where_they_are(
    tl: OutboxTimeline,
) -> None:
    await tl.focus_on(ConversationSource.WEB)
    run = _executor_run(delivery_policy=DeliveryPolicy(channel=ConversationSource.DISCORD))

    await _report(tl, run, finished_outcome(_filed(OutcomeState.DONE), "x"))

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("in_app", "active_in_app")
    assert tl.compose.context["requested_channel_unavailable"] == "discord"


async def test_a_requested_chat_app_the_user_switched_off_is_not_used(tl: OutboxTimeline) -> None:
    tl.world.notification_channel_prefs = {"whatsapp": False}
    await tl.focus_on(ConversationSource.WEB)
    run = _executor_run(delivery_policy=DeliveryPolicy(channel=ConversationSource.WHATSAPP))

    await _report(tl, run, finished_outcome(_filed(OutcomeState.DONE), "x"))

    assert tl.sinks.bot == []
    assert tl.compose.context["requested_channel_unavailable"] == "whatsapp"


async def test_b1_a_workflow_result_is_the_users_own_schedule_told_whole_where_they_are(
    tl: OutboxTimeline,
) -> None:
    tl.world.app_chat("wf-chat")
    await tl.active_on(ConversationSource.TELEGRAM)
    briefing = "Needs you\n- Priya: pitch deck, by Fri"

    await _report(
        tl,
        _workflow_run(),
        finished_outcome(_filed(OutcomeState.DONE, result=briefing), "x"),
    )

    [message] = await tl.ledger()
    assert (message.conversation_id, message.recorded_in) == ("tg-dm", ["tg-dm", "wf-chat"])
    assert tl.world.unread == {"wf-chat"}
    assert (_told(tl)["result"], _told(tl)["must_say"]) == (briefing, True)
    assert (message.mode.value, tl.sinks.analytics[0].producer) == ("answer", "workflow")


async def test_b15_a_morning_briefing_is_one_message_with_everything_in_it(
    tl: OutboxTimeline,
) -> None:
    tl.world.app_chat("wf-chat")
    tl.clock.current = T0.replace(hour=8)
    briefing = "Today: standup 9:30; dentist 3pm; invoice 42 due Friday."

    await _report(
        tl, _workflow_run(), finished_outcome(_filed(OutcomeState.DONE, result=briefing), "x")
    )

    assert len(await tl.ledger()) == 1
    assert _told(tl)["result"] == briefing


async def test_b16_a_run_reported_twice_is_one_message(tl: OutboxTimeline) -> None:
    tl.world.linked.clear()
    run = _executor_run()
    outcome = finished_outcome(_filed(OutcomeState.DONE), "x")

    await _report(tl, run, outcome)
    await _report(tl, run, outcome)

    assert len(await tl.ledger()) == 1
    assert len(await tl.items()) == 1
    assert len(tl.compose.calls) == 1


async def test_b17_a_muted_workflow_that_succeeds_is_recorded_and_not_told(
    tl: OutboxTimeline,
) -> None:
    tl.world.app_chat("wf-chat")

    await _report(tl, _workflow_run(notify=False), finished_outcome(_filed(OutcomeState.DONE), "x"))

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.USER_MUTED)


async def test_the_judge_finding_an_update_moot_records_it_and_keeps_the_why(
    tl: OutboxTimeline,
) -> None:
    report = _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED)
    tl.judge.verdicts["run-1"] = verdict(
        relevance=Relevance.MOOT,
        not_worth_probability=0.97,
        reason="the user said they paid it themselves",
    )

    await tl.submit(report)
    await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.MOOT)
    assert item.judgement is not None and item.judgement.verdict is not None
    assert item.judgement.verdict.reason == "the user said they paid it themselves"
    assert await tl.ledger() == []
    assert tl.sinks.bot == [] and tl.sinks.ws == []


def _reasoned_moot(tl: OutboxTimeline, confidence: float) -> JudgeVerdict:
    return build_verdict(
        answers_from_reasoning(
            ReasoningAnswer(
                urgency="routine",
                deadline="none",
                relevance="moot",
                sensitivity="none",
                moment="ok",
                authenticity="genuine",
                worth_telling="no",
                worth_telling_confidence=confidence,
                within_minutes="no",
                before_checkin="no",
                security_notice="no",
                wait_for_run=None,
                reason="the occasion seems to have passed",
                relevance_ref=None,
                same_fact_key="the-brief",
                corrects=None,
                valid_until=None,
                topics=[],
                rules_applied=[],
            )
        ),
        decided_by=JudgePass.REASONING,
        decisions_confidence=0.08,
        now=tl.clock.current,
        clock=user_clock(AuthenticatedUser(user_id=USER)),
        offered_runs=frozenset(),
    )


@pytest.mark.parametrize(
    ("confidence", "state"), [(0.08, ItemState.SENT), (0.97, ItemState.DROPPED)]
)
async def test_the_users_own_item_is_dropped_on_a_reasoning_no_only_when_it_was_sure(
    tl: OutboxTimeline, confidence: float, state: ItemState
) -> None:
    """Regression: replay round 6 dropped a scheduled brief as moot at a reasoning confidence of 0.08."""
    tl.world.app_chat("web-1")
    tl.judge.verdicts["run-1"] = _reasoned_moot(tl, confidence)

    await tl.submit(_run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED))
    await tl.drain()

    assert await _states(tl) == {"run-1": state}


async def test_an_answer_the_judge_calls_known_is_told_when_the_ledger_holds_no_telling(
    tl: OutboxTimeline,
) -> None:
    """Regression: an asked todo's result was dropped as already known with nothing sent."""
    tl.world.app_chat("web-1")
    tl.judge.verdicts["run-1"] = verdict(
        relevance=Relevance.ALREADY_KNOWN,
        not_worth_probability=0.97,
        reason="GAIA already confirmed it",
    )

    await tl.submit(_run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED))
    await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.SENT
    assert len(await tl.ledger()) == 1


async def test_an_answer_the_judge_calls_known_is_recorded_once_the_ledger_shows_it_told(
    tl: OutboxTimeline,
) -> None:
    tl.world.app_chat("web-1")
    await tl.submit(_run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED))
    await tl.drain()
    tl.judge.verdicts["run-2"] = verdict(
        relevance=Relevance.ALREADY_KNOWN, not_worth_probability=0.97
    )

    await tl.at(5)
    await tl.submit(_run("run-2", OutcomeState.DONE, minutes=5, initiative=Initiative.ASKED))
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT, "run-2": ItemState.DROPPED}


async def test_a_daily_workflows_repeat_failure_the_judge_calls_a_duplicate_is_recorded(
    tl: OutboxTimeline,
) -> None:
    """Regression: a scheduled summary's day-3, 4 and 5 failures each went out, every one judged a duplicate."""
    tl.world.app_chat("wf-chat")
    monday = _workflow_run(stream_id="w1", execution_id="exec-1")
    tuesday = _workflow_run(stream_id="w2", execution_id="exec-2")
    await _report(tl, monday, failed_outcome(None))
    tl.judge.verdicts["wf:wf-1:exec-2:w2"] = verdict(
        relevance=Relevance.DUPLICATE, not_worth_probability=0.6
    )

    await tl.at(5)
    await _report(tl, tuesday, failed_outcome(None))

    assert await _states(tl) == {
        "wf:wf-1:exec-1:w1": ItemState.SENT,
        "wf:wf-1:exec-2:w2": ItemState.DROPPED,
    }
    assert len(await tl.ledger()) == 1


async def test_the_same_fact_reported_three_times_is_told_once(tl: OutboxTimeline) -> None:
    """Regression: a same-day cutoff told once went out twice more, each judged a duplicate with a deadline."""
    tl.world.app_chat("web-1")
    key = "desk-delivery-cutoff"
    tl.judge.verdicts["c1"] = verdict(
        urgency=UrgencyClass.TIMELY, deadline=Deadline.WITHIN_TODAY, same_fact_key=key
    )
    for repeat in ("c2", "c3"):
        tl.judge.verdicts[repeat] = verdict(
            urgency=UrgencyClass.TIMELY,
            deadline=Deadline.WITHIN_TODAY,
            relevance=Relevance.DUPLICATE,
            not_worth_probability=1.0,
            same_fact_key=key,
        )

    for minute, report_id in ((0, "c1"), (15, "c2"), (30, "c3")):
        report = _run(
            report_id,
            OutcomeState.DONE,
            subject_id=report_id,
            minutes=minute,
            initiative=Initiative.ASKED,
        )
        await _told_at(tl, report, minute)

    assert await _states(tl) == {
        "c1": ItemState.SENT,
        "c2": ItemState.DROPPED,
        "c3": ItemState.DROPPED,
    }
    assert len(await tl.ledger()) == 1


def _judge_repeats_of_told_facts(
    key: str, *, told_twice: int = 2
) -> Callable[[OutboxReport], Awaitable[JudgeVerdict]]:
    """Return a Judge that reads the ledger: new until the fact has been told told_twice times, then a repeat."""

    async def judge(report: OutboxReport) -> JudgeVerdict:
        told = await outbox_items_repository.list_told_of_fact(
            USER, key, since=T0 - timedelta(days=1), limit=10
        )
        repeat = len(told) >= told_twice
        return verdict(
            urgency=UrgencyClass.TIMELY,
            deadline=Deadline.WITHIN_TODAY,
            same_fact_key=key,
            relevance=Relevance.DUPLICATE if repeat else Relevance.NEW,
            not_worth_probability=1.0 if repeat else 0.0,
        )

    return judge


async def test_a_report_of_a_fact_still_being_told_is_judged_after_it_and_told_no_more(
    tl: OutboxTimeline,
) -> None:
    """Regression: a same-fact report arriving while an earlier one composed was judged new and told twice, out of order."""
    tl.world.app_chat("web-1")
    key = "desk-delivery-cutoff"
    reports = {
        report_id: _run(
            report_id,
            OutcomeState.DONE,
            subject_id=report_id,
            minutes=minute,
            initiative=Initiative.ASKED,
        )
        for minute, report_id in ((0, "c1"), (15, "c2"), (30, "c3"))
    }
    judged: list[str] = []
    ledger_judge = _judge_repeats_of_told_facts(key)

    async def judge(report: OutboxReport) -> JudgeVerdict:
        judged.append(report.report_id)
        return await ledger_judge(report)

    async def intake(report_id: str) -> str:
        return await outbox_intake({"job_try": 1}, reports[report_id].model_dump(mode="json"), True)

    with patch("app.services.outbox.intake.judge_report", judge):
        await tl.at(0)
        await intake("c1")
        await tl.at(15)
        tl.compose.started.clear()
        tl.compose.gate = asyncio.Event()
        slow = asyncio.create_task(intake("c2"))
        await tl.compose.started.wait()
        await tl.at(30)
        later = asyncio.create_task(intake("c3"))
        await asyncio.sleep(0.2)
        assert judged == ["c1", "c2"]
        tl.compose.gate.set()
        await asyncio.gather(slow, later)

    assert await _states(tl) == {
        "c1": ItemState.SENT,
        "c2": ItemState.SENT,
        "c3": ItemState.DROPPED,
    }
    assert len(await tl.ledger()) == 2


async def test_a_later_report_takes_in_the_earlier_one_still_received_first(
    tl: OutboxTimeline,
) -> None:
    tl.world.app_chat("web-1")
    key = "desk-delivery-cutoff"
    first, second = (
        _run(
            report_id,
            OutcomeState.DONE,
            subject_id=report_id,
            minutes=minute,
            initiative=Initiative.ASKED,
        )
        for minute, report_id in ((0, "c2"), (1, "c3"))
    )
    await tl.at(0)
    await outbox_items_repository.insert_if_new(first, expires_at=T0 + timedelta(days=30))
    await tl.at(1)

    with patch(
        "app.services.outbox.intake.judge_report", _judge_repeats_of_told_facts(key, told_twice=1)
    ):
        await outbox_intake({"job_try": 1}, second.model_dump(mode="json"), True)

    assert await _states(tl) == {"c2": ItemState.SENT, "c3": ItemState.DROPPED}
    assert len(await tl.ledger()) == 1


async def _drop_reasons(tl: OutboxTimeline, user_id: str) -> dict[str, str | None]:
    rows = await tl.db[ITEMS_COLLECTION].find({"user_id": user_id}).to_list(None)
    return {row["report_id"]: row.get("drop_reason") or row["state"] for row in rows}


async def test_held_items_of_a_user_who_no_longer_exists_are_dropped_not_retried_forever(
    tl: OutboxTimeline,
) -> None:
    """Regression: every flush for a deleted user raised OutboxUserNotFoundError and was retried to exhaustion."""
    await _held_overnight(tl, "run-1", "run-2")
    tl.world.user_id = "6812f0b3c9a14e2b7d5a9999"
    await tl.at(1400)

    assert await outbox_flush({"job_try": 1}, USER) == 0

    assert await _drop_reasons(tl, USER) == {
        "run-1": DropReason.USER_GONE.value,
        "run-2": DropReason.USER_GONE.value,
    }
    assert await outbox_flush({"job_try": 1}, USER) == 0


async def test_a_report_for_a_user_who_no_longer_exists_is_recorded_not_retried(
    tl: OutboxTimeline,
) -> None:
    gone = "6812f0b3c9a14e2b7d5a9999"
    report = _run("run-1", OutcomeState.DONE).model_copy(update={"recipient": gone})

    assert await outbox_intake({"job_try": 1}, report.model_dump(mode="json"), True) == "run-1"

    assert await _drop_reasons(tl, gone) == {"run-1": DropReason.USER_GONE.value}


async def test_a_watch_that_says_nothing_new_again_is_told_once(tl: OutboxTimeline) -> None:
    tl.world.app_chat("web-1")
    key = "table-watch-nothing-open"
    ends_tonight = {"urgency": UrgencyClass.TIMELY, "deadline": Deadline.BEFORE_NEXT_MORNING}
    tl.judge.verdicts["w1"] = verdict(**ends_tonight, same_fact_key=key)
    for repeat in ("w2", "w3"):
        tl.judge.verdicts[repeat] = verdict(
            **ends_tonight,
            relevance=Relevance.DUPLICATE,
            not_worth_probability=1.0,
            same_fact_key=key,
        )

    for minute, report_id in ((0, "w1"), (60, "w2"), (120, "w3")):
        watch = _run(
            report_id,
            OutcomeState.DONE,
            subject_id=report_id,
            minutes=minute,
            initiative=Initiative.USER_SCHEDULED,
        )
        await _told_at(tl, watch, minute)

    assert await _states(tl) == {
        "w1": ItemState.SENT,
        "w2": ItemState.DROPPED,
        "w3": ItemState.DROPPED,
    }
    assert len(await tl.ledger()) == 1


async def test_weaker_finds_of_a_daily_watch_the_judge_is_sure_are_known_are_not_told(
    tl: OutboxTimeline,
) -> None:
    """Regression: with no telling in the ledger, a watch's weaker listings were force-sent despite a 0.99 verdict."""
    tl.world.app_chat("web-1")
    for weaker in ("l2", "l3"):
        tl.judge.verdicts[weaker] = verdict(
            relevance=Relevance.ALREADY_KNOWN, not_worth_probability=0.99
        )

    for minute, report_id in ((0, "l1"), (30, "l2"), (60, "l3")):
        listing = _run(
            report_id,
            OutcomeState.DONE,
            subject_id=report_id,
            minutes=minute,
            initiative=Initiative.USER_SCHEDULED,
        )
        await _told_at(tl, listing, minute)

    assert await _states(tl) == {
        "l1": ItemState.SENT,
        "l2": ItemState.DROPPED,
        "l3": ItemState.DROPPED,
    }
    assert len(await tl.ledger()) == 1


async def test_a_repeat_the_judge_calls_a_duplicate_is_recorded_when_the_first_was_judged_with_no_key(
    tl: OutboxTimeline,
) -> None:
    """Regression: a buyer's second "are you there?" went out as an interrupt because the first, judged by the Decisions pass alone, had no key."""
    tl.world.app_chat("web-1")
    first = _run("o3", OutcomeState.DONE, subject_id="o3", initiative=Initiative.USER_SCHEDULED)
    again = _run(
        "o4", OutcomeState.DONE, subject_id="o4", minutes=1, initiative=Initiative.USER_SCHEDULED
    )
    ends_soon = {"urgency": UrgencyClass.TIMELY, "deadline": Deadline.WITHIN_1H}
    tl.judge.verdicts["o3"] = verdict(**ends_soon)
    tl.judge.verdicts["o4"] = verdict(
        **ends_soon,
        relevance=Relevance.DUPLICATE,
        not_worth_probability=1.0,
        same_fact_key=fact_key_of(first),
    )

    await _told_at(tl, first, 0)
    [sent] = await tl.items()
    await _told_at(tl, again, 1)

    assert sent.judgement is not None and sent.judgement.verdict is not None
    assert sent.judgement.verdict.same_fact_key == fact_key_of(first)
    assert await _states(tl) == {"o3": ItemState.SENT, "o4": ItemState.DROPPED}
    assert len(await tl.ledger()) == 1


async def test_a_check_of_the_users_watch_that_found_nothing_is_recorded_not_judged_or_told(
    tl: OutboxTimeline,
) -> None:
    """Regression: a table watch's "no tables yet" was judged new and told."""
    tl.world.app_chat("web-1")
    empty = system_notice(
        NoticeOccurrence(
            user_id=USER,
            producer=ProducerKind.TODO,
            subject_kind=SubjectKind.TODO_RUN,
            kind="table_watch",
            key="check1",
            label="Friday restaurant table watch",
            initiative=Initiative.USER_SCHEDULED,
        ),
        outcome=NoticeOutcome.NOTHING_NEW,
        facts=["Checked the booking site: no tables available for Friday."],
        display="No tables yet for Friday.",
    )

    await _told_at(tl, empty, 0)

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.NOTHING_NEW)
    assert tl.judge.asked == []
    assert await tl.ledger() == []


async def test_an_item_with_a_stated_cutoff_is_told_before_it_though_quiet_hours_start_later(
    tl: OutboxTimeline,
) -> None:
    """Regression: a 17:26 cutoff was bucketed to the start of quiet hours (22:00) and waited for the 18:00 check-in."""
    await attention_settings_repository.save(USER, AttentionSettings(max_unsolicited_per_day=1))
    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)
    cutoff = T0 + timedelta(hours=8, minutes=26)
    await tl.at(300)
    tl.judge.verdicts["run-2"] = build_verdict(
        answers_from_reasoning(
            ReasoningAnswer(
                urgency="routine",
                deadline="within_today",
                relevance="new",
                sensitivity="none",
                moment="ok",
                authenticity="genuine",
                worth_telling="yes",
                worth_telling_confidence=1.0,
                within_minutes="no",
                before_checkin="no",
                security_notice="no",
                wait_for_run=None,
                reason="same-day cutoff",
                relevance_ref=None,
                same_fact_key="cutoff",
                corrects=None,
                valid_until=cutoff,
                topics=[],
                rules_applied=[],
            )
        ),
        decided_by=JudgePass.REASONING,
        decisions_confidence=None,
        now=tl.clock.current,
        clock=user_clock(AuthenticatedUser(user_id=USER)),
        offered_runs=frozenset(),
    )
    await _told_at(tl, _routine("run-2", "todo-2", 300), 300)
    assert (await _states(tl))["run-2"] is ItemState.HELD

    await tl.at(495)
    await tl.drain()

    assert (await _states(tl))["run-2"] is ItemState.SENT
    sent_at = [message.sent_at for message in await tl.ledger() if "run-2" in message.report_ids]
    assert sent_at and all(at is not None and at <= cutoff for at in sent_at)


async def test_b17_a_muted_workflow_that_needs_the_user_is_told(tl: OutboxTimeline) -> None:
    tl.world.app_chat("wf-chat")
    await tl.active_on(ConversationSource.TELEGRAM)
    needs = _filed(OutcomeState.NEEDS_YOU)
    needs_you = needs.report.model_copy(
        update={
            "needs_you": ReportNeedsYou(kind=NeedsYouKind.CHOOSE, ask="Which invoice?", options=[])
        }
    )

    await _report(
        tl,
        _workflow_run(notify=False),
        finished_outcome(OutcomeReview(OutcomeState.NEEDS_YOU, None, needs_you), "x"),
    )

    [message] = await tl.ledger()
    assert message.max_class is UrgencyClass.TIMELY
    assert [source for source, _ in tl.sinks.bot] == ["telegram"]
    assert _told(tl)["report"]["needs_you"]["ask"] == "Which invoice?"


class TestATrackedTodoRunsReportsThroughTheOutbox:
    """The todo producer runs for real: its own attempts, its report, then the outbox."""

    TODO_ID = "6ab51f1ba7a1fcf0f00ab49a"

    def _todo(self) -> TodoDocument:
        return TodoDocument(
            id=self.TODO_ID,
            user_id=USER,
            title="Watch the staging deploy",
            recurrence="every_1h",
            labels=["gaia-tracked"],
        )

    async def _attempt(
        self, run_id: str, outcome: RunOutcome, result_type: str, *, runs_once: bool = True
    ) -> None:
        run = ExecutorRun(
            stream_id=run_id,
            conversation_id="todo-chat",
            user=AuthenticatedUser(user_id=USER),
            kind=RunKind.LIVE,
            task_id=f"task-{run_id}",
            user_message_id=None,
        )
        repo = MagicMock(get_by_id=AsyncMock(return_value=self._todo()))
        with (
            patch.object(trd, "todo_repository", repo),
            patch.object(trd, "record_run_finished", AsyncMock()),
            patch.object(trd, "record_executor_report", AsyncMock()),
        ):
            await deliver_todo_run_result(
                run,
                TodoRun(
                    todo_id=self.TODO_ID,
                    trigger_type=TriggerType.SCHEDULED_TODO,
                    runs_once=runs_once,
                ),
                outcome,
                outcome.result,
                result_type,
            )

    def _done(self, result: str) -> RunOutcome:
        return finished_outcome(_filed(OutcomeState.DONE, result=result), result)

    async def test_b21_an_attempt_that_fails_and_is_retried_tells_the_user_only_the_success(
        self, tl: OutboxTimeline
    ) -> None:
        await tl.active_on(ConversationSource.TELEGRAM)

        await self._attempt("run-1", failed_outcome("RuntimeError"), "error")
        await tl.drain()
        assert tl.arq.jobs == {} and await tl.items() == []

        await self._attempt("run-2", self._done("Deploy is green."), "final")
        await tl.drain()

        [message] = await tl.ledger()
        assert message.report_ids == [f"todo:{self.TODO_ID}:run-2"]
        assert _told(tl)["report"]["outcome"] == "done"

    async def test_b4_a_check_with_nothing_new_is_recorded_and_never_alerted(
        self, tl: OutboxTimeline
    ) -> None:
        nothing = finished_outcome(
            _filed(
                OutcomeState.NOTHING_NEW, scope=ReportScope(covered="inbox", complete=True, gaps=[])
            ),
            "x",
        )

        await self._attempt("run-1", nothing, "final", runs_once=False)
        await tl.drain()

        [item] = await tl.items()
        assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.NOTHING_NEW)
        assert await tl.ledger() == []

    async def test_what_earlier_runs_of_one_todo_were_told_comes_from_the_ledger(
        self, tl: OutboxTimeline
    ) -> None:
        await tl.active_on(ConversationSource.TELEGRAM)
        nothing = finished_outcome(
            _filed(
                OutcomeState.NOTHING_NEW, scope=ReportScope(covered="inbox", complete=True, gaps=[])
            ),
            "x",
        )
        await tl.at(0)
        await self._attempt("run-1", self._done("Deploy failed on migration 42."), "final")
        await tl.drain()
        await tl.at(60)
        await self._attempt("run-2", nothing, "final", runs_once=False)
        await tl.drain()

        await tl.at(120)
        await self._attempt("run-3", self._done("Deploy is green."), "final")
        await tl.drain()

        earlier = tl.compose.context["earlier_runs"][f"todo:{self.TODO_ID}:run-3"]
        assert [line.split(": ", 1)[1] for line in earlier] == [
            "told them: Watch the staging deploy: said",
            "kept quiet (nothing_new)",
        ]


async def test_a_requested_chat_app_outranks_the_dm_the_answer_would_go_back_to(
    tl: OutboxTimeline,
) -> None:
    tl.world.link("slack", "sl-1")
    tl.world.dm("slack", "sl-dm")
    run = _executor_run("wa-dm", delivery_policy=DeliveryPolicy(channel=ConversationSource.SLACK))

    await _report(tl, run, finished_outcome(_filed(OutcomeState.DONE), "x"))

    [message] = await tl.ledger()
    assert (message.destination_basis, message.conversation_id) == ("requested_channel", "sl-dm")
    assert [source for source, _ in tl.sinks.bot] == ["slack"]


async def test_a_judged_update_is_told_and_its_verdict_is_on_the_item(tl: OutboxTimeline) -> None:
    tl.judge.verdicts["rem:r1:1"] = verdict(
        urgency=UrgencyClass.INTERRUPT, sensitivity=Sensitivity.FINANCE
    )

    await tl.submit(_reminder())
    await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.SENT
    assert item.judgement is not None
    assert (item.judgement.sensitivity, item.judgement.judge_unavailable) == (
        Sensitivity.FINANCE,
        False,
    )
    assert len(await tl.ledger()) == 1


async def test_when_the_judge_is_unavailable_the_reminder_is_still_told_and_tagged(
    tl: OutboxTimeline,
) -> None:
    tl.judge.verdicts["rem:r1:1"] = None

    await tl.submit(_reminder())
    await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.SENT and item.urgency is UrgencyClass.INTERRUPT
    assert item.judgement is not None and item.judgement.judge_unavailable is True
    assert len(await tl.ledger()) == 1


async def _told_at(tl: OutboxTimeline, report: RunReport | NoticeReport, minutes: float) -> None:
    """Submit a report at a minute and let its intake, batch window included, run."""
    await tl.at(minutes)
    await tl.submit(report)
    await tl.drain()
    await tl.at(minutes + 1)
    await tl.drain()


def _routine(report_id: str, subject_id: str, minutes: float) -> RunReport:
    return _run(report_id, OutcomeState.DONE, subject_id=subject_id, minutes=minutes)


def _judged_routine(tl: OutboxTimeline, *report_ids: str, **overrides: object) -> None:
    for report_id in report_ids:
        tl.judge.verdicts[report_id] = verdict(urgency=UrgencyClass.ROUTINE, **overrides)


async def _states(tl: OutboxTimeline) -> dict[str, ItemState]:
    return {item.report_id: item.state for item in await tl.items()}


async def test_comms_reads_what_waits_why_and_until_when_and_what_was_decided(
    tl: OutboxTimeline,
) -> None:
    await _held_overnight(tl, "run-1")
    _judged_routine(tl, "run-2", relevance=Relevance.DUPLICATE, not_worth_probability=0.95)
    await _told_at(tl, _routine("run-2", "todo-9", 845), 845)

    view = describe_outbox(await read_outbox_overview(AuthenticatedUser(user_id=USER)))

    waiting = view.split("Waiting to be told:")[1].split("Latest decisions")[0]
    assert "[ref run-1]" in waiting and "waits for quiet hours, until" in waiting
    assert "not told, it repeated what was already said" in view
    assert "Unprompted updates allowed per day: 6" in view


async def test_an_update_the_user_asks_for_now_is_told_now_whatever_held_it(
    tl: OutboxTimeline,
) -> None:
    await _held_overnight(tl, "run-1")

    assert await send_now(USER, "run-1")
    await tl.at(842)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}
    assert len(await tl.ledger()) == 1


async def test_an_update_the_user_asks_to_hear_at_a_time_is_told_then_and_not_before(
    tl: OutboxTimeline,
) -> None:
    await _held_overnight(tl, "run-1")

    assert await tell_at(USER, "run-1", T0 + timedelta(minutes=900))
    await tl.at(899)
    await tl.drain()
    assert await _states(tl) == {"run-1": ItemState.HELD}

    await tl.at(900)
    await tl.drain()
    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_an_update_the_user_cancels_is_recorded_and_never_told(tl: OutboxTimeline) -> None:
    await _held_overnight(tl, "run-1")

    assert await cancel_update(USER, "run-1")
    await tl.at(1400)
    await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.USER_CANCELLED)
    assert await tl.ledger() == []


async def test_a_told_update_cannot_be_changed(tl: OutboxTimeline) -> None:
    await _held_overnight(tl, "run-1")
    await tl.at(1400)
    await tl.drain()

    assert not await cancel_update(USER, "run-1")
    assert not await send_now(USER, "run-1")


async def test_b2_an_update_in_quiet_hours_is_held_and_told_after_they_end(
    tl: OutboxTimeline,
) -> None:
    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 840), 840)

    assert await _states(tl) == {"run-1": ItemState.HELD}
    assert await tl.ledger() == []
    assert [event.reason for event in tl.sinks.held] == ["quiet_hours"]

    await tl.at(1400)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}
    [message] = await tl.ledger()
    assert message.sent_at == tl.clock.current


async def test_an_item_judged_across_the_end_of_quiet_hours_is_told_at_once_not_held_again(
    tl: OutboxTimeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a Judge that started in quiet hours and cited them held the item 20 minutes past their end."""
    quiet_ends = 23 * 60
    judge = tl.judge

    async def judged_as_quiet_hours_end(report: OutboxReport) -> JudgeVerdict | None:
        await tl.at(quiet_ends + 0.5)
        return await judge(report)

    monkeypatch.setattr("app.services.outbox.intake.judge_report", judged_as_quiet_hours_end)
    judge.verdicts["run-1"] = verdict(urgency=UrgencyClass.ROUTINE, moment=Moment.OK)

    await tl.at(quiet_ends - 5)
    await tl.submit(_routine("run-1", "todo-1", quiet_ends - 5))
    await tl.drain()
    await tl.at(quiet_ends - 4)
    await tl.drain()

    assert tl.sinks.held == []
    assert await _states(tl) == {"run-1": ItemState.SENT}


def _overnight_verdict(tl: OutboxTimeline, *, valid_until: datetime) -> JudgeVerdict:
    return build_verdict(
        answers_from_reasoning(
            ReasoningAnswer(
                urgency="timely",
                deadline="before_a_time_tonight",
                relevance="new",
                sensitivity="none",
                moment="ok",
                authenticity="genuine",
                worth_telling="yes",
                worth_telling_confidence=1.0,
                within_minutes="no",
                before_checkin="yes",
                security_notice="no",
                wait_for_run=None,
                reason="the slot locks overnight",
                relevance_ref=None,
                same_fact_key="slot-locks",
                corrects=None,
                valid_until=valid_until,
                topics=[],
                rules_applied=[],
            )
        ),
        decided_by=JudgePass.REASONING,
        decisions_confidence=None,
        now=tl.clock.current,
        clock=user_clock(AuthenticatedUser(user_id=USER)),
        offered_runs=frozenset(),
    )


async def test_a16_an_answer_that_lands_at_2am_for_a_user_who_is_away_is_the_first_message_of_the_morning(
    tl: OutboxTimeline,
) -> None:
    answer = _run("run-1", OutcomeState.DONE, minutes=1020, initiative=Initiative.ASKED)
    await _told_at(tl, answer, 1020)

    assert await tl.ledger() == []
    assert (await _states(tl)) == {"run-1": ItemState.HELD}

    await tl.at(1400)
    await tl.drain()

    [message] = await tl.ledger()
    assert (message.mode.value, message.report_ids) == ("answer", ["run-1"])


async def test_an_answer_that_expires_overnight_at_a_set_time_is_told_before_it_though_quiet_hours_hold_the_rest(
    tl: OutboxTimeline,
) -> None:
    """A table the user asked about locks at 03:00, in quiet hours that end at 07:00: told on arrival, not at the morning check-in."""
    slot_locks = T0 + timedelta(hours=19)
    arrives = 17 * 60
    tl.judge.verdicts["run-1"] = _overnight_verdict(tl, valid_until=slot_locks)
    answer = _run("run-1", OutcomeState.DONE, minutes=arrives, initiative=Initiative.ASKED)

    await _told_at(tl, answer, arrives)

    assert await _states(tl) == {"run-1": ItemState.SENT}
    [message] = await tl.ledger()
    assert message.sent_at < slot_locks


async def test_an_answer_for_a_user_who_just_wrote_at_night_is_told_at_once(
    tl: OutboxTimeline,
) -> None:
    await tl.at(1020)
    await tl.active_on(ConversationSource.TELEGRAM)
    answer = _run("run-1", OutcomeState.DONE, minutes=1020, initiative=Initiative.ASKED)
    await _told_at(tl, answer, 1025)

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_b2_what_waited_the_night_for_one_subject_is_one_message(tl: OutboxTimeline) -> None:
    _judged_routine(tl, "run-1", "run-2")
    for report_id, minutes in (("run-1", 840), ("run-2", 900)):
        report = _run(
            report_id,
            OutcomeState.DONE,
            merge=SubjectMerge.ACCUMULATE,
            minutes=minutes,
        )
        await _told_at(tl, report, minutes)
    assert await tl.ledger() == []

    await tl.at(1400)
    await tl.drain()

    [message] = await tl.ledger()
    assert sorted(message.report_ids) == ["run-1", "run-2"]


async def test_b1_updates_past_the_days_budget_wait_for_the_next_check_in(
    tl: OutboxTimeline,
) -> None:
    await attention_settings_repository.save(USER, AttentionSettings(max_unsolicited_per_day=1))
    _judged_routine(tl, "run-1", "run-2")
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)
    await _told_at(tl, _routine("run-2", "todo-2", 40), 40)

    assert await _states(tl) == {"run-1": ItemState.SENT, "run-2": ItemState.HELD}
    assert [event.reason for event in tl.sinks.held] == ["checkin"]

    await tl.at(300)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT, "run-2": ItemState.SENT}
    assert len(await tl.ledger()) == 2


async def test_an_update_right_after_another_waits_out_the_minimum_gap(tl: OutboxTimeline) -> None:
    _judged_routine(tl, "run-1", "run-2")
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)
    await _told_at(tl, _routine("run-2", "todo-2", 10), 10)

    assert await _states(tl) == {"run-1": ItemState.SENT, "run-2": ItemState.HELD}
    assert [event.reason for event in tl.sinks.held] == ["gap"]

    await tl.at(33)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT, "run-2": ItemState.SENT}


async def test_a_background_update_waits_for_the_users_return_which_flushes_it(
    tl: OutboxTimeline,
) -> None:
    background = _run("run-1", OutcomeState.DONE, minutes=0)
    await _told_at(tl, background, 0)
    assert await _states(tl) == {"run-1": ItemState.HELD}

    await tl.at(30)
    await release_on_return(USER)
    await tl.drain()
    assert await _states(tl) == {"run-1": ItemState.HELD}

    await tl.at(31)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_an_item_waits_for_the_run_the_judge_named_and_is_told_when_it_has_run(
    tl: OutboxTimeline,
) -> None:
    _judged_routine(
        tl,
        "run-1",
        wait_for_run="run-9",
        wait_run_at=T0 + timedelta(minutes=30),
        wait_run_hit_rate=0.9,
    )
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)

    [item] = await tl.items()
    assert (item.state, item.hold.reason, item.hold.deferrals) == (
        ItemState.HELD,
        HoldReason.WAIT_FOR_RUN,
        1,
    )

    await tl.at(31)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_a_time_the_creator_chose_holds_an_item_until_then(tl: OutboxTimeline) -> None:
    tonight = T0 + timedelta(hours=6)
    report = _run("run-1", OutcomeState.DONE, minutes=0, initiative=Initiative.ASKED)
    report = report.model_copy(update={"delivery_policy": DeliveryPolicy(not_before=tonight)})
    await _told_at(tl, report, 0)

    assert [event.reason for event in tl.sinks.held] == ["not_before"]
    await tl.at(359)
    await tl.drain()
    assert await _states(tl) == {"run-1": ItemState.HELD}

    await tl.at(361)
    await tl.drain()
    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_do_not_disturb_holds_an_update_until_it_ends(tl: OutboxTimeline) -> None:
    until = T0 + timedelta(hours=2)
    await attention_settings_repository.save(USER, AttentionSettings(dnd_until=until))
    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)

    assert [event.reason for event in tl.sinks.held] == ["dnd"]

    await tl.at(125)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_a_bad_moment_holds_an_update_until_the_checkin_and_then_tells_it(
    tl: OutboxTimeline,
) -> None:
    tl.judge.verdicts["run-1"] = verdict(urgency=UrgencyClass.ROUTINE, moment=Moment.HOLD)
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)

    assert [event.reason for event in tl.sinks.held] == ["bad_moment"]
    assert await _states(tl) == {"run-1": ItemState.HELD}

    await tl.at(60 * 5)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_a_lost_flush_job_is_found_by_the_sweep(tl: OutboxTimeline) -> None:
    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 840), 840)
    tl.arq.jobs.clear()

    await tl.at(1400)
    await tl.drain()
    assert await _states(tl) == {"run-1": ItemState.HELD}

    await sweep_lost_flushes()
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_b15_three_findings_held_overnight_are_one_message_when_quiet_hours_end(
    tl: OutboxTimeline,
) -> None:
    ids = ("run-1", "run-2", "run-3")
    _judged_routine(tl, *ids)
    for n, report_id in enumerate(ids):
        minutes = 840 + 30 * n
        await _told_at(tl, _routine(report_id, f"todo-{n}", minutes), minutes)
    assert await tl.ledger() == []
    assert len(tl.arq.jobs) >= 1

    await tl.at(1400)
    await tl.drain()

    [message] = await tl.ledger()
    assert sorted(message.report_ids) == list(ids)
    assert len(tl.compose.calls) == 1
    assert len(tl.sinks.bot) + len(tl.sinks.ws) == 1
    assert await _states(tl) == dict.fromkeys(ids, ItemState.SENT)


async def test_a_composer_cannot_skip_an_item_that_waited_out_quiet_hours(
    tl: OutboxTimeline,
) -> None:
    """Regression: the quiet-hours flush recorded held shipping and delivery items as compose_skipped."""
    ids = ("run-1", "run-2")
    _judged_routine(tl, *ids)
    for n, report_id in enumerate(ids):
        await _told_at(tl, _routine(report_id, f"todo-{n}", 840 + 30 * n), 840 + 30 * n)
    tl.compose.script = [
        ComposeResult.model_validate(
            {
                "dispositions": [
                    {"item_id": "run-1", "action": "include", "reason": "tell it"},
                    {"item_id": "run-2", "action": "skip", "reason": "adds nothing"},
                ],
                "parts": ["run-1: said"],
            }
        )
    ]

    await tl.at(1400)
    await tl.drain()

    assert await _states(tl) == dict.fromkeys(ids, ItemState.SENT)
    [message] = await tl.ledger()
    assert sorted(message.report_ids) == list(ids)


async def test_a_background_item_that_waited_out_quiet_hours_may_be_skipped_by_the_composer(
    tl: OutboxTimeline,
) -> None:
    """Regression: a newsletter re-judged to background at the flush was forced into the morning message."""
    _judged_routine(tl, "run-1")
    tl.judge.verdicts["run-2"] = verdict(urgency=UrgencyClass.BACKGROUND)
    for n, report_id in enumerate(("run-1", "run-2")):
        await _told_at(tl, _routine(report_id, f"todo-{n}", 840 + 30 * n), 840 + 30 * n)
    tl.compose.script = [
        ComposeResult.model_validate(
            {
                "dispositions": [
                    {"item_id": "run-1", "action": "include", "reason": "tell it"},
                    {"item_id": "run-2", "action": "skip", "reason": "adds nothing"},
                ],
                "parts": ["run-1: said"],
            }
        )
    ]

    await tl.at(1400)
    await tl.drain()

    states = await _states(tl)
    assert states["run-1"] is ItemState.SENT
    assert states["run-2"] is not ItemState.SENT
    [message] = await tl.ledger()
    assert message.report_ids == ["run-1"]


async def _hold_two_overnight_and_miss_their_flush_job(tl: OutboxTimeline) -> None:
    _judged_routine(tl, "run-1", "run-2")
    for n, report_id in enumerate(("run-1", "run-2")):
        await _told_at(tl, _routine(report_id, f"todo-{n}", 840 + 30 * n), 840 + 30 * n)
    assert await _states(tl) == {"run-1": ItemState.HELD, "run-2": ItemState.HELD}
    for job in tl.arq.jobs.values():
        job.run_at = T0 + timedelta(minutes=1405)


async def test_a_message_going_out_carries_the_held_items_whose_hold_has_ended(
    tl: OutboxTimeline,
) -> None:
    await _hold_two_overnight_and_miss_their_flush_job(tl)
    brief = _run(
        "brief",
        OutcomeState.DONE,
        subject_id="todo-brief",
        minutes=1400,
        initiative=Initiative.USER_SCHEDULED,
    )

    await tl.at(1400)
    await tl.submit(brief)
    await tl.drain()
    await tl.at(1405)
    await tl.drain()

    [message] = await tl.ledger()
    assert message.report_ids == ["run-1", "run-2", "brief"]
    assert len(tl.sinks.bot) + len(tl.sinks.ws) == 1
    assert await _states(tl) == dict.fromkeys(("run-1", "run-2", "brief"), ItemState.SENT)


def _scheduled_run_at(mp: pytest.MonkeyPatch, starts_at: datetime) -> None:
    """Have the user's scheduled run, a brief that told 9 times in 10, start at an instant; the run source reads are doubled."""

    async def runs(user_id: str, now: datetime, todos: list[object], *, within: float):
        if not now < starts_at <= now + timedelta(seconds=within):
            return []
        return [
            RunView(
                run_id="todo:brief",
                kind="todo_run",
                label="Brief",
                starts_at=starts_at,
                hit_rate=0.9,
            )
        ]

    mp.setattr(attention, "upcoming_runs", runs)


async def _held_overnight_until(tl: OutboxTimeline) -> datetime:
    """Hold two findings overnight; return the instant quiet hours end for them."""
    _judged_routine(tl, "run-1", "run-2")
    for n, report_id in enumerate(("run-1", "run-2")):
        await _told_at(tl, _routine(report_id, f"todo-{n}", 840 + 30 * n), 840 + 30 * n)
    items = await tl.items()
    assert {item.hold.reason for item in items} == {HoldReason.QUIET_HOURS}
    return max(item.hold.until for item in items)


async def test_items_whose_hold_ends_as_the_users_brief_starts_ride_in_the_briefs_message(
    tl: OutboxTimeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    ends = await _held_overnight_until(tl)
    _scheduled_run_at(monkeypatch, ends + timedelta(seconds=10))

    tl.clock.current = ends
    await tl.drain()
    assert await tl.ledger() == []
    assert {item.hold.reason for item in await tl.items()} == {HoldReason.WAIT_FOR_RUN}

    tl.clock.current = ends + timedelta(seconds=15)
    await tl.submit(
        _run(
            "brief",
            OutcomeState.DONE,
            subject_id="todo-brief",
            minutes=(ends - T0).total_seconds() / 60,
            initiative=Initiative.USER_SCHEDULED,
        )
    )
    await tl.drain()
    tl.clock.current = ends + timedelta(minutes=1)
    await tl.drain()

    [message] = await tl.ledger()
    assert message.report_ids == ["run-1", "run-2", "brief"]
    assert len(tl.sinks.bot) + len(tl.sinks.ws) == 1
    tl.clock.current = ends + timedelta(minutes=10)
    await tl.drain()
    assert len(await tl.ledger()) == 1


async def test_items_waiting_for_a_brief_that_never_runs_are_told_together_once_the_wait_is_over(
    tl: OutboxTimeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    ends = await _held_overnight_until(tl)
    _scheduled_run_at(monkeypatch, ends + timedelta(seconds=10))

    tl.clock.current = ends
    await tl.drain()
    tl.clock.current = ends + timedelta(seconds=10 + RUN_REPORT_GRACE_SECONDS - 1)
    await tl.drain()
    assert await tl.ledger() == []

    tl.clock.current = ends + timedelta(seconds=10 + RUN_REPORT_GRACE_SECONDS + 1)
    await tl.drain()

    [message] = await tl.ledger()
    assert sorted(message.report_ids) == ["run-1", "run-2"]
    assert await _states(tl) == dict.fromkeys(("run-1", "run-2"), ItemState.SENT)


async def test_a_message_going_out_leaves_held_items_still_held_for_a_later_instant(
    tl: OutboxTimeline,
) -> None:
    await _hold_two_overnight_and_miss_their_flush_job(tl)
    later = T0 + timedelta(minutes=1500)
    await tl.db[ITEMS_COLLECTION].update_one(
        {"user_id": USER, "report_id": "run-2"}, {"$set": {"hold.until": later}}
    )
    brief = _run(
        "brief",
        OutcomeState.DONE,
        subject_id="todo-brief",
        minutes=1400,
        initiative=Initiative.USER_SCHEDULED,
    )

    await tl.at(1400)
    await tl.submit(brief)
    await tl.drain()

    [message] = await tl.ledger()
    assert message.report_ids == ["run-1", "brief"]
    assert (await _states(tl))["run-2"] is ItemState.HELD


async def test_an_answer_does_not_carry_a_bad_moment_or_private_held_item(
    tl: OutboxTimeline,
) -> None:
    tl.judge.verdicts["soft"] = verdict(urgency=UrgencyClass.ROUTINE, moment=Moment.SOFTEN)
    tl.judge.verdicts["private"] = verdict(
        urgency=UrgencyClass.ROUTINE, sensitivity=Sensitivity.HEALTH
    )
    _judged_routine(tl, "plain")
    for n, report_id in enumerate(("soft", "private", "plain")):
        await _told_at(tl, _routine(report_id, f"todo-{n}", 840 + 30 * n), 840 + 30 * n)
    assert set((await _states(tl)).values()) == {ItemState.HELD}
    for job in tl.arq.jobs.values():
        job.run_at = T0 + timedelta(minutes=1405)
    answer = _run(
        "answer",
        OutcomeState.DONE,
        subject_id="todo-answer",
        minutes=1400,
        initiative=Initiative.ASKED,
    )

    await tl.at(1400)
    await tl.submit(answer)
    await tl.drain()

    [message] = await tl.ledger()
    assert message.report_ids == ["plain", "answer"]
    states = await _states(tl)
    assert (states["soft"], states["private"]) == (ItemState.HELD, ItemState.HELD)


async def test_a_held_item_that_asks_for_another_chat_app_is_not_folded_into_the_message(
    tl: OutboxTimeline,
) -> None:
    _judged_routine(tl, "run-1")
    await _told_at(
        tl,
        _run("run-1", OutcomeState.DONE, subject_id="todo-0", minutes=840).model_copy(
            update={"delivery_policy": DeliveryPolicy(channel=ConversationSource.TELEGRAM)}
        ),
        840,
    )
    assert await _states(tl) == {"run-1": ItemState.HELD}
    for job in tl.arq.jobs.values():
        job.run_at = T0 + timedelta(minutes=1405)
    brief = _run(
        "brief",
        OutcomeState.DONE,
        subject_id="todo-brief",
        minutes=1400,
        initiative=Initiative.USER_SCHEDULED,
    )

    await tl.at(1400)
    await tl.submit(brief)
    await tl.drain()

    assert [message.report_ids for message in await tl.ledger()] == [["brief"]]
    assert (await _states(tl))["run-1"] is ItemState.HELD


async def test_b23_a_run_let_through_quiet_hours_interrupts_and_says_why(
    tl: OutboxTimeline,
) -> None:
    reason = "someone is waiting on you for a meeting happening soon"
    report = _run("run-1", OutcomeState.DONE, minutes=1020)
    report = report.model_copy(
        update={
            "interrupt_reason": reason,
            "delivery_policy": interrupting_policy(notify=True, reason=reason),
        }
    )
    await _told_at(tl, report, 1020)

    [message] = await tl.ledger()
    assert message.mode.value == "interrupt"
    assert tl.compose.context["items"][0]["interrupt_reason"] == reason


def _approval(
    approval_id: str = "ap_1",
    state: ApprovalNoticeState = ApprovalNoticeState.PENDING,
    *,
    minutes: float = 0,
    conversation: str = "web-1",
    expires_in_hours: float = 24,
) -> NoticeReport:
    ask = ApprovalAsk(
        approval_id=approval_id,
        user_id=USER,
        conversation_id=conversation,
        summary="Send the deck to Bob",
        args={},
        expires_at=T0 + timedelta(hours=expires_in_hours),
        set_up_by_user=False,
    )
    return approval_notice(ask, state, now=T0 + timedelta(minutes=minutes))


async def test_c1_an_approval_ask_reaches_the_chat_app_the_user_is_on_as_a_composed_message(
    tl: OutboxTimeline,
) -> None:
    tl.world.open_approvals.add("ap_1")
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.submit(_approval())
    await tl.drain()

    [message] = await tl.ledger()
    assert message.state is MessageState.SENT
    assert [source for source, _ in tl.sinks.bot] == ["telegram"]
    assert tl.compose.context["items"][0]["outcome"] == "needs_you"
    assert tl.sinks.bot_message_ids == [message.compose_attempt_id]
    assert tl.sinks.push == []


async def test_a_run_waiting_on_its_approval_is_asked_once_by_the_approval(
    tl: OutboxTimeline,
) -> None:
    """Regression: saving an instruction gave two asks 3 seconds apart: the approval's and the run's."""
    tl.world.open_approvals.add("ap_1")
    await tl.active_on(ConversationSource.TELEGRAM)
    waiting = run_report(
        _executor_run("web-1"),
        RunOutcome(report=TaskReport(outcome=OutcomeState.NEEDS_YOU), pending_approvals=["ap_1"]),
    )

    await tl.submit(_approval())
    await tl.submit(waiting)
    await tl.drain()

    [message] = await tl.ledger()
    assert message.report_ids == ["hil:ap_1:pending"]
    assert await _states(tl) == {
        "hil:ap_1:pending": ItemState.SENT,
        waiting.report_id: ItemState.DROPPED,
    }


async def test_an_approval_ask_in_the_app_is_pushed_to_a_backgrounded_phone(
    tl: OutboxTimeline,
) -> None:
    tl.world.linked.clear()
    tl.world.open_approvals.add("ap_1")
    await tl.submit(_approval())
    await tl.drain()

    assert tl.sinks.push == [("ap_1", "Send the deck to Bob: said")]


async def test_c7_an_approval_answered_before_its_message_is_composed_is_never_told(
    tl: OutboxTimeline,
) -> None:
    await tl.submit(_approval())
    await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.MOOT)
    assert tl.sinks.bot == [] and tl.sinks.ws == [] and tl.sinks.push == []


async def test_c4_the_reminder_replaces_an_ask_not_yet_told_and_is_one_message(
    tl: OutboxTimeline,
) -> None:
    tl.world.open_approvals.add("ap_1")
    await tl.at(18 * 60)
    await tl.active_on(ConversationSource.WEB)
    await tl.submit(_approval(state=ApprovalNoticeState.REMINDER, minutes=18 * 60))
    await tl.drain()

    [message] = await tl.ledger()
    assert message.report_ids == ["hil:ap_1:reminder"]
    assert any("already asked" in fact for fact in tl.compose.context["items"][0]["facts"])


async def test_an_ask_that_lapsed_before_it_could_be_told_is_recorded_as_expired(
    tl: OutboxTimeline,
) -> None:
    tl.world.open_approvals.add("ap_1")
    await tl.at(25 * 60)
    await tl.submit(_approval())
    await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.EXPIRED)
    assert tl.sinks.bot == [] and tl.sinks.ws == []


async def test_c1_an_approval_asked_overnight_goes_with_the_morning_findings_as_one_message(
    tl: OutboxTimeline,
) -> None:
    tl.world.open_approvals.add("ap_1")
    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 840), 840)
    await tl.at(900)
    await tl.submit(_approval(minutes=900, expires_in_hours=30))
    await tl.drain()
    assert await tl.ledger() == []

    await tl.at(1400)
    await tl.drain()

    [message] = await tl.ledger()
    assert sorted(message.report_ids) == ["hil:ap_1:pending", "run-1"]


_RECOVERY_MINUTES = OUTBOX_RECOVERY_AFTER_SECONDS / 60 + 1


async def _held_overnight(tl: OutboxTimeline, *report_ids: str) -> None:
    _judged_routine(tl, *report_ids)
    for n, report_id in enumerate(report_ids):
        await _told_at(tl, _routine(report_id, f"todo-{n}", 840), 840)
    assert await _states(tl) == dict.fromkeys(report_ids, ItemState.HELD)


def _compose_fails(mp: pytest.MonkeyPatch) -> None:
    async def outage(*_: object, **__: object) -> ComposeResult:
        raise RuntimeError("provider outage")

    mp.setattr(ScriptedCompose, "__call__", outage)


async def test_a_flush_whose_compose_fails_is_driven_again_by_the_sweep(
    tl: OutboxTimeline,
) -> None:
    await _held_overnight(tl, "run-1")
    await tl.at(1400)
    with pytest.MonkeyPatch.context() as mp:
        _compose_fails(mp)
        await tl.drain()
    assert await _states(tl) == {"run-1": ItemState.QUEUED}

    await tl.at(1400 + _RECOVERY_MINUTES)
    await sweep_lost_flushes()
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_one_held_item_that_cannot_be_settled_does_not_keep_the_others_from_being_told(
    tl: OutboxTimeline,
) -> None:
    await _held_overnight(tl, "run-1", "run-2")
    await tl.at(1400)
    with pytest.MonkeyPatch.context() as mp:

        async def broken_for_run_1(self: ScriptedJudge, report: OutboxReport) -> None:
            if report.report_id == "run-1":
                raise RuntimeError("context read failed")
            return verdict(urgency=UrgencyClass.ROUTINE)

        mp.setattr(ScriptedJudge, "__call__", broken_for_run_1)
        await tl.drain()
    assert await _states(tl) == {"run-1": ItemState.HELD, "run-2": ItemState.SENT}

    await tl.at(1410)
    await sweep_lost_flushes()
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT, "run-2": ItemState.SENT}


async def test_a_held_item_that_can_never_be_settled_is_failed_loudly_after_the_attempts(
    tl: OutboxTimeline,
) -> None:
    await _held_overnight(tl, "run-1")

    async def never_readable(self: ScriptedJudge, report: OutboxReport) -> None:
        raise RuntimeError("context read failed")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ScriptedJudge, "__call__", never_readable)
        for attempt in range(OUTBOX_RECOVERY_MAX_ATTEMPTS + 2):
            await tl.at(1400 + _RECOVERY_MINUTES * attempt)
            await sweep_lost_flushes()
            with suppress(Exception):
                await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.failure) == (ItemState.FAILED, ItemFailure.RECOVERY_EXHAUSTED)


async def test_a_backlog_of_holds_is_flushed_in_bounded_runs(tl: OutboxTimeline) -> None:
    ids = tuple(f"run-{n}" for n in range(FLUSH_MAX_ITEMS_PER_RUN + 2))
    await _held_overnight(tl, *ids)

    await tl.at(1400)
    await tl.drain()
    told = [i for i in await tl.items() if i.state is ItemState.SENT]
    assert len(told) == FLUSH_MAX_ITEMS_PER_RUN

    await tl.at(1401)
    await tl.drain()
    assert await _states(tl) == dict.fromkeys(ids, ItemState.SENT)


async def test_an_item_that_never_leaves_the_queue_is_failed_loudly_after_the_attempts(
    tl: OutboxTimeline,
) -> None:
    with pytest.MonkeyPatch.context() as mp:
        _compose_fails(mp)
        await tl.submit(_run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED))
        with suppress(RuntimeError):
            await tl.drain()
        for attempt in range(OUTBOX_RECOVERY_MAX_ATTEMPTS + 1):
            await tl.at(_RECOVERY_MINUTES * (attempt + 1))
            await sweep_lost_flushes()
            with suppress(RuntimeError):
                await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.failure) == (ItemState.FAILED, ItemFailure.RECOVERY_EXHAUSTED)


async def test_a_received_item_whose_intake_job_died_is_taken_in_by_the_sweep(
    tl: OutboxTimeline,
) -> None:
    report = _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED)
    await outbox_items_repository.insert_if_new(
        report, expires_at=tl.clock.now() + timedelta(days=1)
    )

    await tl.at(_RECOVERY_MINUTES)
    await sweep_lost_flushes()
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_ending_do_not_disturb_tells_what_it_held_at_once(tl: OutboxTimeline) -> None:
    await attention_settings_repository.save(
        USER, AttentionSettings(dnd_until=T0 + timedelta(hours=2))
    )
    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)
    assert await _states(tl) == {"run-1": ItemState.HELD}

    await tl.at(30)
    with patch("app.services.attention_settings_service.capture"):
        await set_attention_settings(USER, AttentionSettings())
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_a_users_return_never_ends_do_not_disturb(tl: OutboxTimeline) -> None:
    """Regression: a routine update filed while the user was chatting went out through do-not-disturb."""
    until = T0 + timedelta(hours=2)
    await attention_settings_repository.save(USER, AttentionSettings(dnd_until=until))
    await tl.active_on(ConversationSource.WEB)
    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)

    await tl.at(30)
    await tl.active_on(ConversationSource.WEB)
    await release_on_return(USER)
    await tl.at(31)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.HELD}
    assert [event.reason for event in tl.sinks.held] == ["dnd"]

    await tl.at(125)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_a_hold_the_creator_chose_days_ahead_is_not_a_lost_flush(
    tl: OutboxTimeline,
) -> None:
    report = _run("run-1", OutcomeState.DONE, minutes=0, initiative=Initiative.ASKED)
    report = report.model_copy(
        update={"delivery_policy": DeliveryPolicy(not_before=T0 + timedelta(hours=40))}
    )
    await _told_at(tl, report, 0)

    await tl.at(60 * 24)
    with patch("app.services.outbox.flush.log") as log:
        await sweep_lost_flushes()

    log.error.assert_not_called()


async def _settled_after(
    tl: OutboxTimeline, *reports: RunReport, chat_app: bool = False
) -> list[tuple[str, str, str, ReportSettledOutcome]]:
    """Return (conversation, turn message, report, outcome) of each settle as the clients were told and as the turn's message recorded it."""
    told: list[tuple[str, str, str, ReportSettledOutcome]] = []
    recorded: list[tuple[str, str, str, ReportSettledOutcome]] = []

    async def announce(
        user_id: str,
        conversation_id: str,
        message_id: str,
        report_id: str,
        outcome: ReportSettledOutcome,
    ) -> None:
        told.append((conversation_id, message_id, report_id, outcome))

    async def record(
        conversation_id: str, *, user_id: str, message_id: str, run: WorkRunOutcome
    ) -> bool:
        recorded.append((conversation_id, message_id, run.report_id, run.outcome))
        return True

    if chat_app:
        await tl.active_on(ConversationSource.TELEGRAM)
    else:
        tl.world.linked.clear()
    with (
        patch("app.services.outbox.settled.publish_report_settled", announce),
        patch("app.services.outbox.settled.conversation_repository.record_work_outcome", record),
    ):
        for report in reports:
            await tl.submit(report)
        await tl.drain()
    assert recorded == told
    return told


def _turn_run(outcome: OutcomeState) -> RunReport:
    return _run("run-1", outcome, initiative=Initiative.ASKED).model_copy(
        update={"turn_message_id": "bot-1"}
    )


async def test_a_run_told_in_the_app_settles_the_chip_of_the_turn_that_started_it(
    tl: OutboxTimeline,
) -> None:
    settled = await _settled_after(tl, _turn_run(OutcomeState.DONE))

    assert settled == [("web-1", "bot-1", "run-1", ReportSettledOutcome.DELIVERED_HERE)]


async def test_a_run_told_on_a_chat_app_settles_the_chip_as_delivered_elsewhere(
    tl: OutboxTimeline,
) -> None:
    settled = await _settled_after(tl, _turn_run(OutcomeState.DONE), chat_app=True)

    assert settled == [("web-1", "bot-1", "run-1", ReportSettledOutcome.DELIVERED_ELSEWHERE)]


async def test_a_run_recorded_without_an_alert_still_settles_the_chip(
    tl: OutboxTimeline,
) -> None:
    unasked = _turn_run(OutcomeState.NOTHING_NEW).model_copy(
        update={"initiative": Initiative.SELF_INITIATED}
    )
    settled = await _settled_after(tl, unasked)

    assert settled == [("web-1", "bot-1", "run-1", ReportSettledOutcome.RECORDED)]


async def test_every_run_of_one_turn_settles_under_its_own_report(tl: OutboxTimeline) -> None:
    other = _run(
        "run-2",
        OutcomeState.NOTHING_NEW,
        subject_id="todo-2",
        initiative=Initiative.SELF_INITIATED,
    ).model_copy(update={"turn_message_id": "bot-1"})

    settled = await _settled_after(tl, _turn_run(OutcomeState.DONE), other)

    assert sorted(settled) == [
        ("web-1", "bot-1", "run-1", ReportSettledOutcome.DELIVERED_HERE),
        ("web-1", "bot-1", "run-2", ReportSettledOutcome.RECORDED),
    ]


async def test_a_run_no_turn_waits_on_settles_no_chip(tl: OutboxTimeline) -> None:
    unwaited = _turn_run(OutcomeState.DONE).model_copy(update={"turn_message_id": None})

    assert await _settled_after(tl, unwaited) == []


def _integration_expired() -> NoticeReport:
    return system_notice(
        NoticeOccurrence(
            user_id=USER,
            producer=ProducerKind.ACCOUNT,
            subject_kind=SubjectKind.ACCOUNT,
            kind="integration_expired",
            key="notion:ca_1:2026-11-10",
            label="Notion connection",
        ),
        outcome=NoticeOutcome.NEEDS_YOU,
        facts=["The sign-in for the user's Notion account expired."],
        display="Your Notion sign-in expired.",
    )


def _memory_ready() -> NoticeReport:
    return system_notice(
        NoticeOccurrence(
            user_id=USER,
            producer=ProducerKind.ACCOUNT,
            subject_kind=SubjectKind.ACCOUNT,
            kind="memory_ready",
            key=USER,
            label="Your memory",
        ),
        outcome=NoticeOutcome.INFO,
        facts=["GAIA organized memories from the user's past conversations."],
        display="GAIA organized memories from your past conversations.",
    )


async def test_b11_an_integration_that_expires_with_the_budget_spent_is_told_and_is_in_the_feed(
    tl: OutboxTimeline,
) -> None:
    await attention_settings_repository.save(USER, AttentionSettings(max_unsolicited_per_day=0))
    await _told_at(tl, _integration_expired(), 0)

    [message] = await tl.ledger()
    assert message.state is MessageState.SENT
    assert message.report_ids == ["sys:integration_expired:notion:ca_1:2026-11-10"]
    page = await read_updates(USER, UpdateFilter.NEEDS_YOU, before=None, limit=10)
    [row] = page.updates
    assert (row.subject_kind, row.outcome, row.state) == (
        SubjectKind.ACCOUNT,
        UpdateOutcome.NEEDS_YOU,
        ItemState.SENT,
    )
    assert row.told == message.parts
    assert row.facts == ["The sign-in for the user's Notion account expired."]


async def test_b14_a_memory_ready_notice_waits_for_a_check_in_and_the_feed_shows_it_held(
    tl: OutboxTimeline,
) -> None:
    await _told_at(tl, _memory_ready(), 0)

    assert await tl.ledger() == []
    held = await read_updates(USER, UpdateFilter.HELD, before=None, limit=10)
    [row] = held.updates
    assert (row.state, row.told) == (ItemState.HELD, None)
    assert row.held_until is not None
    assert (await read_updates(USER, UpdateFilter.NEEDS_YOU, before=None, limit=10)).updates == []


async def test_a_system_notice_filed_twice_is_one_item_and_one_message(tl: OutboxTimeline) -> None:
    await tl.submit(_integration_expired())
    await _told_at(tl, _integration_expired(), 0)

    assert len(await tl.items()) == 1
    assert len(await tl.ledger()) == 1


def _ask_run(
    report_id: str,
    outcome: OutcomeState,
    *,
    subject_id: str,
    minutes: float,
    conversation: str = "web-1",
) -> RunReport:
    """Return an executor's answer to something the user asked; every ask is its own subject."""
    return RunReport(
        report_id=report_id,
        recipient=USER,
        producer=ProducerKind.EXECUTOR,
        subject=Subject(
            kind=SubjectKind.ASK,
            id=subject_id,
            owner_conversation_id=conversation,
            label="Delete 'Call mom'",
        ),
        occurred_at=T0 + timedelta(minutes=minutes),
        initiative=Initiative.ASKED,
        report=TaskReport(outcome=outcome),
    )


async def _needs_you(tl: OutboxTimeline) -> list[str]:
    page = await read_updates(USER, UpdateFilter.NEEDS_YOU, before=None, limit=10)
    return [row.report_id for row in page.updates]


async def test_a_question_the_user_answered_leaves_needs_you_once_the_follow_up_run_reports(
    tl: OutboxTimeline,
) -> None:
    await _told_at(tl, _ask_run("ask-1", OutcomeState.NEEDS_YOU, subject_id="t1", minutes=0), 0)
    assert await _needs_you(tl) == ["ask-1"]

    await _told_at(tl, _ask_run("ask-2", OutcomeState.DONE, subject_id="t2", minutes=5), 5)

    assert await _needs_you(tl) == []
    page = await read_updates(USER, UpdateFilter.ALL, before=None, limit=10)
    asked = next(row for row in page.updates if row.report_id == "ask-1")
    assert (asked.outcome, asked.resolved_at is not None) == (UpdateOutcome.DONE, True)


async def test_a_question_in_one_conversation_stays_open_when_another_conversation_reports(
    tl: OutboxTimeline,
) -> None:
    await _told_at(tl, _ask_run("ask-1", OutcomeState.NEEDS_YOU, subject_id="t1", minutes=0), 0)
    other = _ask_run("ask-2", OutcomeState.DONE, subject_id="t2", minutes=5, conversation="web-2")

    await _told_at(tl, other, 5)

    assert await _needs_you(tl) == ["ask-1"]


async def test_an_older_report_arriving_late_does_not_settle_a_newer_question(
    tl: OutboxTimeline,
) -> None:
    await _told_at(tl, _ask_run("ask-1", OutcomeState.NEEDS_YOU, subject_id="t1", minutes=10), 10)

    await _told_at(tl, _ask_run("ask-2", OutcomeState.DONE, subject_id="t2", minutes=5), 11)

    assert await _needs_you(tl) == ["ask-1"]


ROOM = f"voice_session_{USER}_0f3a9c"


async def test_f1_the_answer_to_something_asked_in_a_call_is_spoken_in_it_and_shown_in_the_app(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.call_starts(ROOM)
    await _told_at(tl, _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED), 0)

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("in_app", "in_call")
    assert tl.sinks.voice == [(ROOM, message.parts)]
    assert [conversation for conversation, _ in tl.sinks.ws] == ["web-1"]
    assert tl.sinks.bot == []
    assert tl.compose.context["destination"] == "voice"


async def test_f3_a_reminder_that_fires_in_a_call_is_spoken(tl: OutboxTimeline) -> None:
    await tl.call_starts(ROOM)
    await _told_at(tl, _reminder(), 0)

    [message] = await tl.ledger()
    assert (message.mode.value, message.destination_basis) == ("interrupt", "in_call")
    assert tl.sinks.voice == [(ROOM, message.parts)]


async def test_an_answer_with_something_private_in_it_is_shown_but_not_said_aloud(
    tl: OutboxTimeline,
) -> None:
    await tl.call_starts(ROOM)
    tl.judge.verdicts["run-1"] = verdict(
        urgency=UrgencyClass.ROUTINE, sensitivity=Sensitivity.HEALTH
    )
    await _told_at(tl, _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED), 0)

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("in_app", "active_in_app")
    assert tl.sinks.voice == []
    assert [conversation for conversation, _ in tl.sinks.ws] == ["web-1"]


async def test_f2_something_nobody_asked_for_waits_out_the_call_and_is_not_spoken(
    tl: OutboxTimeline,
) -> None:
    await tl.call_starts(ROOM)
    tl.judge.verdicts["run-1"] = verdict(urgency=UrgencyClass.TIMELY)
    await _told_at(tl, _run("run-1", OutcomeState.NEEDS_YOU, subject_id="todo-1"), 0)

    assert await _states(tl) == {"run-1": ItemState.HELD}
    assert [event.reason for event in tl.sinks.held] == ["in_call"]
    assert tl.sinks.voice == [] and tl.sinks.ws == []

    await tl.at(10)
    await tl.call_ends(ROOM)
    await tl.at(11)
    await tl.drain()

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("in_app", "active_in_app")
    assert tl.sinks.voice == []
    assert [conversation for conversation, _ in tl.sinks.ws] == ["web-1"]


async def test_what_was_background_before_a_call_is_placed_as_new_when_it_ends(
    tl: OutboxTimeline,
) -> None:
    await tl.call_starts(ROOM)
    await _told_at(tl, _run("run-1", OutcomeState.DONE, subject_id="todo-1"), 0)
    assert [event.reason for event in tl.sinks.held] == ["in_call"]

    await tl.at(10)
    await tl.call_ends(ROOM)
    await tl.at(11)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.HELD}
    assert [event.reason for event in tl.sinks.held] == ["in_call", "checkin"]
    assert await tl.ledger() == []


async def test_f4_after_a_call_what_comes_goes_to_the_app_though_a_chat_app_was_used_before(
    tl: OutboxTimeline,
) -> None:
    await tl.active_on(ConversationSource.TELEGRAM)
    await tl.at(5)
    await tl.call_starts(ROOM)
    await tl.at(20)
    await tl.call_ends(ROOM)
    await _told_at(tl, _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED), 21)

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("in_app", "active_in_app")
    assert tl.sinks.bot == []


async def test_a_call_that_never_reported_its_end_stops_holding_things_once_its_heartbeat_lapses(
    tl: OutboxTimeline, fake_redis
) -> None:
    await tl.call_starts(ROOM)
    tl.judge.verdicts["run-1"] = verdict(urgency=UrgencyClass.TIMELY)
    await _told_at(tl, _run("run-1", OutcomeState.NEEDS_YOU, subject_id="todo-1"), 0)
    assert await _states(tl) == {"run-1": ItemState.HELD}

    await fake_redis.delete(f"user_call_presence:{USER}")
    await tl.at(40)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}
    assert tl.sinks.voice == []


async def test_a17_the_app_in_view_outranks_an_older_whatsapp_message(tl: OutboxTimeline) -> None:
    await tl.active_on(ConversationSource.WHATSAPP)
    await tl.at(20)
    await tl.focus_on(ConversationSource.WEB)
    await _told_at(tl, _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED), 21)

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("in_app", "active_in_app")
    assert [conversation for conversation, _ in tl.sinks.ws] == ["web-1"]
    assert tl.sinks.bot == []


async def test_a_web_tab_left_open_in_the_background_is_not_presence(tl: OutboxTimeline) -> None:
    await tl.active_on(ConversationSource.WEB)
    await _told_at(tl, _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED), 5)

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("chat_app", "priority")
    assert [source for source, _ in tl.sinks.bot] == ["whatsapp"]


async def test_leaving_the_app_hands_the_next_message_back_to_the_chat_app(
    tl: OutboxTimeline,
) -> None:
    await tl.focus_on(ConversationSource.DESKTOP)
    await tl.focus_off(ConversationSource.DESKTOP)
    await _told_at(tl, _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED), 1)

    [message] = await tl.ledger()
    assert message.destination == "chat_app"
    assert tl.sinks.ws == []


async def test_a_chat_app_message_newer_than_the_heartbeat_keeps_the_user_on_the_chat_app(
    tl: OutboxTimeline,
) -> None:
    await tl.focus_on(ConversationSource.WEB)
    await tl.at(1)
    await tl.active_on(ConversationSource.TELEGRAM)
    await _told_at(tl, _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED), 2)

    [message] = await tl.ledger()
    assert (message.destination, message.destination_basis) == ("chat_app", "recent_activity")
    assert [source for source, _ in tl.sinks.bot] == ["telegram"]


DIGEST_MINUTES = 6 * 24 * 60 + 21  # the Monday after T0, a minute past the longest jitter


async def _dormant_routine(tl: OutboxTimeline, report_id: str = "run-1") -> None:
    tl.world.go_away()
    _judged_routine(tl, report_id)
    await _told_at(tl, _routine(report_id, "todo-1", 0), 0)


async def test_i7_a_dormant_users_routine_update_is_paused_not_alerted(tl: OutboxTimeline) -> None:
    await _dormant_routine(tl)

    [item] = await tl.items()
    assert item.state is ItemState.HELD
    assert item.hold is not None and item.hold.reason is HoldReason.DORMANT
    assert [event.reason for event in tl.sinks.held] == ["dormant"]
    assert await tl.ledger() == []
    assert tl.sinks.bot == [] and tl.sinks.ws == []


async def test_a_dormant_users_answer_is_still_told(tl: OutboxTimeline) -> None:
    tl.world.go_away()
    await _told_at(tl, _run("run-1", OutcomeState.DONE, initiative=Initiative.ASKED), 0)

    assert len(await tl.ledger()) == 1


async def test_i7_a_user_still_away_on_the_digest_morning_is_emailed_what_they_missed_once(
    tl: OutboxTimeline,
) -> None:
    await _dormant_routine(tl)

    await tl.at(DIGEST_MINUTES)
    await tl.drain()

    [(subject, parts)] = tl.sinks.emails
    assert subject == "What GAIA kept for you while you were away"
    assert parts == ["Inbox check: said"]
    assert tl.compose.context["destination"] == "email"
    assert tl.compose.context["recent_thread"] == []
    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.DIGESTED)
    assert tl.sinks.digests == [DeliveryDigestSent(items_count=1)]
    assert await tl.ledger() == [] and tl.sinks.bot == []

    await tl.at(DIGEST_MINUTES + 7 * 24 * 60)
    await tl.drain()

    assert len(tl.sinks.emails) == 1


async def test_a_dormant_user_who_unsubscribed_is_never_emailed_and_keeps_waiting_for_their_return(
    tl: OutboxTimeline,
) -> None:
    tl.world.notification_channel_prefs = {"email": False}
    await _dormant_routine(tl)

    await tl.at(DIGEST_MINUTES)
    await tl.drain()

    assert tl.sinks.emails == []
    [item] = await tl.items()
    assert item.state is ItemState.HELD
    assert item.hold is not None and item.hold.until > tl.clock.current + timedelta(days=6)

    await tl.active_on(ConversationSource.TELEGRAM)
    await release_on_return(USER)
    await tl.at(DIGEST_MINUTES + 1)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}


async def test_a_dormant_users_return_tells_what_waited_as_one_catch_up(
    tl: OutboxTimeline,
) -> None:
    await _dormant_routine(tl, "run-1")
    _judged_routine(tl, "run-2")
    await _told_at(tl, _routine("run-2", "todo-2", 5), 5)
    assert await _states(tl) == {"run-1": ItemState.HELD, "run-2": ItemState.HELD}

    await tl.at(2 * 24 * 60)
    await tl.active_on(ConversationSource.TELEGRAM)
    await release_on_return(USER)
    await tl.at(2 * 24 * 60 + 1)
    await tl.drain()

    [message] = await tl.ledger()
    assert (message.destination, message.mode.value) == ("chat_app", "unsolicited")
    assert sorted(message.report_ids) == ["run-1", "run-2"]
    assert "has just come back" in str(tl.compose.calls[-1][0].content)
    assert tl.sinks.emails == []


async def test_a_catch_up_question_sees_the_held_results_as_arriving_once_and_they_arrive_once(
    tl: OutboxTimeline,
) -> None:
    await _dormant_routine(tl, "run-1")
    _judged_routine(tl, "run-2")
    await _told_at(tl, _routine("run-2", "todo-2", 5), 5)

    await tl.at(2 * 24 * 60)
    await tl.active_on(ConversationSource.WEB)
    await release_on_return(USER)
    with (
        patch(f"{WORK_STATE}.build_executor_status_block", AsyncMock(return_value="")),
        patch(
            f"{WORK_STATE}.todo_repository.find_running_tracked_for_user",
            AsyncMock(return_value=[]),
        ),
        patch(f"{WORK_STATE}.approval_ledger_repository.list_open", AsyncMock(return_value=[])),
    ):
        during_the_turn = await build_work_state_block(
            SectionContext(
                tier=AgentTier.COMMS,
                user_id=USER,
                conversation_id="web-1",
                execution_mode="interactive",
            )
        )
        assert during_the_turn.count("goes to them as its own message right after this reply") == 2

        await tl.at(2 * 24 * 60 + 1)
        await tl.drain()
        after_the_flush = await build_work_state_block(
            SectionContext(
                tier=AgentTier.COMMS,
                user_id=USER,
                conversation_id="web-1",
                execution_mode="interactive",
            )
        )

    [message] = await tl.ledger()
    assert sorted(message.report_ids) == ["run-1", "run-2"]
    assert "not been told yet" not in after_the_flush


async def test_a_user_who_opened_the_app_today_is_not_dormant_though_they_have_not_typed_in_weeks(
    tl: OutboxTimeline,
) -> None:
    tl.world.go_away()
    await tl.focus_on(ConversationSource.WEB)
    await tl.focus_off(ConversationSource.WEB)
    _judged_routine(tl, "run-1")

    await _told_at(tl, _routine("run-1", "todo-1", 1), 1)

    assert [event.reason for event in tl.sinks.held] != ["dormant"]


async def test_a_call_ending_is_the_dormant_users_return_and_tells_what_waited(
    tl: OutboxTimeline,
) -> None:
    await _dormant_routine(tl)

    await tl.at(10)
    await tl.call_starts(ROOM)
    await tl.at(20)
    await tl.call_ends(ROOM)
    await tl.at(21)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.SENT}
    assert tl.sinks.emails == []


async def _dormant_routine_and_an_answer_due_at_the_digest(tl: OutboxTimeline) -> None:
    """Hold a dormant user's routine for the digest and an answer they asked for until that same minute."""
    await _dormant_routine(tl)
    answer = _run(
        "ask-1", OutcomeState.DONE, subject_id="todo-2", minutes=5, initiative=Initiative.ASKED
    )
    due_at = T0 + timedelta(minutes=DIGEST_MINUTES)
    answer = answer.model_copy(update={"delivery_policy": DeliveryPolicy(not_before=due_at)})
    await _told_at(tl, answer, 5)


async def test_a_digest_that_fails_to_send_never_keeps_the_users_other_due_items_untold(
    tl: OutboxTimeline,
) -> None:
    await _dormant_routine_and_an_answer_due_at_the_digest(tl)
    tl.sinks.email_failure = RuntimeError("provider down")

    await tl.at(DIGEST_MINUTES)
    await tl.drain()

    assert await _states(tl) == {"run-1": ItemState.HELD, "ask-1": ItemState.SENT}
    [message] = await tl.ledger()
    assert message.report_ids == ["ask-1"]
    item = next(i for i in await tl.items() if i.report_id == "run-1")
    assert item.hold is not None
    assert item.hold.digest_failures == 1
    assert item.hold.until == tl.clock.current + timedelta(seconds=DIGEST_RETRY_DELAY_SECONDS)


async def test_a_failing_digest_is_retried_a_bounded_number_of_times_then_failed_loudly(
    tl: OutboxTimeline,
) -> None:
    await _dormant_routine(tl)
    tl.sinks.email_failure = RuntimeError("provider down")
    minute = DIGEST_MINUTES

    for _ in range(DIGEST_MAX_ATTEMPTS):
        await tl.at(minute)
        await tl.drain()
        minute += DIGEST_RETRY_DELAY_SECONDS // 60 + 1

    [item] = await tl.items()
    assert (item.state, item.failure) == (ItemState.FAILED, ItemFailure.DIGEST_FAILED)
    tl.sinks.email_failure = None
    await tl.at(minute + 7 * 24 * 60)
    await tl.drain()
    assert tl.sinks.emails == []


async def test_a_digest_the_provider_refuses_is_tried_again_at_the_next_slot_not_in_an_hour(
    tl: OutboxTimeline,
) -> None:
    await _dormant_routine(tl)
    tl.sinks.email_failure = EmailRejectedError("domain not verified")

    await tl.at(DIGEST_MINUTES)
    await tl.drain()

    [item] = await tl.items()
    assert item.state is ItemState.HELD
    assert item.hold is not None and item.hold.digest_failures == 1
    assert item.hold.until > tl.clock.current + timedelta(days=6)


async def test_an_item_whose_deadline_passes_before_the_digest_is_recorded_not_emailed_late(
    tl: OutboxTimeline,
) -> None:
    tl.world.go_away()
    _judged_routine(tl, "run-1")
    report = _routine("run-1", "todo-1", 0)
    report = report.model_copy(
        update={"delivery_policy": DeliveryPolicy(by=T0 + timedelta(days=2))}
    )
    await _told_at(tl, report, 0)

    [held] = await tl.items()
    assert held.hold is not None and held.hold.until < T0 + timedelta(days=2)

    await tl.at(DIGEST_MINUTES)
    await tl.drain()

    [item] = await tl.items()
    assert (item.state, item.drop_reason) == (ItemState.DROPPED, DropReason.EXPIRED)
    assert tl.sinks.emails == []


async def test_a_user_silent_for_15_days_is_dormant_though_gaia_kept_messaging_them(
    tl: OutboxTimeline,
) -> None:
    tl.world.go_away()
    for day in range(15):
        await _told_at(
            tl, _run(f"ask-{day}", OutcomeState.DONE, initiative=Initiative.ASKED), day * 24 * 60
        )
    assert len(await tl.ledger()) == 15

    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 15 * 24 * 60), 15 * 24 * 60)

    assert [event.reason for event in tl.sinks.held] == ["dormant"]
    assert (await _states(tl))["run-1"] is ItemState.HELD


async def test_a_new_user_with_no_presence_yet_is_not_dormant_so_a_routine_notice_is_not_held(
    tl: OutboxTimeline,
) -> None:
    tl.world.created_at = T0 - timedelta(hours=1)
    tl.world.last_user_message_at = tl.world.conversation_touched_at = T0 - timedelta(days=20)

    _judged_routine(tl, "run-1")
    await _told_at(tl, _routine("run-1", "todo-1", 0), 0)

    assert tl.sinks.held == []
    assert (await _states(tl))["run-1"] is not ItemState.HELD


async def test_reminders_that_fire_two_days_late_are_told_together_and_never_interrupt(
    tl: OutboxTimeline,
) -> None:
    due = T0 - timedelta(days=2)
    reminders = [
        ReminderModel.model_validate(
            {
                "_id": f"6812f0b3c9a14e2b7d5a91d{n}",
                "user_id": USER,
                "agent": "static",
                "payload": StaticReminderPayload(title=f"Stretch {n}", body="Time to stretch"),
                "scheduled_at": due + timedelta(minutes=n),
                "source_conversation_id": "web-1",
            }
        )
        for n in range(3)
    ]
    await tl.at(0)
    with patch("app.tasks.reminder_tasks.is_paid", AsyncMock(return_value=True)):
        for reminder in reminders:
            await execute_reminder_by_agent(reminder)
    await tl.drain()
    await tl.at(1)
    await tl.drain()
    await tl.at(1440)
    await tl.drain()

    [message] = await tl.ledger()
    assert message.mode.value == "unsolicited"
    assert message.max_class is UrgencyClass.BACKGROUND
    assert len(message.report_ids) == 3
    assert {item.report.outcome for item in await tl.items()} == {NoticeOutcome.LATE}
