"""Unit tests for the executor terminal routing matrix (_finalize_executor_run).

These are the regression tests for the "tool_data vanishes on stop" bug class:
every (cancelled? × kind × workflow) combination must route to exactly the
right terminal action. If a future change reintroduces an early-return on
cancellation, or flips ownership, these fail.

Boundaries mocked: Redis (the stop mark, redis_cache), the conversation's
inbox, and the two delivery entry points (each pinned by its own test file).
Session state and the routing logic under test are real.
"""

import asyncio
from collections.abc import Generator, Iterator, Mapping
from contextlib import ExitStack, contextmanager
import dataclasses
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import time
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from prometheus_client import REGISTRY
import pytest

from app.agents.context.live_work import build_executor_status_block, executor_status_text
from app.agents.context.section_context import SectionContext
from app.agents.context.tiers import AgentTier
from app.agents.core.background import (
    executor_channel as ec,
    executor_progress,
    executor_queue as eq,
    executor_runner as er,
    running_registry,
)
from app.agents.core.background.executor_channel import as_interjection
from app.agents.core.background.executor_queue import (
    PreparedQueuedTask,
    build_lock_value,
    build_run_item,
)
from app.agents.core.background.run_stop import request_stop
from app.agents.core.background.session import (
    ExecutorRun,
    RunIdentity,
    RunKind,
    create_session,
    get_session,
    teardown_session,
)
from app.agents.core.outcome_review import NOT_REVIEWED, OutcomeReview
from app.agents.core.subagents.subagent_runner import SubagentExecutionContext, SubagentOutcome
from app.agents.prompts.comms_prompts import outcome_delivery_note
from app.constants import conversation as conversation_constants
from app.constants.agents import OutcomeState
from app.constants.cache import EXECUTOR_ALIVE_TTL, EXECUTOR_BUSY_PREFIX
from app.constants.chat import INTEGRATION_CONNECTION_CARD
from app.constants.executor import (
    CONTINUE_EXECUTOR_RUN_TASK,
    EXECUTOR_CARRY_TASK,
    EXECUTOR_CRASH_MESSAGE,
    INBOX_ENTRY_ID,
    INTERRUPTION_NOTICE,
)
from app.constants.general import ASK_USER_TOOL_NAME, FINISH_TASK_NAME
from app.constants.log_tags import LogTag
from app.models.agent_models import InboxEntry
from app.models.chat_models import SourceCategory
from app.models.conversation_log_models import MadeInApp, StopBy, WorkOutcome
from app.models.executor_activity_models import ExecutorActivity
from app.models.user_models import AuthenticatedUser
from app.override.langgraph_bigtool.utils import State
from app.services.conversation.tool_cards import FoldedCards
from app.services.conversation.work_log import Continuing, WorkReport
from app.utils.errors import ConversationNotFoundError
from shared.py.conversation_wire import ImageData, ToolDataEntry
from shared.py.wide_events import log, log_context
from tests.helpers import WideEventRecorder, last_await
from tests.unit.services.conversation.runtime_doubles import Runtime

# The task text the finalize step now receives; forwarded to comms on a cancel.
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
TASK = "run the standup summary"


def _run(
    kind: RunKind,
    *,
    workflow_id: str | None = None,
    stream_id: str = "s1",
    source_category: SourceCategory = SourceCategory.UI,
) -> ExecutorRun:
    return ExecutorRun(
        stream_id=stream_id,
        conversation_id="conv-1",
        user=AuthenticatedUser(user_id=USER_ID),
        kind=kind,
        task_id="task-1",
        user_message_id=None,
        workflow_id=workflow_id,
        source_category=source_category,
    )


class _Boundaries:
    """All patched collaborators for one _finalize_executor_run call."""

    def __init__(self, stack) -> None:
        self.stop_requested = stack.enter_context(
            patch.object(er, "stop_requested", AsyncMock(return_value=False))
        )
        self.release = stack.enter_context(
            patch.object(er, "release_lock_if_owned", new_callable=AsyncMock)
        )
        #: What the conversation's inbox still holds when finalize asks — work
        #: handed over too late for this run's last model call. Empty by default.
        self.pending: list[InboxEntry] = []
        self.inbox_cls = stack.enter_context(patch.object(er, "ExecutorInbox"))
        self.read_inbox = AsyncMock(side_effect=lambda: list(self.pending))
        self.inbox_cls.return_value.read = self.read_inbox
        self.inbox_cls.return_value.retire = AsyncMock()
        self.inbox_cls.return_value.keep_for = AsyncMock()
        self.prepare = stack.enter_context(
            patch.object(er, "prepare_run_from_item", new_callable=AsyncMock, return_value=None)
        )
        #: The run's end as finalize logs it: args[1] is its TerminalOutcome, None when it delivers nothing.
        self.logged = stack.enter_context(
            patch.object(er, "_log_work_finished", new_callable=AsyncMock)
        )


# Finalize settles the run's browser record in Redis: never let it reach a real one.
pytestmark = pytest.mark.usefixtures(
    "stored_conversation_source", "stored_conversation_app", "fake_redis"
)


@pytest.fixture(autouse=True)
def _carried_work_is_logged(conversation_runtime: Runtime) -> Iterator[None]:
    """Accept every carry run's WorkStarted on the conversation log."""
    with patch.object(er, "record_work_carried", AsyncMock(return_value=True)):
        yield


@pytest.fixture
def boundaries():
    with ExitStack() as stack:
        yield _Boundaries(stack)


class TestACompletedResultIsNeverDiscarded:
    """Regression for prod eefc68cc: Stop landed as the run finished, and the finished answer was thrown away."""

    async def test_a_run_not_said_to_be_stopped_is_a_finished_one(self, boundaries) -> None:
        """The default is the finished run: only the runner, which knows, says otherwise."""
        boundaries.stop_requested.return_value = True
        create_session("s1", RunKind.LIVE)

        await er._finalize_executor_run(_run(RunKind.LIVE), "the answer", "final")

        assert boundaries.logged.await_args.args[1].result_text == "the answer"


def _tool_turn(name: str, args: Mapping[str, object], call_id: str) -> list[AnyMessage]:
    return [
        AIMessage(content="", tool_calls=[{"name": name, "args": dict(args), "id": call_id}]),
        ToolMessage(content="ok", tool_call_id=call_id, name=name, status="success"),
    ]


def _delegation(*work: list[AnyMessage], outcome: str) -> list[AnyMessage]:
    finish = _tool_turn(FINISH_TASK_NAME, {"result": "report", "outcome": outcome}, "finish")
    return [HumanMessage(content=TASK), *(m for turn in work for m in turn), *finish]


class TestTheRunsDeclaredOutcomeIsCheckedAtFinalize:
    """The outcome the executor declares is checked against its own thread before delivery reads it."""

    async def _finalize(
        self, boundaries: _Boundaries, thread: list[AnyMessage]
    ) -> tuple[OutcomeReview, dict[str, Any]]:
        ctx = _executor_ctx()
        create_session("s1", RunKind.QUEUED)
        read = AsyncMock(side_effect=lambda c: State(messages=thread if c is ctx else []))
        with patch.object(er, "thread_state", read):
            async with log_context("executor_finalize_test"):
                await er._finalize_executor_run(_run(RunKind.QUEUED), "result", "final", ctx)
                event = dict(log.get())
        return boundaries.logged.await_args.args[1].review, event

    @pytest.mark.parametrize("waits", [True, False], ids=["ask", "done"])
    async def test_the_runs_browser_is_settled_before_its_end_is_logged(
        self, boundaries: _Boundaries, waits: bool
    ) -> None:
        """S4/S9: a run's end never told its browser, so an ask's browser died idle and a failed run's stayed on Working."""
        order: list[str] = []
        boundaries.logged.side_effect = lambda *_a, **_k: order.append("logged")
        settled = AsyncMock(side_effect=lambda *_a, **_k: order.append("browser"))
        work = _tool_turn("create_todo", {"title": "visa"}, "c1")
        if waits:
            asked = _tool_turn(ASK_USER_TOOL_NAME, {"question": "Signed in?"}, "ask")
            asked[-1] = ToolMessage(
                content="Signed in?", tool_call_id="ask", name=ASK_USER_TOOL_NAME
            )
            thread = [HumanMessage(content=TASK), *work, *asked]
        else:
            thread = _delegation(work, outcome="done")
        with patch.object(er, "after_run", settled):
            await self._finalize(boundaries, thread)

        assert order == ["browser", "logged"]
        settled.assert_awaited_once_with(
            "conv-1", USER_ID, "task-1", WorkOutcome.DONE, waits_on_user=waits
        )

    async def test_a_stopped_run_settles_its_browser_as_cancelled(
        self, boundaries: _Boundaries
    ) -> None:
        create_session("s1", RunKind.QUEUED)
        settled = AsyncMock()
        with patch.object(er, "after_run", settled):
            await er._finalize_executor_run(
                _run(RunKind.QUEUED), "partial", "final", cut=er.RunCut.STOPPED
            )

        settled.assert_awaited_once_with(
            "conv-1", USER_ID, "task-1", WorkOutcome.CANCELLED, waits_on_user=False
        )

    async def test_a_run_that_showed_an_approval_card_settles_its_browser_as_waiting_on_the_user(
        self, boundaries: _Boundaries
    ) -> None:
        create_session("s1", RunKind.QUEUED)
        settled = AsyncMock()
        card: ToolDataEntry = {"tool_name": "approval_request", "data": {"approval_id": "a1"}}
        thread = _delegation(_tool_turn("create_todo", {"title": "visa"}, "c1"), outcome="done")
        with (
            patch.object(er, "after_run", settled),
            patch.object(er, "session_approval_cards", return_value=(card,)),
        ):
            await self._finalize(boundaries, thread)

        settled.assert_awaited_once_with(
            "conv-1", USER_ID, "task-1", WorkOutcome.DONE, waits_on_user=True
        )

    async def test_a_browser_release_that_fails_still_logs_the_work_finished_and_raises(
        self, boundaries: _Boundaries
    ) -> None:
        """B6: an after_run error skipped _log_work_finished, so the work showed as running forever."""
        failed = AsyncMock(side_effect=RuntimeError("host down"))
        thread = _delegation(_tool_turn("create_todo", {"title": "visa"}, "c1"), outcome="done")
        with patch.object(er, "after_run", failed), pytest.raises(RuntimeError, match="host down"):
            await self._finalize(boundaries, thread)

        boundaries.logged.assert_awaited_once()

    async def test_a_run_that_asked_declares_nothing_and_waits_on_its_question(
        self, boundaries: _Boundaries
    ) -> None:
        asked = _tool_turn(ASK_USER_TOOL_NAME, {"question": "Which database?"}, "ask")
        asked[-1] = ToolMessage(
            content="Which database?", tool_call_id="ask", name=ASK_USER_TOOL_NAME
        )

        review, event = await self._finalize(boundaries, [HumanMessage(content=TASK), *asked])

        assert review == OutcomeReview(None, None, asked="Which database?")
        assert event["executor"] == {
            "outcome": None,
            "outcome_verified": False,
            "asked": True,
            "made_in_apps": 0,
        }

    async def test_an_unbacked_done_is_voiced_as_not_verified_and_named_in_the_wide_event(
        self, boundaries: _Boundaries
    ) -> None:
        problem = "done was declared but no work call succeeded"

        review, event = await self._finalize(boundaries, _delegation(outcome="done"))

        assert review == OutcomeReview(OutcomeState.DONE, problem)
        assert event["executor"] == {
            "outcome": "done",
            "outcome_verified": False,
            "asked": False,
            "made_in_apps": 0,
        }
        assert [(w["msg"], w["problem"]) for w in event["warnings"]] == [
            (f"{LogTag.AGENT} Executor outcome not verified", problem)
        ]

    async def test_what_the_run_made_in_an_app_is_handed_on_with_its_end(
        self, boundaries: _Boundaries
    ) -> None:
        """Founder: the draft's text never reached the chat agent, whose report said only "done"."""
        made = (MadeInApp(tool="GMAIL_CREATE_EMAIL_DRAFT", arguments={"body": "Can't."}),)
        thread = _delegation(_tool_turn("create_todo", {"title": "visa"}, "c1"), outcome="done")
        read = AsyncMock(return_value=made)

        with patch.object(er, "made_in_apps", read):
            _, event = await self._finalize(boundaries, thread)

        assert boundaries.logged.await_args.args[1].made == made
        assert last_await(read).args[0] == USER_ID
        assert event["executor"]["made_in_apps"] == 1

    async def test_a_reading_of_what_was_made_that_fails_keeps_the_review(
        self, boundaries: _Boundaries
    ) -> None:
        thread = _delegation(_tool_turn("create_todo", {"title": "visa"}, "c1"), outcome="done")
        failing = AsyncMock(side_effect=TimeoutError("classifier timed out"))

        with patch.object(er, "made_in_apps", failing):
            review, event = await self._finalize(boundaries, thread)

        assert boundaries.logged.await_args.args[1].made == ()
        assert review == OutcomeReview(OutcomeState.DONE, None)
        assert [e["error_type"] for e in event["errors"]] == ["TimeoutError"]

    async def test_a_verified_done_is_not_taken_for_a_question_to_the_user(
        self, boundaries: _Boundaries
    ) -> None:
        thread = _delegation(_tool_turn("create_todo", {"title": "visa"}, "c1"), outcome="done")

        review, event = await self._finalize(boundaries, thread)

        assert review == OutcomeReview(OutcomeState.DONE, None)
        assert review.asked is None
        assert "warnings" not in event

    async def test_a_decision_waiting_unread_starts_its_carry_run_before_the_finish_is_logged(
        self, boundaries: _Boundaries
    ) -> None:
        """A tap that lands while the run winds down: the carry run is logged first, so it alone reports."""
        boundaries.pending = [InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="task-1")]
        order: list[str] = []
        boundaries.logged.side_effect = lambda *_, **__: order.append("finished")
        carry = AsyncMock(side_effect=lambda *_: order.append("carried"))
        with patch.object(er, "_carry_pending_into_new_run", carry):
            await self._finalize(boundaries, _delegation(outcome="ask"))

        assert boundaries.logged.await_args.args[1].decision_waits is True
        assert order == ["carried", "finished", "carried"]
        run, ctx = carry.await_args_list[0].args
        assert (run.task_id, ctx is not None) == ("task-1", True)
        assert {call.args for call in boundaries.inbox_cls.call_args_list} == {("conv-1",)}

    async def test_a_thread_that_never_ran_has_read_no_decision(
        self, boundaries: _Boundaries
    ) -> None:
        boundaries.pending = [InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="task-1")]
        ctx = _executor_ctx()
        create_session("s1", RunKind.QUEUED)
        with patch.object(er, "thread_state", AsyncMock(return_value={})):
            await er._finalize_executor_run(_run(RunKind.QUEUED), "result", "final", ctx)

        assert boundaries.logged.await_args.args[1].decision_waits is True

    async def test_a_decision_the_run_already_read_leaves_nothing_waiting(
        self, boundaries: _Boundaries
    ) -> None:
        entry = InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="task-1")
        boundaries.pending = [entry]

        await self._finalize(boundaries, [as_interjection(entry), *_delegation(outcome="ask")])

        assert boundaries.logged.await_args.args[1].decision_waits is False

    @pytest.mark.parametrize(
        "pending",
        [
            InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="task-old"),
            InboxEntry(id="t1", text="also check spam"),
        ],
    )
    async def test_work_not_continuing_this_run_leaves_its_finish_to_be_reported(
        self, boundaries: _Boundaries, pending: InboxEntry
    ) -> None:
        boundaries.pending = [pending]

        await self._finalize(boundaries, _delegation(outcome="ask"))

        assert boundaries.logged.await_args.args[1].decision_waits is False

    async def test_a_run_whose_thread_cannot_be_read_does_not_wait_on_a_decision(
        self, boundaries: _Boundaries
    ) -> None:
        boundaries.pending = [InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="task-1")]
        create_session("s1", RunKind.QUEUED)
        unreadable = AsyncMock(side_effect=ConnectionError("checkpointer down"))
        with patch.object(er, "thread_state", unreadable):
            await er._finalize_executor_run(
                _run(RunKind.QUEUED), "result", "final", _executor_ctx()
            )

        assert boundaries.logged.await_args.args[1].decision_waits is False

    async def test_an_unreadable_inbox_still_delivers_the_result(
        self, boundaries: _Boundaries
    ) -> None:
        boundaries.read_inbox.side_effect = ConnectionError("redis down")
        create_session("s1", RunKind.QUEUED)
        with patch.object(
            er, "thread_state", AsyncMock(return_value=State(messages=_delegation(outcome="done")))
        ):
            await er._finalize_executor_run(
                _run(RunKind.QUEUED), "result", "final", _executor_ctx()
            )

        logged = boundaries.logged.await_args.args[1]
        assert (logged.result_text, logged.decision_waits) == ("result", False)

    async def test_a_failed_run_does_not_wait_on_a_decision(self, boundaries: _Boundaries) -> None:
        boundaries.pending = [InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="task-1")]
        create_session("s1", RunKind.QUEUED)

        await er._finalize_executor_run(_run(RunKind.QUEUED), "boom", "error", _executor_ctx())

        assert boundaries.logged.await_args.args[1].decision_waits is False

    async def test_a_review_that_cannot_read_the_thread_still_delivers_the_result(
        self, boundaries: _Boundaries
    ) -> None:
        create_session("s1", RunKind.QUEUED)
        unreadable = AsyncMock(side_effect=ConnectionError("checkpointer down"))
        with patch.object(er, "thread_state", unreadable):
            async with log_context("executor_finalize_test"):
                await er._finalize_executor_run(
                    _run(RunKind.QUEUED), "result", "final", _executor_ctx()
                )
                event = dict(log.get())

        assert boundaries.logged.await_args.args[1].result_text == "result"
        assert boundaries.logged.await_args.args[1].review is NOT_REVIEWED
        assert [(e["msg"], e["error_type"]) for e in event["errors"]] == [
            (f"{LogTag.AGENT} Executor outcome review failed", "ConnectionError")
        ]

    async def test_a_run_that_says_it_found_nothing_for_the_user_is_delivered_as_such(
        self, boundaries: _Boundaries
    ) -> None:
        finish = {"result": "report", "outcome": "done", "nothing_for_user": True}
        work = _tool_turn("create_todo", {"title": "visa"}, "c1")
        thread = [
            HumanMessage(content=TASK),
            *work,
            *_tool_turn(FINISH_TASK_NAME, finish, "finish"),
        ]

        review, _ = await self._finalize(boundaries, thread)

        assert review == OutcomeReview(OutcomeState.DONE, None, nothing_for_user=True)

    async def test_a_run_with_no_thread_to_read_is_delivered_unreviewed(
        self, boundaries: _Boundaries
    ) -> None:
        create_session("s1", RunKind.QUEUED)

        await er._finalize_executor_run(_run(RunKind.QUEUED), "result", "final")

        assert boundaries.logged.await_args.args[1].review is NOT_REVIEWED


class TestDoneSignalAndOrdering:
    @pytest.mark.parametrize("cancelled", [True, False])
    async def test_done_event_is_always_signalled(self, boundaries, cancelled) -> None:
        """The chat stream blocks on this event — a missed signal hangs the SSE until the wait timeout, regardless of how the run ended."""
        boundaries.stop_requested.return_value = cancelled
        session = create_session("s1", RunKind.LIVE)

        await er._finalize_executor_run(_run(RunKind.LIVE), "txt", "final")

        assert session.done_event.is_set()

    async def test_the_approval_cards_are_snapshotted_before_done_signal(self, boundaries) -> None:
        """Once done_event fires, a waiting todo run tears the session down — reading the cards after would race it."""
        session = create_session("s1", RunKind.LIVE)
        done_state_at_drain_time: list[bool] = []

        def _drain(_sid: str) -> tuple[ToolDataEntry, ...]:
            done_state_at_drain_time.append(session.done_event.is_set())
            return ()

        with patch.object(er, "session_approval_cards", side_effect=_drain):
            await er._finalize_executor_run(_run(RunKind.LIVE), "txt", "final")

        assert done_state_at_drain_time == [False]


async def test_a_live_run_carries_only_its_sessions_approval_cards_to_work_finished(
    boundaries,
) -> None:
    session = create_session("s1", RunKind.LIVE)
    session.tool_events.extend(
        [
            {"tool_data": {"tool_name": "tool_calls_data", "data": {"tool_call_id": "tc-1"}}},
            {"tool_data": {"tool_name": "approval_request", "data": {"approval_id": "a1"}}},
        ]
    )
    await er._finalize_executor_run(_run(RunKind.LIVE), "the digest", "final")
    outcome = boundaries.logged.await_args.args[1]
    assert [card["tool_name"] for card in outcome.approval_cards] == ["approval_request"]


class TestCancelStillCarriesHandedOverWork:
    """Adversarial test for the lock/hand-off lifecycle, written red-first."""

    async def test_stop_does_not_strand_work_handed_over_mid_run(self, boundaries) -> None:
        """BUG B: the user hands the running executor a second thing, then presses Stop."""
        boundaries.stop_requested.return_value = True
        create_session("s1", RunKind.QUEUED)
        boundaries.pending = [InboxEntry(id="e1", text="the handed-over ask")]
        boundaries.prepare.return_value = PreparedQueuedTask(
            run=_run(RunKind.QUEUED, stream_id="queued_next"),
            task="the handed-over ask",
            configurable={"stream_id": "queued_next"},
        )

        with patch.object(er, "run_executor_background", new_callable=AsyncMock) as spawn:
            await er._finalize_executor_run(
                _run(RunKind.QUEUED), "partial", "final", cut=er.RunCut.STOPPED
            )
            await asyncio.sleep(0)

        boundaries.inbox_cls.assert_called_with("conv-1")
        # A run is started to drain the inbox, seeded (not stuffed) with the ask;
        # the handed-over entry is never retired before a run is durably going to
        # take it, so a crash here cannot strand it.
        assert boundaries.prepare.await_args.args[1]["task"] == EXECUTOR_CARRY_TASK
        boundaries.inbox_cls.return_value.retire.assert_not_awaited()
        spawn.assert_awaited_once()
        assert boundaries.logged.await_args.kwargs == {"cut": er.RunCut.STOPPED}

    async def test_a_run_that_failed_setup_does_not_restart_itself_for_its_pending_work(
        self, boundaries
    ) -> None:
        """No context means no model call: the carried work would fail setup the same way, forever."""
        create_session("s1", RunKind.QUEUED)
        boundaries.pending = [InboxEntry(id="e1", text="the handed-over ask")]
        boundaries.prepare.return_value = PreparedQueuedTask(
            run=_run(RunKind.QUEUED, stream_id="queued_next"),
            task="the handed-over ask",
            configurable={"stream_id": "queued_next"},
        )

        with patch.object(er, "run_executor_background", new_callable=AsyncMock) as spawn:
            await er._finalize_executor_run(
                _run(RunKind.QUEUED), "Executor agent not available", "error"
            )
            await asyncio.sleep(0)

        spawn.assert_not_awaited()
        boundaries.inbox_cls.return_value.retire.assert_not_awaited()


class TestLockThenInboxHandoff:
    async def test_the_lock_is_released_then_the_inbox_is_rechecked(self, boundaries) -> None:
        create_session("s1", RunKind.QUEUED)

        await er._finalize_executor_run(_run(RunKind.QUEUED), "result", "final")

        boundaries.release.assert_awaited_once()
        boundaries.inbox_cls.assert_called_with("conv-1")
        boundaries.read_inbox.assert_awaited_once()

    async def test_carried_work_is_spawned_as_a_fresh_run(self, boundaries) -> None:
        create_session("s1", RunKind.QUEUED)
        boundaries.pending = [InboxEntry(id="e1", text="do the thing")]
        next_run = _run(RunKind.QUEUED, stream_id="queued_next")
        boundaries.prepare.return_value = PreparedQueuedTask(
            run=next_run,
            task="do the thing",
            configurable={"stream_id": "queued_next"},
        )

        with patch.object(er, "run_executor_background", new_callable=AsyncMock) as spawn:
            await er._finalize_executor_run(_run(RunKind.QUEUED), "result", "final")
            await asyncio.sleep(0)  # let the spawned task start

        spawn.assert_awaited_once_with(
            run=next_run,
            task="do the thing",
            configurable={"stream_id": "queued_next"},
        )

    async def test_a_stop_check_that_fails_still_frees_the_lock_and_carries_the_work(
        self, boundaries
    ) -> None:
        create_session("s1", RunKind.QUEUED)
        boundaries.stop_requested.side_effect = ConnectionError("redis is unreachable")
        boundaries.pending = [InboxEntry(id="e1", text="do the thing")]
        boundaries.prepare.return_value = PreparedQueuedTask(
            run=_run(RunKind.QUEUED, stream_id="queued_next"),
            task="do the thing",
            configurable={"stream_id": "queued_next"},
        )

        with (
            patch.object(er, "run_executor_background", new_callable=AsyncMock) as spawn,
            pytest.raises(ConnectionError),
        ):
            await er._finalize_executor_run(
                _run(RunKind.QUEUED), "partial", "final", cut=er.RunCut.STOPPED
            )
        await asyncio.sleep(0)

        boundaries.release.assert_awaited_once()
        spawn.assert_awaited_once()
        boundaries.logged.assert_not_awaited()

    async def test_an_empty_inbox_starts_no_second_run(self, boundaries) -> None:
        """Nothing was handed over, so nothing is carried — otherwise every run would spawn a successor with an empty task, forever."""
        create_session("s1", RunKind.QUEUED)

        with patch.object(er, "run_executor_background", new_callable=AsyncMock) as spawn:
            await er._finalize_executor_run(_run(RunKind.QUEUED), "result", "final")
            await asyncio.sleep(0)

        boundaries.prepare.assert_not_awaited()
        spawn.assert_not_awaited()


class _FakeRedisClient:
    """Just enough of the raw Redis surface for the busy-lock lifecycle."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int | None = None, nx: bool = False):
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    async def delete(self, key: str) -> None:
        self.store.pop(key, None)

    async def exists(self, key: str) -> int:
        return int(key in self.store)

    async def ttl(self, key: str) -> int:
        return -1 if key in self.store else -2

    async def hgetall(self, key: str) -> dict[str, str]:
        return {}


class _FakeRedisCache:
    def __init__(self) -> None:
        self.client = _FakeRedisClient()

    async def delete(self, key: str) -> None:
        await self.client.delete(key)


@contextmanager
def _real_lock_lifecycle(cache: _FakeRedisCache):
    """Drive finalize with the REAL lock functions over an in-memory Redis, so what the turn-start status reads afterwards is what the lock actually says."""
    with ExitStack() as stack:
        stack.enter_context(patch.object(eq, "redis_cache", cache))
        stack.enter_context(patch.object(running_registry, "redis_cache", cache))
        stack.enter_context(patch.object(executor_progress, "redis_cache", cache))
        stack.enter_context(patch.object(er, "stop_requested", AsyncMock(return_value=False)))
        stack.enter_context(patch.object(er, "_log_work_finished", new_callable=AsyncMock))
        stack.enter_context(patch.object(er, "ExecutorInbox")).return_value.read = AsyncMock(
            return_value=[]
        )
        yield


async def _status(conversation_id: str) -> str:
    return await build_executor_status_block(
        SectionContext(tier=AgentTier.COMMS, conversation_id=conversation_id)
    )


class TestTheBusyLockDoesNotOutliveTheResult:
    """The lock is what tells comms a task is in flight.

    Released only at the very end of finalize, it was still held while the user read the result —
    comms' next turn was handed "a background task is STILL RUNNING" about work it had already
    delivered — and anything that raised on the way there left it held for the full 30-minute TTL.
    """

    async def test_the_status_reads_idle_once_the_result_is_delivered(self) -> None:
        cache = _FakeRedisCache()
        cache.client.store[f"{EXECUTOR_BUSY_PREFIX}conv-1"] = build_lock_value("s1", "task-1")
        create_session("s1", RunKind.LIVE)

        with _real_lock_lifecycle(cache):
            assert await _status("conv-1") == executor_status_text(
                ExecutorActivity.RUNNING, "task-1", running=True
            ), "the lock must read as running before finalize"
            await er._finalize_executor_run(_run(RunKind.LIVE), "8 todos created", "final")
            assert await _status("conv-1") == executor_status_text(
                ExecutorActivity.IDLE, "", running=False
            )

    async def test_the_lock_is_released_even_when_the_handoff_blows_up(self) -> None:
        cache = _FakeRedisCache()
        lock_key = f"{EXECUTOR_BUSY_PREFIX}conv-1"
        cache.client.store[lock_key] = build_lock_value("s1", "task-1")
        create_session("s1", RunKind.QUEUED)

        with _real_lock_lifecycle(cache):
            with patch.object(
                er,
                "_carry_pending_into_new_run",
                new_callable=AsyncMock,
                side_effect=RuntimeError("boom"),
            ):
                with pytest.raises(RuntimeError):
                    await er._finalize_executor_run(_run(RunKind.QUEUED), "done", "final")

        assert lock_key not in cache.client.store

    async def test_a_stale_finalize_never_frees_a_newer_runs_lock(self) -> None:
        """Cancel_executor frees the lock and a NEW run acquires it; the OLD cancelled run's finalize firing later must leave that lock alone, or two executors end up running on one conversation."""
        cache = _FakeRedisCache()
        lock_key = f"{EXECUTOR_BUSY_PREFIX}conv-1"
        cache.client.store[lock_key] = build_lock_value("newer-stream", "task-9")
        create_session("s1", RunKind.QUEUED)

        with _real_lock_lifecycle(cache):
            await er._finalize_executor_run(_run(RunKind.QUEUED), "done", "final")

        assert cache.client.store[lock_key] == build_lock_value("newer-stream", "task-9")


class _FakeInboxRedisClient:
    """Just enough of the raw Redis list surface to run a real ExecutorInbox."""

    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {}

    async def rpush(self, key: str, *values: str) -> int:
        self.lists.setdefault(key, []).extend(values)
        return len(self.lists[key])

    async def lrange(self, key: str, start: int, end: int) -> list[str]:
        items = self.lists.get(key, [])
        return items[start:] if end == -1 else items[start : end + 1]

    async def lrem(self, key: str, count: int, value: str) -> int:
        items = self.lists.get(key, [])
        limit = len(items) if count == 0 else count
        removed, kept = 0, []
        for item in items:
            if item == value and removed < limit:
                removed += 1
                continue
            kept.append(item)
        self.lists[key] = kept
        return removed

    async def expire(self, key: str, ttl: int) -> bool:
        return True

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self.lists.pop(key, None)


class _FakeInboxCache:
    def __init__(self) -> None:
        self.client = _FakeInboxRedisClient()


class TestFinalizeCarriesOnlyWorkTheThreadNeverTook:
    """What a run actually delivered is read off its THREAD, not off a marker.

    An entry stays on the inbox until a LATER drain pass sees it committed, so a
    hand-off injected on a run's FINAL model call still looks pending at
    finalize. Carrying everything pending started a second run answering a
    request the finishing run had already answered; trusting a "delivered"
    marker written BEFORE the model call dropped work whenever that call failed.
    The checkpoint is the only thing that can tell those two apart.
    """

    @staticmethod
    def _committed(entry_id: str) -> HumanMessage:
        return HumanMessage(content="x", additional_kwargs={INBOX_ENTRY_ID: entry_id})

    async def test_committed_work_is_not_re_run_but_late_work_is(self) -> None:
        cache = _FakeInboxCache()

        with ExitStack() as stack:
            stack.enter_context(patch.object(ec, "redis_cache", cache))
            inbox = ec.ExecutorInbox("conv-1")
            await inbox.append("e1", "also check my calendar")  # committed on the last call
            await inbox.append("e2", "and book the flight")  # landed after it
            stack.enter_context(
                patch.object(er, "thread_messages", AsyncMock(return_value=[self._committed("e1")]))
            )
            prepare = stack.enter_context(
                patch.object(er, "prepare_run_from_item", new_callable=AsyncMock, return_value=None)
            )

            await er._carry_pending_into_new_run(_run(RunKind.QUEUED), _executor_ctx())
            still_pending = [entry.id for entry in await inbox.read()]

        prepare.assert_awaited_once()
        # The run is seeded to drain the inbox, not stuffed with the late work.
        assert last_await(prepare).args[1]["task"] == EXECUTOR_CARRY_TASK
        # e1 was committed to the thread, so it is retired. e2 was not — it stays
        # for the new run's own drain to inject, commit, and retire crash-safely.
        assert still_pending == ["e2"]

    async def test_the_carry_run_shows_as_the_work_of_the_run_it_carries_on(self) -> None:
        """An approval decided while the run wound down is redeemed by the carry run, on the asking work's item."""
        cache = _FakeInboxCache()

        with ExitStack() as stack:
            stack.enter_context(patch.object(ec, "redis_cache", cache))
            await ec.ExecutorInbox("conv-1").append("e1", "APPROVAL_READY ap_1: approved")
            stack.enter_context(patch.object(er, "thread_messages", AsyncMock(return_value=[])))
            start = stack.enter_context(
                patch.object(er, "_start_executor_run", new_callable=AsyncMock, return_value=True)
            )

            await er._carry_pending_into_new_run(_run(RunKind.QUEUED), _executor_ctx())

        assert last_await(start).kwargs["continues"] == "task-1"

    async def test_work_staged_into_a_model_call_that_failed_is_still_carried(self) -> None:
        """BUG: the run marked an entry delivered BEFORE the model call, so a call that then failed left it neither answered nor carried — it sat in Redis until its TTL."""
        cache = _FakeInboxCache()

        with ExitStack() as stack:
            stack.enter_context(patch.object(ec, "redis_cache", cache))
            inbox = ec.ExecutorInbox("conv-1")
            await inbox.append("e1", "also check my calendar")
            stack.enter_context(patch.object(er, "thread_messages", AsyncMock(return_value=[])))
            prepare = stack.enter_context(
                patch.object(er, "prepare_run_from_item", new_callable=AsyncMock, return_value=None)
            )

            await er._carry_pending_into_new_run(_run(RunKind.QUEUED), _executor_ctx())
            still_pending = [entry.id for entry in await inbox.read()]

        # Seeded to drain; the un-committed entry stays for that drain, never
        # retired before a run exists to take it.
        assert last_await(prepare).args[1]["task"] == EXECUTOR_CARRY_TASK
        assert still_pending == ["e1"]

    async def test_a_bare_stop_starts_no_run(self) -> None:
        """BUG: cancel_executor appends its interruption notice, and the cancelled run's own finalize read it back as pending work — so pressing Stop spawned a fresh run whose task WAS "the task you were working on was INTERRUPTED"."""
        cache = _FakeInboxCache()

        with ExitStack() as stack:
            stack.enter_context(patch.object(ec, "redis_cache", cache))
            inbox = ec.ExecutorInbox("conv-1")
            await inbox.announce_interruption(None)
            prepare = stack.enter_context(
                patch.object(er, "prepare_run_from_item", new_callable=AsyncMock, return_value=None)
            )

            await er._carry_pending_into_new_run(_run(RunKind.QUEUED), None)
            still_pending = [entry.text for entry in await inbox.read()]

        prepare.assert_not_awaited()
        assert still_pending == [INTERRUPTION_NOTICE]

    async def test_a_redirect_starts_a_run_and_leaves_the_entries_for_its_drain(self) -> None:
        cache = _FakeInboxCache()

        with ExitStack() as stack:
            stack.enter_context(patch.object(ec, "redis_cache", cache))
            inbox = ec.ExecutorInbox("conv-1")
            await inbox.announce_interruption("book the flight instead")
            prepare = stack.enter_context(
                patch.object(
                    er, "prepare_run_from_item", new_callable=AsyncMock, return_value=AsyncMock()
                )
            )
            spawn = stack.enter_context(patch.object(er, "_spawn_detached_run"))

            await er._carry_pending_into_new_run(_run(RunKind.QUEUED), None)
            still_pending = [entry.text for entry in await inbox.read()]

        spawn.assert_called_once()
        assert last_await(prepare).args[1]["task"] == EXECUTOR_CARRY_TASK
        # Both entries stay in the inbox, each keeping its own tag, for the new
        # run's drain to inject and retire — never stuffed into the seed task.
        assert still_pending == [INTERRUPTION_NOTICE, "book the flight instead"]


class TestExecutorRunSource:
    def test_a_configurable_with_no_source_is_background_work(self) -> None:
        run = ExecutorRun.from_configurable(
            {"user_id": USER_ID},
            identity=RunIdentity(
                stream_id="s1",
                conversation_id="conv-1",
                kind=RunKind.QUEUED,
                task_id="task-1",
                user_message_id=None,
            ),
        )

        assert run.source_category is SourceCategory.BG


class TestBuildRunItem:
    """The one serialized run-context shape, written by the queue and by the HIL resume store and read back by prepare_run_from_item.

    A renamed or dropped key here is invisible on write and only shows when a resumed run silently
    loses what a queued run kept.
    """

    def test_every_field_survives_the_round_trip_shape(self) -> None:
        item = build_run_item(
            task="triage my inbox",
            configurable={"user_id": "user-1", "thread_id": "conv-1"},
            identity=RunIdentity(
                stream_id="",
                conversation_id="conv-1",
                kind=RunKind.QUEUED,
                task_id="task-1",
                user_message_id="user-msg-1",
                bot_message_id="bot-msg-1",
            ),
        )

        assert item["task"] == "triage my inbox"
        assert item["task_id"] == "task-1"
        assert item["conversation_id"] == "conv-1"
        assert item["user_message_id"] == "user-msg-1"
        assert item["bot_message_id"] == "bot-msg-1"

    def test_a_plain_enqueue_carries_no_bot_message_id(self) -> None:
        """Only a HIL pause sets it; a queued run must still carry the key, as prepare_run_from_item reads it unconditionally."""
        item = build_run_item(
            task="t",
            configurable={"user_id": "user-1"},
            identity=RunIdentity(
                stream_id="",
                conversation_id="conv-1",
                kind=RunKind.QUEUED,
                task_id=None,
                user_message_id=None,
            ),
        )

        assert item["bot_message_id"] is None


def _count(name: str, labels: dict[str, str]) -> float:
    return REGISTRY.get_sample_value(f"{name}_count", labels) or 0.0


def _sum(name: str, labels: dict[str, str]) -> float:
    return REGISTRY.get_sample_value(f"{name}_sum", labels) or 0.0


def _counter(name: str, labels: dict[str, str]) -> float:
    """Read a Counter's own sample, which is its base name and not <name>_count."""
    return REGISTRY.get_sample_value(name, labels) or 0.0


class TestTerminalRunMetrics:
    """The terminal labels and the e2e boundary.

    A run's end status drives alerts and SLOs, so the exact literal on the
    collector is the contract.
    """

    async def test_error_run_records_error_status_and_a_zero_e2e_sample(self, boundaries) -> None:
        """Labelled lowercase error, and a stamp equal to the finalize instant is a real 0.0 sample."""
        boundaries.stop_requested.return_value = False
        run = replace(_run(RunKind.QUEUED), t_dispatch_perf=1234.5, queued=True)
        create_session("s1", RunKind.QUEUED)
        e2e_before = _count("executor_e2e_seconds", {"status": "error", "queued": "true"})
        error_before = _counter("executor_run_total", {"status": "error", "queued": "true"})
        success_before = _counter("executor_run_total", {"status": "success", "queued": "true"})

        with patch.object(time, "perf_counter", return_value=1234.5):
            await er._finalize_executor_run(run, "the model call failed", "error")

        assert (
            _count("executor_e2e_seconds", {"status": "error", "queued": "true"}) == e2e_before + 1
        )
        assert (
            _counter("executor_run_total", {"status": "error", "queued": "true"})
            == error_before + 1
        )
        assert (
            _counter("executor_run_total", {"status": "success", "queued": "true"})
            == success_before
        )

    async def test_cancelled_run_records_cancelled_status(self, boundaries) -> None:
        boundaries.stop_requested.return_value = True
        run = replace(_run(RunKind.QUEUED), t_dispatch_perf=1234.5, queued=True)
        create_session("s1", RunKind.QUEUED)
        before = _counter("executor_run_total", {"status": "cancelled", "queued": "true"})
        success_before = _counter("executor_run_total", {"status": "success", "queued": "true"})

        with patch.object(time, "perf_counter", return_value=1234.5):
            await er._finalize_executor_run(run, "partial text", "final", cut=er.RunCut.STOPPED)

        assert (
            _counter("executor_run_total", {"status": "cancelled", "queued": "true"}) == before + 1
        )
        assert (
            _counter("executor_run_total", {"status": "success", "queued": "true"})
            == success_before
        )


# A park re-arms the inbox in Redis: a per-test one, never the ambient client.
def _executor_ctx() -> SubagentExecutionContext:
    return SubagentExecutionContext(
        subagent_graph=MagicMock(),
        agent_name="executor_agent",
        config={"configurable": {}, "agent_name": "executor_agent"},
        configurable={},
        integration_id="executor",
        initial_state={},
    )


class TestARunHandsFinalizeWhatItProduced:
    """run_executor_background through the real execute step and finalize, down to its seams.

    The graph run, prep, delivery and the thread read are doubled; the busy lock, the
    inbox and the carry are real (fakeredis), so what a run leaves behind for the next
    one is what the real lifecycle leaves.
    """

    @contextmanager
    def _lifecycle(
        self,
        *,
        execute: Any = None,
        prepare: Any = None,
        committed: tuple[str, ...] = (),
    ) -> Generator[SimpleNamespace]:
        ctx = _executor_ctx()
        prepare = prepare or AsyncMock(return_value=(ctx, None))
        execute = execute or AsyncMock(return_value=SubagentOutcome(text="all done"))
        thread = [
            HumanMessage(content="x", additional_kwargs={INBOX_ENTRY_ID: entry_id})
            for entry_id in committed
        ]

        async def _thread_of(read_ctx: SubagentExecutionContext) -> list[HumanMessage]:
            return thread if read_ctx is ctx else []

        async def _state_of(read_ctx: SubagentExecutionContext) -> State:
            return State(messages=[*await _thread_of(read_ctx)])

        with ExitStack() as stack:
            enter = stack.enter_context
            enter(patch.object(er, "prepare_executor_execution", prepare))
            enter(patch.object(er, "execute_subagent_stream", execute))
            enter(patch.object(er, "make_session_writer", MagicMock()))
            enter(patch.object(er, "thread_messages", _thread_of))
            enter(patch.object(er, "thread_state", _state_of))
            deliver = enter(patch.object(er, "_log_work_finished", AsyncMock()))
            enter(patch.object(er, "release_lock_if_owned", AsyncMock()))
            enter(patch.object(er, "stop_requested", AsyncMock(return_value=False)))
            enter(patch("app.services.analytics_service.capture", MagicMock()))
            spawn = enter(patch.object(er, "_spawn_detached_run"))
            yield SimpleNamespace(deliver=deliver, spawn=spawn)

    @staticmethod
    async def _drive(inbox_ids: tuple[str, ...] = ()) -> None:
        inbox = ec.ExecutorInbox("conv-1")
        for entry_id in inbox_ids:
            await inbox.append(entry_id, f"handed over {entry_id}")
        await er.run_executor_background(
            run=_run(RunKind.LIVE), task=TASK, configurable={"user_id": USER_ID}
        )

    @staticmethod
    def _delivered(deliver: AsyncMock) -> tuple[str, str]:
        run, outcome = last_await(deliver).args
        assert run.stream_id == "s1"
        return outcome.result_text, outcome.result_type

    async def test_a_finished_run_delivers_its_answer_and_retires_what_it_absorbed(
        self, fake_redis: Any
    ) -> None:
        with self._lifecycle(committed=("e1",)) as h:
            await self._drive(inbox_ids=("e1",))

        assert self._delivered(h.deliver) == ("all done", "final")
        h.spawn.assert_not_called()
        assert await ec.ExecutorInbox("conv-1").read() == []

    async def test_the_graph_runs_on_the_prepared_context_and_streams_to_the_runs_writer(
        self, fake_redis: Any
    ) -> None:
        seen: list[SubagentExecutionContext | None] = []
        streamed = {"response": "hello"}

        async def _execute(
            *, ctx: SubagentExecutionContext | None, stream_writer: Any
        ) -> SubagentOutcome:
            seen.append(ctx)
            stream_writer(streamed)
            return SubagentOutcome(text="all done")

        with (
            self._lifecycle(execute=AsyncMock(side_effect=_execute)) as h,
            patch.object(er, "make_session_writer") as make,
            patch.object(er, "WorkDeltas") as deltas,
        ):
            deltas.return_value.wrap.side_effect = lambda writer: writer
            deltas.return_value.drain = AsyncMock()
            await self._drive()

        assert len(seen) == 1
        assert seen[0] is not None
        assert seen[0].agent_name == "executor_agent"
        make.return_value.assert_called_once_with(streamed)
        assert self._delivered(h.deliver) == ("all done", "final")

    async def test_a_run_whose_setup_raised_leaves_pending_work_for_the_next_run(
        self, fake_redis: Any
    ) -> None:
        recorder = WideEventRecorder()
        with (
            self._lifecycle(prepare=AsyncMock(side_effect=RuntimeError("no model"))) as h,
            patch("shared.py.wide_events._loguru", recorder),
        ):
            await self._drive(inbox_ids=("e1",))

        assert self._delivered(h.deliver) == (EXECUTOR_CRASH_MESSAGE, "error")
        h.spawn.assert_not_called()
        assert [e.id for e in await ec.ExecutorInbox("conv-1").read()] == ["e1"]
        warnings = recorder.event("executor_run")["warnings"]
        (warning,) = [w for w in warnings if "setup failed" in w["msg"]]
        assert warning["msg"] == (
            f"{LogTag.AGENT} Executor setup failed; pending work left for the next run"
        )
        assert (warning["conversation_id"], warning["task_id"]) == ("conv-1", "task-1")

    async def test_a_run_that_failed_after_setup_carries_the_work_handed_to_it(
        self, fake_redis: Any
    ) -> None:
        with self._lifecycle(execute=AsyncMock(side_effect=RuntimeError("graph exploded"))) as h:
            await self._drive(inbox_ids=("e1",))

        assert self._delivered(h.deliver) == (EXECUTOR_CRASH_MESSAGE, "error")
        h.spawn.assert_called_once()
        assert h.spawn.call_args.args[0].task == EXECUTOR_CARRY_TASK


@pytest.mark.parametrize(
    ("cut", "stopped_by", "said"),
    [
        ("stopped", StopBy.USER, "WORK_STOPPED_REPORT"),
        (None, StopBy.USER, "WORK_STOPPED_REPORT"),
        ("stopped", StopBy.GAIA, "WORK_STOPPED_BY_GAIA_REPORT"),
        ("stopped", None, "WORK_STOPPED_BY_GAIA_REPORT"),
        ("interrupted", StopBy.USER, "WORK_INTERRUPTED_REPORT"),
    ],
)
async def test_a_stopped_run_reports_who_stopped_it(
    fake_redis: Any, cut: str | None, stopped_by: StopBy | None, said: str
) -> None:
    """Regression: a stop comms issued itself told the user "You stopped this before it finished"."""
    run = _run(RunKind.LIVE)
    await request_stop(run.stream_id, stopped_by)
    stopped = er.TerminalOutcome(
        result_text="The executor_agent run ended without reporting a result, so nothing confirms any of it happened.",
        result_type="final",
        was_cancelled=True,
    )
    with (
        patch.object(er, "record_work_finished", new_callable=AsyncMock) as record,
        patch.object(er, "work_cards", new=AsyncMock(return_value=FoldedCards())),
    ):
        await er._log_work_finished(run, stopped, cut=er.RunCut(cut) if cut else None)
    report = last_await(record).args[4]
    assert last_await(record).args[3] is WorkOutcome.CANCELLED
    assert report.text == getattr(conversation_constants, said)
    assert report.interrupted is (cut == "interrupted")


@pytest.mark.parametrize(
    ("review", "awaits"),
    [
        (OutcomeReview(None, None, asked="Which database?"), True),
        (OutcomeReview(OutcomeState.DONE, None), False),
        (OutcomeReview(OutcomeState.SCHEDULE, None), False),
    ],
)
async def test_only_a_run_that_ended_asking_leaves_its_work_awaiting_the_users_answer(
    review: OutcomeReview, awaits: bool
) -> None:
    finished = er.TerminalOutcome(
        result_text="report",
        result_type="final",
        was_cancelled=False,
        review=review,
    )
    with (
        patch.object(er, "record_work_finished", new_callable=AsyncMock) as record,
        patch.object(er, "work_cards", new=AsyncMock(return_value=FoldedCards())),
    ):
        await er._log_work_finished(_run(RunKind.LIVE), finished, cut=None)
    assert last_await(record).args[4].awaits_decision is awaits


_CONNECT_CARD: ToolDataEntry = {
    "tool_name": INTEGRATION_CONNECTION_CARD,
    "data": {"integration_id": "resend", "integration_name": "Resend"},
}


@pytest.mark.parametrize(
    ("review", "source", "cards", "asked_by_card"),
    [
        (
            OutcomeReview(None, None, asked="Connect Resend?"),
            SourceCategory.UI,
            [_CONNECT_CARD],
            True,
        ),
        (OutcomeReview(None, None, asked="Connect Resend?"), SourceCategory.UI, [], False),
        (
            OutcomeReview(None, None, asked="Connect Resend?"),
            SourceCategory.BOT,
            [_CONNECT_CARD],
            False,
        ),
        (OutcomeReview(OutcomeState.DONE, None), SourceCategory.UI, [_CONNECT_CARD], False),
    ],
    ids=["card-in-the-app", "no-card", "chat-app-needs-the-link-said", "run-answered"],
)
async def test_a_run_ending_on_a_connect_card_the_user_sees_needs_no_second_word(
    review: OutcomeReview,
    source: SourceCategory,
    cards: list[ToolDataEntry],
    asked_by_card: bool,
) -> None:
    """Regression: the card is the ask; a narrating bubble and chips beside it repeated it."""
    finished = er.TerminalOutcome(
        result_text="report",
        result_type="final",
        was_cancelled=False,
        review=review,
    )
    with (
        patch.object(er, "record_work_finished", new_callable=AsyncMock) as record,
        patch.object(
            er, "work_cards", new=AsyncMock(return_value=FoldedCards(tool_data=tuple(cards)))
        ),
    ):
        await er._log_work_finished(_run(RunKind.LIVE, source_category=source), finished, cut=None)
    assert last_await(record).args[4].asked_by_card is asked_by_card


class TestWhatAStopCancels:
    async def test_a_finished_answer_is_not_cancelled_by_a_late_stop(self, boundaries) -> None:
        boundaries.stop_requested.return_value = True
        create_session("s1", RunKind.LIVE)

        await er._finalize_executor_run(_run(RunKind.LIVE), "the answer", "final")

        assert boundaries.logged.await_args.args[1].was_cancelled is False

    async def test_a_stopped_run_is_cancelled_when_its_own_stream_was_told_to_stop(
        self, boundaries
    ) -> None:
        boundaries.stop_requested.return_value = True
        create_session("s1", RunKind.LIVE)

        await er._finalize_executor_run(
            _run(RunKind.LIVE), "partial", "final", cut=er.RunCut.STOPPED
        )

        assert boundaries.logged.await_args.args[1].was_cancelled is True
        boundaries.stop_requested.assert_awaited_once_with("s1")

    async def test_finalizing_drops_the_runs_session(self, boundaries) -> None:
        create_session("s1", RunKind.LIVE)

        await er._finalize_executor_run(_run(RunKind.LIVE), "the answer", "final")

        assert get_session("s1") is None


def test_a_run_with_no_task_writes_its_frames_into_its_own_session() -> None:
    create_session("s-writer", RunKind.QUEUED)
    run = dataclasses.replace(_run(RunKind.QUEUED, stream_id="s-writer"), task_id=None)

    write, _ = er._stream_writer(run)
    write({"progress": "Looking"})

    session = get_session("s-writer")
    assert session is not None
    assert session.tool_events == [{"progress": "Looking"}]
    teardown_session("s-writer")


@pytest.mark.usefixtures("fake_redis")
class TestARunsEndIsLoggedAsItEnded:
    """_log_work_finished: the WorkFinished a run's end logs, with its report, cards and review."""

    @staticmethod
    async def _log(
        run: ExecutorRun,
        outcome: er.TerminalOutcome,
        *,
        cut: str | None = None,
        published: FoldedCards | None = None,
    ) -> SimpleNamespace:
        with (
            patch.object(er, "record_work_finished", new_callable=AsyncMock) as record,
            patch.object(
                er, "work_cards", new=AsyncMock(return_value=published or FoldedCards())
            ) as cards,
        ):
            await er._log_work_finished(run, outcome, cut=er.RunCut(cut) if cut else None)
        return SimpleNamespace(record=record, cards=cards)

    async def test_a_finished_run_logs_its_report_cards_what_it_made_review_and_image(self) -> None:
        image = ImageData(url="https://images.example.com/a.png", prompt="a chart")
        shown: ToolDataEntry = {"tool_name": "search", "data": {"q": "x"}}
        asked: ToolDataEntry = {"tool_name": "approval_request", "data": {"approval_id": "a1"}}
        made = (MadeInApp(tool="GOOGLECALENDAR_CREATE_EVENT", arguments={"summary": "Sync"}),)
        outcome = er.TerminalOutcome(
            result_text="the digest",
            result_type="final",
            was_cancelled=False,
            approval_cards=(asked,),
            review=OutcomeReview(OutcomeState.DONE, "no call sent it", nothing_for_user=True),
            made=made,
        )

        logged = await self._log(
            _run(RunKind.LIVE), outcome, published=FoldedCards(tool_data=(shown,), image=image)
        )

        logged.cards.assert_awaited_once_with("conv-1", ["task-1"])
        args, kwargs = logged.record.await_args
        assert args[:4] == ("conv-1", USER_ID, "task-1", WorkOutcome.DONE)
        assert args[4] == WorkReport(
            "the digest",
            (shown, asked),
            made,
            note=outcome_delivery_note(OutcomeState.DONE, "no call sent it"),
            nothing_for_user=True,
            image=image,
        )
        assert args[4].note
        assert kwargs == {"continued_by_decision": True}

    async def test_the_note_follows_the_outcome_the_run_declared(self) -> None:
        outcome = er.TerminalOutcome(
            result_text="r",
            result_type="final",
            was_cancelled=False,
            review=OutcomeReview(OutcomeState.SCHEDULE, None),
        )

        logged = await self._log(_run(RunKind.LIVE), outcome)

        note = logged.record.await_args.args[4].note
        assert note == outcome_delivery_note(OutcomeState.SCHEDULE, None)
        assert note != outcome_delivery_note(None, None)

    async def test_a_run_that_asked_is_narrated_as_its_question(self) -> None:
        outcome = er.TerminalOutcome(
            result_text="Which database?",
            result_type="final",
            was_cancelled=False,
            review=OutcomeReview(None, None, asked="Which database?"),
        )

        logged = await self._log(_run(RunKind.LIVE), outcome)

        report = logged.record.await_args.args[4]
        assert report.note == outcome_delivery_note(None, None, asked=True)
        assert "waits on their answer" in report.note
        assert report.awaits_decision is True

    @pytest.mark.parametrize(
        ("todo", "execution"), [("todo-1", None), (None, "ex-1"), ("todo-1", "ex-1")]
    )
    async def test_a_todo_or_workflow_run_is_not_continued_by_a_decision(
        self, todo: str | None, execution: str | None
    ) -> None:
        run = replace(_run(RunKind.LIVE), active_todo_id=todo, workflow_execution_id=execution)
        outcome = er.TerminalOutcome(result_text="r", result_type="final", was_cancelled=False)

        logged = await self._log(run, outcome)

        assert logged.record.await_args.kwargs == {"continued_by_decision": False}

    @pytest.mark.parametrize(
        ("result_type", "cancelled", "cut", "ended_as"),
        [
            ("final", False, None, WorkOutcome.DONE),
            ("error", False, None, WorkOutcome.FAILED),
            ("error", True, None, WorkOutcome.CANCELLED),
            ("final", False, "stopped", WorkOutcome.CANCELLED),
            ("final", False, "interrupted", WorkOutcome.CANCELLED),
        ],
    )
    async def test_the_outcome_names_how_the_run_ended(
        self, result_type: str, cancelled: bool, cut: str | None, ended_as: WorkOutcome
    ) -> None:
        outcome = er.TerminalOutcome(
            result_text="r", result_type=result_type, was_cancelled=cancelled
        )

        logged = await self._log(_run(RunKind.LIVE), outcome, cut=cut)

        assert logged.record.await_args.args[3] is ended_as

    @pytest.mark.parametrize("task_id", [None, ""])
    async def test_a_run_with_no_logged_work_logs_nothing(self, task_id: str | None) -> None:
        outcome = er.TerminalOutcome(result_text="r", result_type="final", was_cancelled=False)

        logged = await self._log(replace(_run(RunKind.LIVE), task_id=task_id), outcome)

        logged.record.assert_not_awaited()
        logged.cards.assert_not_awaited()


class TestTheRunsStreamWriter:
    def test_a_step_dispatched_run_also_publishes_its_cards(self) -> None:
        with (
            patch.object(er, "make_session_writer") as make,
            patch.object(er, "WorkDeltas") as deltas,
        ):
            writer, drain = er._stream_writer(_run(RunKind.LIVE, stream_id="s7"))

        make.assert_called_once_with("s7")
        deltas.assert_called_once_with("conv-1", "task-1")
        deltas.return_value.wrap.assert_called_once_with(make.return_value)
        assert writer is deltas.return_value.wrap.return_value
        assert drain is deltas.return_value.drain

    async def test_a_run_with_no_logged_work_writes_only_its_stream(self) -> None:
        with (
            patch.object(er, "make_session_writer") as make,
            patch.object(er, "WorkDeltas") as deltas,
        ):
            writer, drain = er._stream_writer(replace(_run(RunKind.LIVE), task_id=None))

        assert writer is make.return_value
        deltas.assert_not_called()
        await drain()


class TestFinalizeHandsOnHowTheRunEnded:
    async def test_a_final_answer_signals_done_without_a_reason(self, boundaries) -> None:
        with patch.object(er, "signal_executor_done") as done:
            await er._finalize_executor_run(_run(RunKind.LIVE), "the answer", "final")

        done.assert_called_once_with("s1", failed=False, reason=None)


class TestFinalizeOnlyReviewsAFinalAnswer:
    async def test_a_failed_run_is_not_reviewed(self, boundaries) -> None:
        with patch.object(er, "_review_outcome", new_callable=AsyncMock) as review:
            await er._finalize_executor_run(_run(RunKind.LIVE), "boom", "error", _executor_ctx())

        review.assert_not_awaited()
        assert boundaries.logged.await_args.args[1].review == NOT_REVIEWED

    async def test_a_final_answer_without_a_context_is_not_reviewed(self, boundaries) -> None:
        with patch.object(er, "_review_outcome", new_callable=AsyncMock) as review:
            await er._finalize_executor_run(_run(RunKind.LIVE), "done", "final")

        review.assert_not_awaited()


class TestStartingACarryRun:
    async def test_a_run_the_log_refuses_releases_its_lock_and_closes_its_stream(self) -> None:
        prepared = SimpleNamespace(run=SimpleNamespace(stream_id="s9"))
        with (
            patch.object(
                er, "_prepare_executor_run", new=AsyncMock(return_value=prepared)
            ) as prepare,
            patch.object(er, "record_work_carried", new=AsyncMock(return_value=False)) as carried,
            patch.object(er, "release_lock_if_owned", new_callable=AsyncMock) as release,
            patch.object(er, "teardown_session") as teardown,
            patch.object(er, "_spawn_detached_run") as spawn,
        ):
            started = await er._start_executor_run(
                "conv-1", AuthenticatedUser(user_id=USER_ID), TASK
            )

        assert started is False
        task_id = last_await(prepare).args[3]
        carried.assert_awaited_once_with("conv-1", USER_ID, task_id, None)
        release.assert_awaited_once_with("conv-1", "s9", task_id)
        teardown.assert_called_once_with("s9")
        spawn.assert_not_called()

    async def test_a_run_carrying_on_ended_work_is_logged_as_continuing_it(self) -> None:
        prepared = SimpleNamespace(run=SimpleNamespace(stream_id="s9"))
        with (
            patch.object(
                er, "_prepare_executor_run", new=AsyncMock(return_value=prepared)
            ) as prepare,
            patch.object(er, "record_work_carried", new=AsyncMock(return_value=True)) as carried,
            patch.object(er, "_spawn_detached_run") as spawn,
        ):
            started = await er._start_executor_run(
                "conv-1", AuthenticatedUser(user_id=USER_ID), TASK, continues="t-asked"
            )

        assert started is True
        task_id = last_await(prepare).args[3]
        carried.assert_awaited_once_with("conv-1", USER_ID, task_id, Continuing("t-asked"))
        spawn.assert_called_once_with(prepared, "conv-1")


class TestARunPausedAtItsTimeSlot:
    """GAIA's clock ending a run is no Stop: prod told users "You stopped this before it finished"."""

    async def test_its_work_stays_open_with_no_report_and_nothing_carried(self) -> None:
        paused = er.TerminalOutcome(result_text="", result_type="final", was_cancelled=False)
        with (
            patch.object(er, "record_work_finished", new_callable=AsyncMock) as record,
            patch.object(er, "work_cards", new=AsyncMock(return_value=FoldedCards())),
        ):
            await er._log_work_finished(_run(RunKind.LIVE), paused, cut=er.RunCut.PAUSED)

        record.assert_not_awaited()

    async def test_finalize_carries_no_pending_work_into_a_rival_run(self, boundaries) -> None:
        create_session("s1", RunKind.LIVE)
        with patch.object(er, "_hand_on_pending_work", new_callable=AsyncMock) as carry:
            await er._finalize_executor_run(_run(RunKind.LIVE), "", "final", cut=er.RunCut.PAUSED)

        carry.assert_not_awaited()
        assert boundaries.logged.await_args.kwargs["cut"] is er.RunCut.PAUSED

    async def test_its_browser_stays_open_for_the_run_that_continues_it(self, boundaries) -> None:
        """A paused run's end read as a Stop: after_run released the browser its continuation resumes on."""
        create_session("s1", RunKind.LIVE)
        settled = AsyncMock()
        with patch.object(er, "after_run", settled):
            await er._finalize_executor_run(_run(RunKind.LIVE), "", "final", cut=er.RunCut.PAUSED)

        settled.assert_not_awaited()

    async def test_a_run_its_owner_does_not_continue_queues_its_own_continuation(
        self, fake_redis: Any
    ) -> None:
        run = replace(_run(RunKind.LIVE), workflow_execution_id="exec-9")
        with (
            patch.object(er, "_run_executor", AsyncMock(return_value=er.RunCut.PAUSED)),
            patch.object(er, "queue_continuation", new_callable=AsyncMock) as queued,
        ):
            cut = await er.run_executor_background(run=run, task="the task", configurable={})

        assert cut is er.RunCut.PAUSED
        conversation_id, item = last_await(queued).args
        assert conversation_id == run.conversation_id
        assert (item["task"], item["task_id"], item["resumes"]) == ("the task", run.task_id, True)
        assert item["workflow_execution_id"] == "exec-9"
        # The continuation takes over the lock this run kept, named by its stream.
        assert item["paused_stream_id"] == run.stream_id

    async def test_a_todo_run_is_left_to_the_job_that_owns_it(self) -> None:
        run = replace(_run(RunKind.LIVE), owner_continues=True)
        with (
            patch.object(er, "_run_executor", AsyncMock(return_value=er.RunCut.PAUSED)) as ran,
            patch.object(er, "queue_continuation", new_callable=AsyncMock) as queued,
        ):
            await er.run_executor_background(run=run, task="the task", configurable={})

        ran.assert_awaited_once_with(run, "the task", {})
        queued.assert_not_awaited()


class TestAContinuationIsQueued:
    """A paused run's work is held alive until the job that continues it is due."""

    @pytest.mark.parametrize(
        ("attempt", "delay", "task_id"), [(0, 0, "task-1"), (2, 180, "task-1"), (0, 0, None)]
    )
    async def test_its_work_lives_until_the_job_is_due(
        self, attempt: int, delay: int, task_id: str | None
    ) -> None:
        item = {"task": "t", "resumes": True, **({"task_id": task_id} if task_id else {})}
        pool = MagicMock()
        with (
            patch.object(er, "hold_run_alive", new_callable=AsyncMock) as alive,
            patch(f"{er.__name__}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
            patch.object(er, "enqueue_worker_job", new_callable=AsyncMock) as enqueue,
            patch.object(er, "datetime") as clock,
        ):
            clock.now.return_value = datetime(2026, 12, 4, tzinfo=UTC)
            await er.queue_continuation("conv-1", cast(Any, item), attempt)

        clock.now.assert_called_once_with(UTC)
        alive.assert_awaited_once_with(
            "conv-1", build_lock_value(None, task_id or ""), ttl_seconds=delay + EXECUTOR_ALIVE_TTL
        )
        enqueue.assert_awaited_once_with(
            pool,
            CONTINUE_EXECUTOR_RUN_TASK,
            "conv-1",
            item,
            attempt,
            _defer_until=datetime(2026, 12, 4, tzinfo=UTC) + timedelta(seconds=delay),
        )


class TestAPausedRunKeepsItsConversation:
    """No other run may advance a paused thread before its continuation resumes it."""

    async def test_its_lock_is_kept_for_the_continuation_and_its_session_torn_down(
        self, boundaries
    ) -> None:
        create_session("s1", RunKind.LIVE)
        with (
            patch.object(er, "_release_executor_lock", new_callable=AsyncMock) as release,
            patch.object(er, "_hand_on_pending_work", new_callable=AsyncMock),
        ):
            await er._finalize_executor_run(_run(RunKind.LIVE), "", "final", cut=er.RunCut.PAUSED)

        release.assert_not_awaited()
        assert get_session("s1") is None

    @pytest.mark.parametrize("task_id", ["task-1", None])
    async def test_a_continuation_that_cannot_be_queued_ends_the_work(
        self, task_id: str | None
    ) -> None:
        run = replace(_run(RunKind.LIVE), task_id=task_id)
        with (
            patch.object(er, "_run_executor", AsyncMock(return_value=er.RunCut.PAUSED)),
            patch.object(
                er, "queue_continuation", AsyncMock(side_effect=ConnectionError("redis down"))
            ),
            patch.object(er, "end_paused_work", new_callable=AsyncMock) as ended,
        ):
            cut = await er.run_executor_background(run=run, task="t", configurable={})

        assert cut is er.RunCut.PAUSED
        ended.assert_awaited_once_with(
            run.conversation_id, run.user.user_id, task_id or "", run.stream_id
        )


@pytest.mark.usefixtures("fake_redis")
class TestAPausedRunsWorkIsStillOpen:
    async def test_open_work_is_continued(self) -> None:
        state = SimpleNamespace(work=[SimpleNamespace(task_id="task-1")])
        ports = SimpleNamespace(log=SimpleNamespace(state=AsyncMock(return_value=state)))
        with patch.object(er, "runtime_ports", return_value=ports):
            assert await er.paused_work_open("conv-1", "user-1", "task-1")

        ports.log.state.assert_awaited_once_with("conv-1", "user-1")

    async def test_work_a_stop_ended_is_not_continued(self) -> None:
        state = SimpleNamespace(work=[SimpleNamespace(task_id="another-task")])
        ports = SimpleNamespace(log=SimpleNamespace(state=AsyncMock(return_value=state)))
        with patch.object(er, "runtime_ports", return_value=ports):
            assert not await er.paused_work_open("conv-1", "user-1", "task-1")

    async def test_work_in_a_deleted_chat_is_not_continued(self) -> None:
        missing = AsyncMock(side_effect=ConversationNotFoundError("conv-1"))
        ports = SimpleNamespace(log=SimpleNamespace(state=missing))
        with patch.object(er, "runtime_ports", return_value=ports):
            assert not await er.paused_work_open("conv-1", "user-1", "task-1")

    async def test_ending_paused_work_is_recorded_even_when_its_lock_cannot_be_freed(
        self,
    ) -> None:
        """With Redis down the lock lapses on its TTL, but the work must still read as ended."""
        with (
            patch.object(er, "record_work_finished", new_callable=AsyncMock) as finished,
            patch.object(
                er, "break_holder_lock", AsyncMock(side_effect=ConnectionError("redis down"))
            ),
            pytest.raises(ConnectionError),
        ):
            await er.end_paused_work("conv-1", "user-1", "t1", "queued_s1")

        finished.assert_awaited_once()

    async def test_ending_paused_work_frees_its_lock_and_fails_the_work(
        self, fake_redis: Any
    ) -> None:
        await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}conv-1", build_lock_value("queued_s1", "t1"))
        with patch.object(er, "record_work_finished", new_callable=AsyncMock) as finished:
            await er.end_paused_work("conv-1", "user-1", "t1", "queued_s1")

        assert await fake_redis.get(f"{EXECUTOR_BUSY_PREFIX}conv-1") is None
        finished.assert_awaited_once_with(
            "conv-1",
            "user-1",
            "t1",
            WorkOutcome.FAILED,
            WorkReport(conversation_constants.WORK_NOT_CONTINUED_REPORT),
        )
