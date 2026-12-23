"""Choosing between the playbook replay and the agent for one workflow fire.

The choice is the whole point: replay only while the frozen sequence still
matches the workflow the user has, and when a replay stops partway, finish the
run on the agent while telling it exactly what already happened. Getting the
fallback wrong sends the same email twice, so that hand-off is asserted on
content, not on "the agent was called".
"""

import asyncio
from collections.abc import Awaitable, Callable, Generator, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
import json
from typing import ClassVar, Literal
from unittest.mock import AsyncMock, MagicMock, call, patch
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from prometheus_client import REGISTRY
import pytest

from app.agents.prompts.playbook_prompts import (
    PLAYBOOK_FALLBACK_TEMPLATE,
    PLAYBOOK_SUSPECT_FALLBACK_TEMPLATE,
)
from app.agents.tools.playbook_tools import read_run_record as read_run_record_tool
from app.agents.tools.run_record import append_call
from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.constants.agents import (
    PLAYBOOK_FALLBACK_CONTEXT_KEY,
    PLAYBOOK_HEAL_ATTEMPT_LIMIT,
    PLAYBOOK_REPLAY_STREAM_ID_PREFIX,
    PLAYBOOK_SUSPECT_STREAK_LIMIT,
    AgentTag,
    wrap_agent_payload,
)
from app.constants.briefing import BriefItemSource
from app.constants.cache import WORKFLOW_FIRE_ADMISSION_PREFIX, WORKFLOW_FIRE_ADMISSION_TTL
from app.constants.log_tags import LogTag
from app.constants.notifications import ProactiveMessageClass
from app.constants.workflows import WorkflowDelivery
from app.models.briefing_state_models import BriefingStateDocument
from app.models.conversation_log_models import (
    ConversationState,
    Entry,
    LiveWork,
    RejectReason,
    ReplySettled,
    WorkflowFired,
    WorkOutcome,
)
from app.models.playbook_models import (
    PlaybookDocument,
    PlaybookRunOutcome,
    PlaybookRunStatus,
    ToolStep,
)
from app.models.user_models import AuthenticatedUser, UserDocument
from app.models.workflow_execution_models import (
    RecordedCall,
    RunEndReason,
    RunMode,
    RunPathReason,
    WorkflowExecutionDocument,
)
from app.models.workflow_models import (
    PlaybookDiscard,
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowStep,
)
from app.services.conversation.outcome import EntryOutcome
from app.services.conversation.ports import EntryRejected
from app.services.conversation.work_log import WorkReport
from app.services.conversation_service import OpenedConversation
from app.services.workflow.conversation_service import build_selected_workflow_data
from app.services.workflow.execution_service import (
    PlaybookFallbackFailed,
    PlaybookReplayRefused,
    WorkflowRunContinues,
)
from app.services.workflow.notifications import WorkflowRunResult
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.lifecycle import HEAL_STATUSES
from app.services.workflow.playbook.metrics import REPLAY_STATUSES
from app.services.workflow.playbook.runner import (
    FALLBACK_LINE_MAX_CHARS,
    PlaybookRunResult,
    ReplayFire,
)
from app.services.workflow.playbook.workflow_hash import workflow_hash
from app.utils.errors import ConversationStoreError
from app.utils.timezone import Timezone
from app.workers.tasks.workflow_tasks import (
    AGENT_CLOSE,
    AGENT_RUN_SUMMARY,
    HEAL_RUN_SUMMARY,
    OVERLAPPED_AWAITING_APPROVAL_SUMMARY,
    OVERLAPPED_SUMMARY,
    REPLAY_CANCELLED_SUMMARY,
    REPLAY_FLAGGED_SUMMARY,
    REPLAY_NARRATION_FAILED_SUMMARY,
    REPLAY_STOPPED_SUMMARY,
    REPLAY_SUMMARY,
    SHORTCUT_DISCARDED_SUMMARY,
    FireClose,
    PendingHeal,
    _fallback_note,
    _in_run_timezone,
    _notify_run_finished,
    execute_workflow_as_chat,
    execute_workflow_as_playbook,
    execute_workflow_by_id,
)
from shared.py.conversation_wire import ReplyOutcome, ToolDataEntry
from tests.helpers import last_await, present
from tests.unit.services.conversation.log_helpers import EMPTY
from tests.workflow_run_ledger import RunLedger

MODULE = "app.workers.tasks.workflow_tasks"
EXECUTION_SERVICE = "app.services.workflow.execution_service"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"


@pytest.fixture(autouse=True)
def _onboarded_user() -> Iterator[None]:
    user = UserDocument.model_validate(
        {"email": "user@example.com", "onboarding": {"completed": True}}
    )
    with patch(f"{MODULE}.user_repository.get", AsyncMock(return_value=user)):
        yield


@pytest.fixture(autouse=True)
def _no_analytics():
    with patch(f"{MODULE}.capture"):
        yield


@pytest.fixture(autouse=True)
def _no_run_link() -> Iterator[None]:
    """Mint no run link: these assert the delivered text as the run wrote it."""
    with patch(f"{MODULE}.attach_link", AsyncMock(return_value=None)):
        yield


_EVERY_FIVE_MINUTES = TriggerConfig(type=TriggerType.SCHEDULE, cron_expression="*/5 * * * *")


def _workflow() -> Workflow:
    return Workflow(
        delivery=WorkflowDelivery.NOW,
        id="wf_1",
        user_id=USER_ID,
        title="Daily agenda",
        description="Mail the agenda",
        prompt="Mail me today's agenda",
        steps=[
            WorkflowStep(
                id="s1",
                title="Read calendar",
                description="Read it",
                category="calendar",
            )
        ],
        trigger_config=TriggerConfig(type=TriggerType.MANUAL),
    )


def _playbook(workflow: Workflow, *, stale: bool = False) -> PlaybookDocument:
    return PlaybookDocument(
        playbook_id="pb_1",
        workflow_id=workflow.id or "",
        user_id=present(workflow.user_id),
        workflow_hash=(
            "a-different-workflow" if stale else workflow_hash(workflow.prompt, workflow.steps)
        ),
        description="Mail the day's agenda",
        steps=[ToolStep(id="events", tool="list_events", args={})],
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _agent_run(*tool_names: str) -> AsyncMock:
    """Stand in for execute_workflow_as_chat: its trace is its record, opened with the replay's calls."""

    async def run(
        workflow: Workflow,
        user: AuthenticatedUser,
        context: dict[str, object],
        *,
        execution_id: str,
        replayed: Sequence[RecordedCall] = (),
        close: FireClose = AGENT_CLOSE,
    ) -> tuple[str, list[RecordedCall]]:
        del close
        return "conv_1", [*replayed, *(RecordedCall(tool_name=name) for name in tool_names)]

    return AsyncMock(side_effect=run)


class _Harness:
    """Every seam around the path choice, mocked. The choice itself is real."""

    def __init__(self, workflow: Workflow) -> None:
        self.workflow = workflow
        self.scheduler = AsyncMock()
        self.scheduler.get_task = AsyncMock(return_value=workflow)
        self.execution = MagicMock()
        self.execution.execution_id = "exec_1"
        self.complete_execution = AsyncMock()
        self.create_execution = AsyncMock(return_value=self.execution)
        #: The one insert that records a fire that never ran, already closed.
        self.skipped_row = AsyncMock(side_effect=lambda document: document)
        self.chat = _agent_run("agent_tool")
        self.playbook_run = AsyncMock()
        self.get_for_workflow = AsyncMock(return_value=None)
        self.record_run_outcome = AsyncMock(return_value=None)
        self.increment_heal_attempts = AsyncMock(return_value=None)
        self.delete_revision = AsyncMock(return_value=True)
        self.update_workflow = AsyncMock(return_value=None)
        self.add_messages = AsyncMock()
        self.platform_delivery = AsyncMock()
        self.brief_create = AsyncMock()
        self.tiered_limit = AsyncMock()
        self.log = MagicMock()
        #: The conversation the fire is admitted to, the admission key's Redis calls, and the
        #: work the conversation's log holds live. Every fire is admitted before the quota
        #: charge and the batch drain, so these belong to every harness.
        self.conversation = AsyncMock(return_value="conv_1")
        self.acquire = AsyncMock(return_value=True)
        self.admission_held = AsyncMock(side_effect=self._held_token)
        self.release = AsyncMock()
        self.live_work: tuple[LiveWork, ...] = ()
        self.log_state = AsyncMock(side_effect=self._log_state)
        #: The replay's liveness renewal.
        self.alive_task = MagicMock()
        self.alive = AsyncMock(return_value=self.alive_task)
        self.drain = AsyncMock(return_value=[{"id": "evt_1"}])
        #: Seams a single test needs on top of the shared set, entered last so
        #: they win over anything the harness already patched.
        self.extra: list = []

    async def _held_token(self, key: str) -> str | None:
        return str(self.acquire.await_args.args[1]) if self.acquire.await_args else None

    async def _log_state(self, conversation_id: str, user_id: str) -> ConversationState:
        return EMPTY.model_copy(update={"work": self.live_work})

    def hold(self, holder: str, *, awaiting: tuple[str, ...] = ()) -> None:
        """Make the conversation's log hold live work named holder, waiting on awaiting, so the fire finds it busy."""
        self.live_work = (
            LiveWork(task_id=holder, cause_through=1, answers=(), pending_approvals=awaiting),
        )

    def playbook_event(self) -> dict[str, object]:
        """Return the playbook wide-event namespace this fire stamped.

        The namespace is the only way to tell from production why a run took the
        path it did, so it is asserted as a contract, not as incidental logging.
        """
        for entry in self.log.set_ns.call_args_list:
            if entry.args and entry.args[0] == "playbook":
                return dict(entry.kwargs)
        return {}

    def patches(self) -> list:
        return [
            patch(f"{MODULE}.workflow_scheduler", self.scheduler),
            patch(f"{MODULE}.create_execution", self.create_execution),
            patch(f"{MODULE}.complete_execution", self.complete_execution),
            # A fire that never ran is recorded through execution_service's own helper.
            patch(
                f"{EXECUTION_SERVICE}.workflow_executions_repository.record_skipped",
                self.skipped_row,
            ),
            patch(f"{MODULE}.execute_workflow_as_chat", self.chat),
            patch(f"{MODULE}.execute_workflow_as_playbook", self.playbook_run),
            patch(
                f"{MODULE}.playbook_repository.get_for_workflow",
                self.get_for_workflow,
            ),
            patch(
                f"{MODULE}.playbook_repository.record_run_outcome",
                self.record_run_outcome,
            ),
            patch(
                f"{MODULE}.playbook_repository.delete_revision",
                self.delete_revision,
            ),
            patch(
                f"{MODULE}.playbook_repository.increment_heal_attempts",
                self.increment_heal_attempts,
            ),
            patch(
                f"{MODULE}.workflow_repository.update_for_user",
                self.update_workflow,
            ),
            patch(f"{MODULE}.log_playbook_run", self.add_messages),
            patch(f"{MODULE}.notify_workflow_result", self.platform_delivery),
            patch(
                "app.services.briefing.held.pending_brief_items_repository.create",
                self.brief_create,
            ),
            patch(
                f"{MODULE}.workflow_repository.find_system_workflow",
                AsyncMock(return_value=MagicMock(activated=True)),
            ),
            # brief_will_carry's state and winback reads: no dormancy, and no brief
            # has gone unanswered.
            patch(
                "app.services.briefing.held.briefing_state_repository.state_for",
                AsyncMock(side_effect=lambda user_id: BriefingStateDocument(user_id=user_id)),
            ),
            patch(
                "app.services.briefing.lookback.briefing_repository.list_recent",
                AsyncMock(return_value=[]),
            ),
            patch(f"{MODULE}.enforce_tiered_limit", self.tiered_limit),
            patch(
                f"{MODULE}.conversation_repository.find_workflow_conversation_id",
                self.conversation,
            ),
            patch(
                f"{MODULE}.redis_cache",
                MagicMock(
                    client=MagicMock(set=self.acquire, get=self.admission_held, delete=self.release)
                ),
            ),
            patch(
                f"{MODULE}.runtime_ports",
                MagicMock(return_value=MagicMock(log=MagicMock(state=self.log_state))),
            ),
            patch(f"{MODULE}.keep_alive", self.alive),
            patch(f"{MODULE}.drain_trigger_batch", self.drain),
            patch(f"{MODULE}.reschedule_if_refilled", AsyncMock()),
            patch(f"{MODULE}.log", self.log),
        ] + self.extra

    def admission_token(self) -> str:
        """Return the token this fire took its conversation's admission key with."""
        self.acquire.assert_awaited_once()
        return str(last_await(self.acquire).args[1])

    def summary(self) -> str:
        """Report what the execution record says this fire did."""
        if self.skipped_row.await_args:
            return str(self.skipped().summary)
        return str(last_await(self.complete_execution).kwargs["summary"])

    def skipped(self) -> WorkflowExecutionDocument:
        """Return the row recorded for a fire that never ran."""
        self.skipped_row.assert_awaited_once()
        return last_await(self.skipped_row).args[0]

    def discard_record(self) -> PlaybookDiscard:
        """Report what this fire wrote onto the workflow about the shortcut it dropped."""
        self.update_workflow.assert_awaited_once()
        update = last_await(self.update_workflow).args[2]
        assert update.last_playbook_discard is not None
        return update.last_playbook_discard

    def delivered_text(self) -> str:
        """Return what the user reads in the conversation for this fire's replay."""
        self.add_messages.assert_awaited_once()
        return str(last_await(self.add_messages).args[3])


async def _fire(harness: _Harness) -> str:
    """Fire the workflow with every seam in place and return the task's result."""
    with ExitStack() as stack:
        for patcher in harness.patches():
            stack.enter_context(patcher)
        return await execute_workflow_by_id({}, harness.workflow.id or "")


@pytest.mark.regression
@pytest.mark.parametrize("finish_fails", [False, True])
async def test_a_replay_stays_alive_until_its_finish_is_saved_or_refused(
    finish_fails: bool,
) -> None:
    """Regression for #1947 review: liveness ended before the finish save, which a store retry can outlast."""
    workflow = _workflow()
    alive = MagicMock()
    held_during_finish: list[bool] = []

    async def finish(*_: object) -> None:
        held_during_finish.append(not alive.cancel.called)
        if finish_fails:
            raise ConversationStoreError(message="conversation store log append failed")

    replayed = PlaybookRunResult(ok=True, text="Agenda sent.", trace=[], llm_calls=0)
    with (
        patch(f"{MODULE}._log_fire", AsyncMock(return_value=("conv_1", MagicMock()))),
        patch(f"{MODULE}.record_work_carried", AsyncMock(return_value=True)),
        patch(f"{MODULE}.keep_alive", AsyncMock(return_value=alive)),
        patch(f"{MODULE}.run_playbook", AsyncMock(return_value=replayed)),
        patch(f"{MODULE}._finish_replay_work", finish),
    ):
        replay = execute_workflow_as_playbook(
            workflow,
            AuthenticatedUser(user_id=USER_ID),
            {},
            _playbook(workflow),
            execution_id="exec_1",
        )
        if finish_fails:
            with pytest.raises(ConversationStoreError):
                await replay
        else:
            assert await replay == ("conv_1", replayed)

    assert held_during_finish == [True]
    alive.cancel.assert_called_once_with()


async def test_replay_runs_when_the_workflow_hash_matches() -> None:
    workflow = _workflow()
    harness = _Harness(workflow)
    playbook = _playbook(workflow)
    harness.get_for_workflow = AsyncMock(return_value=playbook)
    harness.playbook_run = AsyncMock(
        return_value=(
            "conv_1",
            PlaybookRunResult(
                ok=True,
                text="Agenda sent.",
                trace=[RecordedCall(tool_name="list_events")],
                llm_calls=1,
            ),
        )
    )

    await _fire(harness)

    harness.playbook_run.assert_awaited_once()
    harness.chat.assert_not_awaited()
    trace = harness.complete_execution.call_args.kwargs["trace"]
    assert [call.tool_name for call in trace] == ["list_events"]


async def test_a_replay_is_recorded_on_its_run_with_the_playbook_it_replayed(
    run_ledger: RunLedger,
) -> None:
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(
        return_value=("conv_1", PlaybookRunResult(ok=True, text="Agenda sent.", llm_calls=1))
    )

    await _fire(harness)

    assert run_ledger.run_path.await_args_list == [
        call(
            "exec_1",
            run_mode=RunMode.REPLAY,
            playbook_id="pb_1",
            playbook_reason=RunPathReason.WORKFLOW_HASH_MATCH,
        )
    ]
    assert last_await(harness.complete_execution).kwargs.get("end_reason") is None


async def test_a_run_with_no_playbook_is_recorded_as_the_agents(run_ledger: RunLedger) -> None:
    harness = _Harness(_workflow())

    await _fire(harness)

    assert run_ledger.run_path.await_args_list == [
        call(
            "exec_1",
            run_mode=RunMode.AGENT,
            playbook_id=None,
            playbook_reason=RunPathReason.NO_PLAYBOOK,
        )
    ]


async def test_a_run_the_agent_fails_is_closed_as_the_agents_error(run_ledger: RunLedger) -> None:
    harness = _Harness(_workflow())
    harness.chat = AsyncMock(side_effect=RuntimeError("gmail exploded"))

    with pytest.raises(RuntimeError, match="^gmail exploded$"):
        await _fire(harness)

    closed = last_await(harness.complete_execution).kwargs
    assert (closed["status"], closed["end_reason"]) == ("failed", RunEndReason.AGENT_ERROR)


async def test_the_agent_runs_when_the_workflow_hash_no_longer_matches() -> None:
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow, stale=True))

    await _fire(harness)

    harness.playbook_run.assert_not_awaited()
    harness.chat.assert_awaited_once()
    harness.record_run_outcome.assert_not_awaited()


async def test_the_agent_runs_when_the_workflow_has_no_playbook() -> None:
    harness = _Harness(_workflow())

    await _fire(harness)

    harness.playbook_run.assert_not_awaited()
    harness.chat.assert_awaited_once()


async def test_a_fire_carrying_a_wait_met_note_runs_on_the_agent_that_reads_it() -> None:
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

    await _fire_with_context(harness, {"wait_met": "The user just connected Gmail."})

    harness.playbook_run.assert_not_awaited()
    harness.chat.assert_awaited_once()
    ran_workflow, ran_user, context = last_await(harness.chat).args
    assert ran_workflow.id == workflow.id
    assert ran_user.user_id == USER_ID
    assert context["wait_met"] == "The user just connected Gmail."
    assert last_await(harness.chat).kwargs == {
        "execution_id": harness.execution.execution_id,
        "replayed": (),
        "close": AGENT_CLOSE,
    }
    harness.log.set_ns.assert_any_call("playbook", mode="agent", reason="wait_met", llm_calls=0)


@pytest.mark.parametrize("status", [PlaybookRunStatus.SUSPECT, PlaybookRunStatus.FAILED])
async def test_a_distrusted_playbook_sends_the_fire_to_the_agent_to_heal(
    status: PlaybookRunStatus,
) -> None:
    """Seen live: a suspect playbook was replayed again on the next fire, went suspect again, and was deleted by the streak limit before the heal brief ever reached an agent."""
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(
        return_value=_playbook(workflow).model_copy(
            update={
                "last_run_status": status,
                "last_run_reason": "fetch returned nothing",
            }
        )
    )

    await _fire(harness)

    harness.playbook_run.assert_not_awaited()
    harness.chat.assert_awaited_once()


async def test_a_playbook_lookup_failure_still_runs_the_workflow() -> None:
    """A playbook store outage must cost the replay, never the user's run."""
    harness = _Harness(_workflow())
    harness.get_for_workflow = AsyncMock(side_effect=RuntimeError("database down"))

    await _fire(harness)

    harness.playbook_run.assert_not_awaited()
    harness.chat.assert_awaited_once()


async def test_a_successful_replay_records_success() -> None:
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(
        return_value=("conv_1", PlaybookRunResult(ok=True, text="done", llm_calls=1))
    )

    await _fire(harness)

    harness.record_run_outcome.assert_awaited_once_with(
        workflow.id,
        workflow.user_id,
        PlaybookRunOutcome(PlaybookRunStatus.SUCCESS, reason=None, counts_toward_streak=True),
        playbook_id="pb_1",
        revision=0,
    )
    assert harness.delivered_text() == "done", "a trusted result is delivered as it is"
    harness.delete_revision.assert_not_awaited()


async def test_a_stopped_replay_records_failure_and_falls_back_to_the_agent() -> None:
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(
        return_value=(
            "conv_1",
            PlaybookRunResult(
                ok=False,
                failure="Playbook stopped at step 2 (send_email): rejected argument 'body'.",
                completed=["events (list_events) -> 12 events"],
                trace=[RecordedCall(tool_name="list_events")],
                llm_calls=0,
            ),
        )
    )

    await _fire(harness)

    harness.record_run_outcome.assert_awaited_once_with(
        workflow.id,
        workflow.user_id,
        PlaybookRunOutcome(
            PlaybookRunStatus.FAILED,
            reason="Playbook stopped at step 2 (send_email): rejected argument 'body'.",
            counts_toward_streak=True,
        ),
        playbook_id="pb_1",
        revision=0,
    )
    harness.chat.assert_awaited_once()
    # A stopped replay leaves the turn to the agent run that takes over.
    harness.add_messages.assert_not_awaited()


async def test_the_fallback_run_is_told_what_already_happened() -> None:
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(
        return_value=(
            "conv_1",
            PlaybookRunResult(
                ok=False,
                failure="Playbook stopped at step 2 (send_email): rejected argument 'body'.",
                completed=["events (list_events) -> 12 events"],
                trace=[RecordedCall(tool_name="list_events")],
            ),
        )
    )

    await _fire(harness)

    context = harness.chat.call_args.args[2]
    note = context[PLAYBOOK_FALLBACK_CONTEXT_KEY]
    assert "events (list_events) -> 12 events" in note
    assert "send_email" in note
    assert "Do not repeat them" in note


async def test_the_fallback_keeps_the_replays_calls_on_the_execution_record() -> None:
    """The replay's side effects are history the next run has to be able to read."""
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(
        return_value=(
            "conv_1",
            PlaybookRunResult(
                ok=False,
                failure="Playbook stopped at step 2 (send_email): boom.",
                completed=["events (list_events) -> 12 events"],
                trace=[RecordedCall(tool_name="list_events")],
            ),
        )
    )

    await _fire(harness)

    trace = harness.complete_execution.call_args.kwargs["trace"]
    assert [call.tool_name for call in trace] == ["list_events", "agent_tool"]


async def test_a_replay_the_user_stopped_hands_nothing_over_and_records_nothing_against_it() -> (
    None
):
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    stopped = PlaybookRunResult(
        ok=False,
        stopped=True,
        failure="Playbook stopped at step 2 (send_email): the replay was stopped.",
        trace=[RecordedCall(tool_name="list_events")],
        llm_calls=2,
    )
    harness.playbook_run = AsyncMock(return_value=("conv_1", stopped))

    await _fire(harness)

    assert harness.playbook_event() == {
        "mode": "replay",
        "reason": "stopped_by_user",
        "playbook_id": "pb_1",
        "llm_calls": 2,
    }
    harness.chat.assert_not_awaited()
    harness.record_run_outcome.assert_not_awaited()
    harness.add_messages.assert_not_awaited()
    harness.platform_delivery.assert_not_awaited()
    assert harness.summary() == REPLAY_CANCELLED_SUMMARY
    assert last_await(harness.complete_execution).kwargs["trace"] == stopped.trace


def _stopped_replay() -> tuple[str, PlaybookRunResult]:
    return (
        "conv_1",
        PlaybookRunResult(
            ok=False,
            failure="Playbook stopped at step 2 (send_email): boom.",
            completed=["events (list_events) -> 12 events"],
            trace=[RecordedCall(tool_name="list_events")],
        ),
    )


async def test_a_fallback_that_outlives_its_job_continues_and_is_never_recorded_failed() -> None:
    """A slow fallback hands its wait on: failing it while its run goes on would be a false failure."""
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(return_value=_stopped_replay())
    harness.chat = AsyncMock(side_effect=WorkflowRunContinues("execution continues"))

    with patch(f"{MODULE}.tell_user", AsyncMock()) as notify:
        await _fire(harness)

    harness.complete_execution.assert_not_awaited()
    notify.assert_not_awaited()


async def test_a_fallback_that_raises_still_records_the_replays_calls() -> None:
    """The replay's calls happened whether or not the agent got to finish."""
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(return_value=_stopped_replay())
    harness.chat = AsyncMock(side_effect=RuntimeError("agent exploded"))

    with (
        patch(f"{MODULE}.tell_user", AsyncMock()),
        pytest.raises(PlaybookFallbackFailed, match="^agent exploded$"),
    ):
        await _fire(harness)

    harness.complete_execution.assert_awaited_once()
    kwargs = last_await(harness.complete_execution).kwargs
    assert kwargs["status"] == "failed"
    assert kwargs["error_message"] == "agent exploded"
    assert kwargs["conversation_id"] == "conv_1"
    assert [call.tool_name for call in kwargs["trace"]] == ["list_events"]


async def test_a_failed_outcome_write_after_a_replay_still_records_its_calls() -> None:
    """Same rule one step earlier: the playbook bookkeeping failing must not erase what the replay already did."""
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(return_value=_stopped_replay())
    harness.record_run_outcome = AsyncMock(side_effect=ConnectionError("database away"))

    with (
        patch(f"{MODULE}.tell_user", AsyncMock()),
        pytest.raises(PlaybookFallbackFailed, match="^database away$"),
    ):
        await _fire(harness)

    kwargs = last_await(harness.complete_execution).kwargs
    assert kwargs["status"] == "failed"
    assert kwargs["error_message"] == "database away"
    assert [call.tool_name for call in kwargs["trace"]] == ["list_events"]
    harness.chat.assert_not_awaited()


def _replays_counted(status: PlaybookRunStatus) -> float:
    return REGISTRY.get_sample_value("gaia_playbook_replay_total", {"status": status.value}) or 0.0


@pytest.mark.parametrize(
    ("result", "status"),
    [
        (PlaybookRunResult(ok=True, text="done", llm_calls=1), PlaybookRunStatus.SUCCESS),
        (
            PlaybookRunResult(ok=True, text="t", suspect="empty", trace=[], llm_calls=1),
            PlaybookRunStatus.SUSPECT,
        ),
        (PlaybookRunResult(ok=False, failure="stopped", llm_calls=0), PlaybookRunStatus.FAILED),
    ],
    ids=["success", "suspect", "failed"],
)
async def test_each_replay_is_counted_once_by_its_outcome(
    result: PlaybookRunResult, status: PlaybookRunStatus
) -> None:
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(return_value=("conv_1", result))
    before = {each: _replays_counted(each) for each in REPLAY_STATUSES}

    await _fire(harness)

    after = {each: _replays_counted(each) for each in before}
    assert {each: after[each] - before[each] for each in before} == {
        each: 1.0 if each is status else 0.0 for each in before
    }


def _suspect_replay(
    reason: str, *, source: Literal["record", "narration"] = "record"
) -> tuple[str, PlaybookRunResult]:
    return (
        "conv_1",
        PlaybookRunResult(
            ok=True,
            text="Nothing on the calendar today.",
            suspect=reason,
            suspect_source=source,
            trace=[RecordedCall(tool_name="list_events")],
            llm_calls=1,
        ),
    )


def _recorded(playbook: PlaybookDocument, streak: int) -> PlaybookDocument:
    """Return the document record_run_outcome hands back after a suspect run."""
    return playbook.model_copy(
        update={"last_run_status": PlaybookRunStatus.SUSPECT, "suspect_streak": streak}
    )


@pytest.mark.asyncio
class TestSuspectReplay:
    """A replay that finished but whose result is not trusted.

    It is not delivered. Nothing stopped, so the agent must not rerun the side
    effects blind, but a confident wrong brief must never reach the user
    either: the fire is finished by the agent, told what already ran and why
    the result was not trusted, exactly like a replay that stopped partway.
    A playbook that keeps producing suspect results has to go.
    """

    REASON = "step events (list_events) returned no items"

    @pytest.mark.parametrize("source", ["record", "narration"])
    async def test_records_suspect_with_the_reason_whatever_flagged_it(
        self, source: Literal["record", "narration"]
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay(self.REASON, source=source))
        harness.record_run_outcome = AsyncMock(return_value=_recorded(playbook, 1))

        await _fire(harness)

        harness.record_run_outcome.assert_awaited_once_with(
            workflow.id,
            workflow.user_id,
            PlaybookRunOutcome(
                PlaybookRunStatus.SUSPECT,
                reason=self.REASON,
                counts_toward_streak=source == "record",
            ),
            playbook_id="pb_1",
            revision=0,
        )

    async def test_the_agent_finishes_the_fire_told_why_and_what_already_ran(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        conversation_id, result = _suspect_replay(self.REASON)
        harness.playbook_run = AsyncMock(
            return_value=(
                conversation_id,
                result.model_copy(update={"completed": ["events (list_events) -> 0 events"]}),
            )
        )
        harness.record_run_outcome = AsyncMock(return_value=_recorded(playbook, 1))

        await _fire(harness)

        harness.chat.assert_awaited_once()
        note = harness.chat.call_args.args[2][PLAYBOOK_FALLBACK_CONTEXT_KEY]
        assert self.REASON in note
        assert "events (list_events) -> 0 events" in note
        assert "Do not repeat them" in note
        assert "rewriting the playbook or disabling it" in note

    async def test_the_untrusted_result_is_neither_written_nor_notified(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay(self.REASON))
        harness.record_run_outcome = AsyncMock(return_value=_recorded(playbook, 1))

        await _fire(harness)

        harness.add_messages.assert_not_awaited()
        harness.platform_delivery.assert_not_awaited()

    async def test_the_record_keeps_the_replays_calls_ahead_of_the_agents(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay(self.REASON))
        harness.record_run_outcome = AsyncMock(return_value=_recorded(playbook, 1))
        harness.chat = _agent_run("send_email")

        await _fire(harness)

        kwargs = last_await(harness.complete_execution).kwargs
        assert kwargs["status"] == "success"
        assert [call.tool_name for call in kwargs["trace"]] == [
            "list_events",
            "send_email",
        ]
        assert kwargs["summary"] == REPLAY_FLAGGED_SUMMARY.format(reason=self.REASON)

    async def test_a_streak_at_the_limit_deletes_the_playbook_before_the_agent_runs(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay(self.REASON))
        harness.record_run_outcome = AsyncMock(
            return_value=_recorded(playbook, PLAYBOOK_SUSPECT_STREAK_LIMIT)
        )

        await _fire(harness)

        harness.delete_revision.assert_awaited_once_with(
            workflow.id, workflow.user_id, playbook_id="pb_1", revision=0
        )
        harness.chat.assert_awaited_once()
        warnings = [
            call
            for call in harness.log.warning.call_args_list
            if call.kwargs.get("reason") == "suspect_streak_exhausted"
        ]
        assert len(warnings) == 1
        kwargs = warnings[0].kwargs
        assert kwargs["workflow_id"] == workflow.id
        assert kwargs["playbook_id"] == playbook.playbook_id
        assert kwargs["suspect_reason"] == self.REASON

    async def test_a_streak_below_the_limit_keeps_the_playbook(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay(self.REASON))
        harness.record_run_outcome = AsyncMock(
            return_value=_recorded(playbook, PLAYBOOK_SUSPECT_STREAK_LIMIT - 1)
        )

        await _fire(harness)

        harness.delete_revision.assert_not_awaited()
        harness.chat.assert_awaited_once()

    async def test_the_wide_event_names_the_outcome_and_reason(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay(self.REASON))
        harness.record_run_outcome = AsyncMock(
            return_value=_recorded(playbook, PLAYBOOK_SUSPECT_STREAK_LIMIT)
        )

        await _fire(harness)

        event = harness.playbook_event()
        assert event["mode"] == "agent"
        assert event["reason"] == "replay_suspect"
        assert event["outcome"] == "suspect"
        assert event["suspect_reason"] == self.REASON
        assert event["disabled"] is True
        assert event["llm_calls"] == 1

    async def test_a_trusted_replay_reports_a_success_outcome(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(
            return_value=(
                "conv_1",
                PlaybookRunResult(ok=True, text="done", llm_calls=1),
            )
        )

        await _fire(harness)

        event = harness.playbook_event()
        assert event["mode"] == "replay"
        assert event["outcome"] == "success"
        harness.chat.assert_not_awaited()


@pytest.mark.asyncio
class TestPlaybookWideEvent:
    """What each path stamps on the run's wide event.

    mode, reason and llm_calls are how anyone answers "why did this
    workflow not replay?" from production, and how the cost saving is measured
    at all. Wrong or missing values are invisible in review and in the UI, so
    they are pinned here rather than left as incidental logging.
    """

    async def test_a_workflow_with_no_playbook_says_so(self) -> None:
        harness = _Harness(_workflow())

        await _fire(harness)

        assert harness.playbook_event() == {
            "mode": "agent",
            "reason": "no_playbook",
            "llm_calls": 0,
        }

    async def test_an_edited_workflow_names_the_stale_hash(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow, stale=True)
        harness.get_for_workflow = AsyncMock(return_value=playbook)

        await _fire(harness)

        event = harness.playbook_event()
        assert event["mode"] == "agent"
        assert event["reason"] == "stale_workflow_hash"
        assert event["llm_calls"] == 0
        assert event["playbook_id"] == playbook.playbook_id

    async def test_a_failed_lookup_is_distinguishable_from_having_no_playbook(
        self,
    ) -> None:
        """Both fall back to the agent, so only the reason tells them apart."""
        harness = _Harness(_workflow())
        harness.get_for_workflow = AsyncMock(side_effect=RuntimeError("database down"))

        await _fire(harness)

        assert harness.playbook_event() == {
            "mode": "agent",
            "reason": "lookup_failed",
            "llm_calls": 0,
        }

    async def test_a_clean_replay_reports_the_model_calls_it_actually_spent(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(
            return_value=(
                "conv_1",
                PlaybookRunResult(
                    ok=True,
                    text="done",
                    trace=[RecordedCall(tool_name="list_todos")],
                    llm_calls=1,
                ),
            )
        )

        await _fire(harness)

        event = harness.playbook_event()
        assert event["mode"] == "replay"
        assert event["reason"] == "workflow_hash_match"
        assert event["llm_calls"] == 1
        assert event["playbook_id"] == playbook.playbook_id


@pytest.mark.unit
class TestWorkflowHash:
    """The fingerprint a stored playbook is validated against on every run.

    The digest is written into the playbook document and compared on every later
    run of that workflow. It therefore has to mean the same thing across
    processes, deploys and restarts: if the digest for an unchanged workflow
    ever moves, every playbook already stored stops matching and every workflow
    silently falls back to reasoning each run, which is exactly the cost this
    feature exists to avoid.
    """

    def _steps(self) -> list[WorkflowStep]:
        return [
            WorkflowStep(
                id="s1",
                title="Fetch mail",
                category="gmail",
                description="Read the inbox",
            )
        ]

    def test_the_digest_of_a_known_workflow_is_pinned(self) -> None:
        """A golden value, because the failure mode is invisible otherwise."""
        assert (
            workflow_hash("Mail the agenda", self._steps())
            == "06df0ed3e452637317211d5ded39f8376f0e6a918cf8cd8ff26ecf37d95f7caf"
        )

    def test_the_same_workflow_hashes_the_same_every_time(self) -> None:
        assert workflow_hash("Mail the agenda", self._steps()) == workflow_hash(
            "Mail the agenda", self._steps()
        )

    def test_editing_the_prompt_changes_the_digest(self) -> None:
        """A rewritten prompt asks a different question, so the frozen sequence must stop being trusted."""
        assert workflow_hash("Mail the agenda", self._steps()) != workflow_hash(
            "Mail the agenda and the weather", self._steps()
        )

    def test_editing_a_step_changes_the_digest(self) -> None:
        """Every step field is part of what the playbook was written against."""
        base = self._steps()
        for field, value in (
            ("id", "s2"),
            ("title", "Fetch calendar"),
            ("category", "calendar"),
            ("description", "Read the calendar"),
        ):
            edited = [base[0].model_copy(update={field: value})]
            assert workflow_hash("Mail the agenda", base) != workflow_hash(
                "Mail the agenda", edited
            ), field

    def test_reordering_the_steps_changes_the_digest(self) -> None:
        """A playbook freezes an order, so a reordered workflow is a new one."""
        second = WorkflowStep(
            id="s2", title="Send mail", category="gmail", description="Send the digest"
        )
        forward = [*self._steps(), second]
        assert workflow_hash("Mail the agenda", forward) != workflow_hash(
            "Mail the agenda", list(reversed(forward))
        )


@pytest.mark.asyncio
class TestStoppedReplayWideEvent:
    """What a partly-run replay leaves behind for the next run and for support.

    A replay that stops is the one case where BOTH paths ran, so the record has
    to say the replay was tried, name the playbook, and keep the replay's own
    calls ahead of the agent's. Losing any of that either hides that a playbook
    is drifting or lets the next run repeat a side effect.
    """

    @staticmethod
    def _stopped(workflow):
        return AsyncMock(
            return_value=(
                "conv_1",
                PlaybookRunResult(
                    ok=False,
                    text="",
                    trace=[RecordedCall(tool_name="list_todos")],
                    llm_calls=1,
                    failure="Playbook stopped at step 2 (send_email): rejected argument 'body'.",
                ),
            )
        )

    async def test_a_stopped_replay_is_reported_as_a_replay_that_stopped(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = self._stopped(workflow)

        await _fire(harness)

        event = harness.playbook_event()
        assert event["mode"] == "agent", "the agent finished the run"
        assert event["reason"] == "replay_stopped", (
            "must be distinguishable from a workflow that never had a playbook"
        )
        assert event["playbook_id"] == playbook.playbook_id
        assert event["llm_calls"] == 1, "the replay's own model call still cost the user"

    async def test_the_stop_is_logged_with_the_failure_that_caused_it(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = self._stopped(workflow)

        await _fire(harness)

        warnings = [
            call
            for call in harness.log.warning.call_args_list
            if "replay stopped" in str(call.args[0]).lower()
        ]
        assert len(warnings) == 1
        kwargs = warnings[0].kwargs
        assert kwargs["workflow_id"] == workflow.id
        assert kwargs["playbook_id"] == playbook.playbook_id
        assert "send_email" in kwargs["failure"], (
            "without the failure text nobody can tell why the playbook drifted"
        )

    async def test_the_replays_calls_come_before_the_agents_on_the_record(self) -> None:
        """Order is the record of what already happened, in the order it happened."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = self._stopped(workflow)
        harness.chat = _agent_run("send_email")

        await _fire(harness)

        trace = last_await(harness.complete_execution).kwargs["trace"]

        assert [call.tool_name for call in trace] == ["list_todos", "send_email"]


def _finished_replay(text: str = "Agenda sent.") -> tuple[str, PlaybookRunResult]:
    return (
        "conv_1",
        PlaybookRunResult(
            ok=True,
            text=text,
            trace=[RecordedCall(tool_name="list_events")],
            llm_calls=1,
        ),
    )


@pytest.mark.asyncio
class TestReplayCompletionNotification:
    """A finished replay is delivered the way an agent run is delivered.

    The executor path routes the result by the workflow's delivery mode: pushed
    to the user's linked platforms plus the in-app heads-up, held for the next
    brief, or kept silent. A replay used to write the conversation turn and
    stop, so a user who asked to be notified stopped hearing from the workflow
    the moment a playbook was written, and the review label never reached them.
    """

    async def test_a_finished_replay_notifies_with_the_delivered_text(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_finished_replay())

        await _fire(harness)

        harness.platform_delivery.assert_awaited_once()
        assert last_await(harness.platform_delivery).kwargs == {
            "workflow_id": workflow.id,
            "workflow_title": workflow.title,
            "user_id": workflow.user_id,
            "run": WorkflowRunResult(
                execution_id="exec_1",
                conversation_id="conv_1",
                text="Agenda sent.",
                message_class=ProactiveMessageClass.ROUTINE,
            ),
        }
        harness.brief_create.assert_not_awaited()

    async def test_a_brief_workflow_holds_the_replay_for_the_next_brief(self) -> None:
        workflow = _workflow().model_copy(update={"delivery": WorkflowDelivery.BRIEF})
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_finished_replay())

        await _fire(harness)

        harness.platform_delivery.assert_not_awaited()
        harness.brief_create.assert_awaited_once()
        item = last_await(harness.brief_create).args[0]
        assert (
            item.user_id,
            item.source,
            item.workflow_id,
            item.source_title,
            item.conversation_id,
            item.text,
        ) == (
            workflow.user_id,
            BriefItemSource.WORKFLOW,
            workflow.id,
            workflow.title,
            "conv_1",
            "Agenda sent.",
        )

    async def test_an_untrusted_replay_leaves_the_notification_to_the_agent(
        self,
    ) -> None:
        """The agent finishes the fire and its own delivery path notifies once."""
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay("list_events was empty"))
        harness.record_run_outcome = AsyncMock(return_value=_recorded(playbook, 1))

        await _fire(harness)

        harness.chat.assert_awaited_once()
        harness.platform_delivery.assert_not_awaited()
        harness.brief_create.assert_not_awaited()

    async def test_a_silent_workflow_is_not_notified(self) -> None:
        workflow = _workflow().model_copy(update={"delivery": WorkflowDelivery.SILENT})
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_finished_replay())

        await _fire(harness)

        harness.add_messages.assert_awaited_once()
        harness.platform_delivery.assert_not_awaited()
        harness.brief_create.assert_not_awaited()

    async def test_a_stopped_replay_leaves_the_notification_to_the_agent(self) -> None:
        """The fallback agent run delivers its own result through the executor path."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_stopped_replay())

        await _fire(harness)

        harness.chat.assert_awaited_once()
        harness.platform_delivery.assert_not_awaited()

    async def test_a_notification_failure_does_not_fail_the_run(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_finished_replay())
        harness.platform_delivery = AsyncMock(side_effect=RuntimeError("telegram down"))

        result = await _fire(harness)

        assert "executed successfully" in result
        assert last_await(harness.complete_execution).kwargs["status"] == "success"


@pytest.mark.asyncio
class TestStalePlaybookIsDiscarded:
    """A playbook whose hash no longer matches is deleted, not merely skipped.

    The check brief asks for a playbook only when the workflow has none, so a
    stale one left on file was never re-authored: the workflow ran at full
    agent cost on every fire, forever, with the stale document sitting there.
    """

    async def test_the_stale_playbook_is_deleted_before_the_agent_runs(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow, stale=True)
        harness.get_for_workflow = AsyncMock(return_value=playbook)

        await _fire(harness)

        harness.delete_revision.assert_awaited_once_with(
            workflow.id, workflow.user_id, playbook_id="pb_1", revision=0
        )
        harness.chat.assert_awaited_once()
        harness.playbook_run.assert_not_awaited()
        warnings = [
            call.kwargs
            for call in harness.log.warning.call_args_list
            if call.kwargs.get("reason") == "stale_workflow_hash"
        ]
        assert len(warnings) == 1
        assert warnings[0]["playbook_id"] == playbook.playbook_id

    async def test_a_failed_delete_still_runs_the_workflow(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow, stale=True))
        harness.delete_revision = AsyncMock(side_effect=RuntimeError("database away"))

        result = await _fire(harness)

        assert "executed successfully" in result
        harness.chat.assert_awaited_once()


def _distrusted(workflow: Workflow, attempts: int = 0) -> PlaybookDocument:
    return _playbook(workflow).model_copy(
        update={
            "last_run_status": PlaybookRunStatus.SUSPECT,
            "last_run_reason": "fetch returned nothing",
            "heal_attempts": attempts,
        }
    )


@pytest.mark.asyncio
class TestHealAttemptsAreBounded:
    """A heal run that lapses, declines, or has its rewrite refused leaves the playbook FAILED/SUSPECT, so without a bound every later fire ran the agent with the heal brief forever and the streak limit never fired (no replay ever happened again)."""

    async def test_a_heal_run_is_counted_only_after_the_agent_completes(self) -> None:
        """Seen live: a DNS outage failed two fires in under a second, before any agent ran, and each spent a heal attempt."""
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _distrusted(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        order: list[str] = []

        async def agent(*_args: object, **_kwargs: object) -> tuple[str, list[RecordedCall]]:
            order.append("agent")
            return "conv_1", []

        async def count(*_args: object, **_kwargs: object) -> PlaybookDocument:
            order.append("count")
            return _distrusted(workflow, 1)

        harness.chat = AsyncMock(side_effect=agent)
        harness.increment_heal_attempts = AsyncMock(side_effect=count)

        await _fire(harness)

        assert order == ["agent", "count"]
        harness.increment_heal_attempts.assert_awaited_once_with(
            workflow.id,
            workflow.user_id,
            playbook_id=playbook.playbook_id,
            revision=playbook.revision,
        )
        harness.delete_revision.assert_not_awaited()
        event = harness.playbook_event()
        assert event["reason"] == "heal"
        assert event["heal_attempts"] == 0

    async def test_a_heal_run_that_never_reaches_the_agent_is_not_counted(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_distrusted(workflow))
        harness.chat = AsyncMock(side_effect=OSError("nodename nor servname provided"))

        with pytest.raises(OSError, match="^nodename nor servname provided$"):
            await _fire(harness)

        harness.increment_heal_attempts.assert_not_awaited()

    async def test_the_last_allowed_attempt_still_heals(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(
            return_value=_distrusted(workflow, PLAYBOOK_HEAL_ATTEMPT_LIMIT - 1)
        )

        await _fire(harness)

        harness.delete_revision.assert_not_awaited()
        harness.chat.assert_awaited_once()
        assert harness.playbook_event()["reason"] == "heal"

    async def test_past_the_limit_the_playbook_is_deleted_and_the_agent_runs(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _distrusted(workflow, PLAYBOOK_HEAL_ATTEMPT_LIMIT)
        harness.get_for_workflow = AsyncMock(return_value=playbook)

        await _fire(harness)

        harness.increment_heal_attempts.assert_not_awaited()

        harness.delete_revision.assert_awaited_once_with(
            workflow.id, workflow.user_id, playbook_id="pb_1", revision=0
        )
        harness.chat.assert_awaited_once()
        harness.playbook_run.assert_not_awaited()
        event = harness.playbook_event()
        assert event["mode"] == "agent"
        assert event["reason"] == "heal_attempts_exhausted"
        assert event["heal_attempts"] == PLAYBOOK_HEAL_ATTEMPT_LIMIT
        warnings = [
            call.kwargs
            for call in harness.log.warning.call_args_list
            if call.kwargs.get("reason") == "heal_attempts_exhausted"
        ]
        assert len(warnings) == 1
        assert warnings[0]["playbook_id"] == playbook.playbook_id
        assert warnings[0]["heal_attempts"] == PLAYBOOK_HEAL_ATTEMPT_LIMIT

    async def test_a_playbook_replaced_between_read_and_count_still_heals(self) -> None:
        """The count landing on nothing means the playbook changed under us; the fire still runs, on the agent, and nothing is deleted on a guess."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_distrusted(workflow))
        harness.increment_heal_attempts = AsyncMock(return_value=None)

        await _fire(harness)

        harness.chat.assert_awaited_once()
        harness.delete_revision.assert_not_awaited()


@pytest.mark.asyncio
class TestExecutionRecordSummary:
    """The execution record says how the fire completed, not just that it did.

    Every replay used to be recorded as summary="Workflow executed", so a
    flagged replay was indistinguishable from a clean agent run in the history.
    """

    async def test_a_clean_replay_says_how_many_steps_it_replayed(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_finished_replay())

        await _fire(harness)

        assert last_await(harness.complete_execution).kwargs["status"] == "success"
        assert harness.summary() == REPLAY_SUMMARY

    async def test_a_flagged_replay_says_so_with_the_reason(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay("list_events was empty."))
        harness.record_run_outcome = AsyncMock(return_value=_recorded(playbook, 1))

        await _fire(harness)

        assert last_await(harness.complete_execution).kwargs["status"] == "success"
        assert harness.summary() == REPLAY_FLAGGED_SUMMARY.format(reason="list_events was empty")

    async def test_a_stopped_replay_says_the_agent_finished(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_stopped_replay())

        await _fire(harness)

        assert harness.summary() == REPLAY_STOPPED_SUMMARY

    async def test_an_agent_run_keeps_the_plain_summary(self) -> None:
        harness = _Harness(_workflow())

        await _fire(harness)

        assert harness.summary() == AGENT_RUN_SUMMARY


@pytest.mark.asyncio
class TestOutcomeIsScopedToTheReplayedRevision:
    """playbook_id survives a rewrite, so the id alone never guarded anything."""

    async def test_the_outcome_carries_the_revision_the_worker_read(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(
            return_value=_playbook(workflow).model_copy(update={"revision": 4})
        )
        harness.playbook_run = AsyncMock(return_value=_finished_replay())

        await _fire(harness)

        assert last_await(harness.record_run_outcome).kwargs["revision"] == 4

    async def test_an_outcome_that_did_not_land_skips_the_streak_logic(self) -> None:
        """A suspect verdict on a body that was rewritten mid-replay must not delete the new body on the strength of the old one's streak."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_suspect_replay("empty"))
        harness.record_run_outcome = AsyncMock(return_value=None)

        await _fire(harness)

        harness.delete_revision.assert_not_awaited()
        harness.chat.assert_awaited_once()
        harness.add_messages.assert_not_awaited()
        warnings = [
            call
            for call in harness.log.warning.call_args_list
            if "not recorded" in str(call.args[0])
        ]
        assert len(warnings) == 1
        assert warnings[0].kwargs["revision"] == 0


class _LockedReplayHarness(_Harness):
    """The real execute_workflow_as_playbook, with the fire's admission and its logged work recorded.

    The base harness stubs the replay function whole, which is right for the
    path-choice tests and useless here: these tests are about the admission
    the fire takes around the replay, so the steps have to actually happen.
    lock_free=False makes the conversation's log hold live work named holder.
    """

    def __init__(self, workflow: Workflow, *, lock_free: bool, holder: str = "") -> None:
        super().__init__(workflow)
        self.calls: list[str] = []
        self.acquire = AsyncMock(side_effect=self._acquire)
        self.release = AsyncMock(side_effect=self._release)
        if not lock_free:
            self.hold(holder)
        self.run_playbook = AsyncMock(side_effect=self._run)
        self.fire_logged = AsyncMock()
        self.work_started = AsyncMock(return_value=True)
        self.work_finished = AsyncMock()
        self.cards = AsyncMock(return_value=[])
        self.notify = AsyncMock()
        self.get_user = AsyncMock(
            return_value=AuthenticatedUser(user_id=present(workflow.user_id), timezone="UTC")
        )
        self.replay_result: PlaybookRunResult | Exception = PlaybookRunResult(
            ok=True, text="Agenda sent.", trace=[RecordedCall(tool_name="list_events")]
        )

    async def _acquire(self, key: str, token: str, *, ex: int, nx: bool) -> bool:
        self.calls.append("acquire")
        return True

    async def _release(self, key: str) -> None:
        self.calls.append("release")

    async def _run(self, *args: object, **kwargs: object) -> PlaybookRunResult:
        self.calls.append("run")
        if isinstance(self.replay_result, Exception):
            raise self.replay_result
        return self.replay_result

    def patches(self) -> list:
        return [
            patcher
            for patcher in super().patches()
            if patcher.attribute not in {"execute_workflow_as_playbook", "WorkflowService"}
        ] + [
            patch(f"{MODULE}.run_playbook", self.run_playbook),
            patch(
                f"{MODULE}.log_in_workflow_conversation",
                _logged_in(self.conversation, self.fire_logged),
            ),
            patch(f"{MODULE}.record_work_carried", self.work_started),
            patch(f"{MODULE}.record_work_finished", self.work_finished),
            patch(f"{MODULE}.build_playbook_tool_data", self.cards),
            patch(f"{MODULE}.tell_user", self.notify),
            patch(f"{MODULE}.require_owner", self.get_user),
        ]


class TestTheFireIsAdmittedToItsConversation:
    """Two fires of one workflow at the same moment both ran it.

    Seen live: two "Replayed 1 step(s)" executions, two results in the
    conversation, duplicate notifications. The fire is now admitted to its
    workflow's conversation up front, before it charges the user's quota or
    drains its trigger batch, and drops out when the conversation's log holds
    live work. The log itself keeps the runs apart once they start.
    """

    async def test_the_fire_locks_the_workflows_conversation_and_frees_it_after(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=True)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire(harness)

        assert (
            last_await(harness.acquire).args[0] == f"{WORKFLOW_FIRE_ADMISSION_PREFIX}{workflow.id}"
        )
        harness.release.assert_awaited_once_with(f"{WORKFLOW_FIRE_ADMISSION_PREFIX}{workflow.id}")
        assert harness.calls == ["acquire", "run", "release"]
        assert last_await(harness.complete_execution).kwargs["status"] == "success"

    async def test_a_replay_that_raises_still_frees_the_lock(self) -> None:
        """A wedged lock would block every later fire of this workflow — replay and agent alike — until the TTL lapsed."""
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=True)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.replay_result = RuntimeError("tool exploded")

        with pytest.raises(RuntimeError, match="^tool exploded$"):
            await _fire(harness)

        harness.release.assert_awaited_once_with(f"{WORKFLOW_FIRE_ADMISSION_PREFIX}{workflow.id}")
        assert harness.calls == ["acquire", "run", "release"]
        assert last_await(harness.complete_execution).kwargs["status"] == "failed"
        assert last_await(harness.complete_execution).kwargs["error_message"] == "tool exploded"

    async def test_a_held_lock_stops_the_replay_before_any_step_runs(self) -> None:
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=False, holder="stream_9:task_9")
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire(harness)

        harness.run_playbook.assert_not_awaited()
        harness.chat.assert_not_awaited()
        harness.add_messages.assert_not_awaited()

    async def test_a_held_lock_is_recorded_as_a_fire_that_did_not_run(self) -> None:
        """Honest record: skipped, in plain words, with no lock value in the text a user reads (the holder goes to the log)."""
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=False, holder="stream_9:task_9")
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire(harness)

        skipped = harness.skipped()
        assert (skipped.status, skipped.summary) == ("skipped", OVERLAPPED_SUMMARY)
        assert skipped.conversation_id == "conv_1"
        assert skipped.trace == [], "nothing ran, so there is nothing to replay from"
        harness.complete_execution.assert_not_awaited()

    async def test_a_held_lock_tells_the_user_nothing(self) -> None:
        """The run holding the lock delivers the result; a second notification of either kind would be the very duplicate this lock exists to stop."""
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=False, holder="stream_9:task_9")
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire(harness)

        harness.notify.assert_not_awaited()
        harness.platform_delivery.assert_not_awaited()

    async def test_a_held_lock_leaves_the_playbooks_record_alone(self) -> None:
        """No outcome was reached, so none is written: a skipped fire must not reset a suspect streak or count as a run."""
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=False, holder="stream_9:task_9")
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire(harness)

        harness.record_run_outcome.assert_not_awaited()
        harness.delete_revision.assert_not_awaited()

    async def test_a_held_lock_is_visible_on_the_wide_event_with_the_holder(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=False, holder="stream_9:task_9")
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire(harness)

        event: dict[str, object] = {}
        for entry in harness.log.set_ns.call_args_list:
            if entry.args and entry.args[0] == "workflow":
                event.update(entry.kwargs)
        assert event.get("overlapped") is True
        assert event.get("outcome") == "overlapped_in_flight_run"
        assert event.get("lock_holder") == "stream_9:task_9"
        warnings = [
            call
            for call in harness.log.warning.call_args_list
            if call.kwargs.get("lock_holder") == "stream_9:task_9"
        ]
        assert warnings, "the skip must be logged with the work that holds the conversation"
        assert all(call.kwargs.get("conversation_id") == "conv_1" for call in warnings)

    async def test_a_held_lock_still_arms_the_next_occurrence(self) -> None:
        workflow = _workflow().model_copy(
            update={"trigger_config": _EVERY_FIVE_MINUTES, "activated": True}
        )
        harness = _LockedReplayHarness(workflow, lock_free=False, holder="stream_9:task_9")
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.scheduler.claim_task_for_execution = AsyncMock(return_value=True)

        with ExitStack() as stack:
            for patcher in harness.patches():
                stack.enter_context(patcher)
            await execute_workflow_by_id(
                {},
                workflow.id or "",
                {
                    "trigger_type": TriggerType.SCHEDULE.value,
                    "scheduled_for": datetime.now(UTC).timestamp(),
                },
            )

        assert harness.summary() == OVERLAPPED_SUMMARY
        harness.scheduler.handle_recurring_task.assert_awaited_once_with(workflow, 1)


class TestAFreshPlaybookIsAuditedAgainstItsOwnRun:
    """The fire that writes a playbook checks the frozen calls against what they returned in that very run, so a playbook frozen on emptiness is distrusted before it is ever replayed."""

    async def test_an_agent_run_that_froze_an_empty_fetch_marks_it_suspect(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        written = _playbook(workflow).model_copy(
            update={"steps": [ToolStep(id="mail", tool="GMAIL_FETCH_MESSAGES", args={})]}
        )
        harness.chat = AsyncMock(
            return_value=(
                "conv_1",
                [
                    RecordedCall(
                        tool_name="GMAIL_FETCH_MESSAGES",
                        result_digest='{"data": {"messages": []}, "successful": true}',
                    ),
                    RecordedCall(
                        tool_name="write_playbook",
                        result_digest='{"success": true, "data": {"playbook_id": "pb_1"}}',
                    ),
                ],
            )
        )
        harness.get_for_workflow = AsyncMock(side_effect=[None, written])

        await _fire(harness)

        harness.record_run_outcome.assert_awaited_once()
        assert last_await(harness.record_run_outcome).args[2].status is PlaybookRunStatus.SUSPECT
        assert last_await(harness.record_run_outcome).kwargs["playbook_id"] == written.playbook_id

    async def test_an_agent_run_that_wrote_nothing_records_no_outcome(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)

        await _fire(harness)

        harness.record_run_outcome.assert_not_awaited()


class TestAFireCutOffByTheJobTimeoutIsRecorded:
    """Seen live: a same-fire heal ran into the worker's 30-minute job timeout (three model calls stalled for minutes each).

    ARQ cancels the job, which arrives as CancelledError, not Exception, so the execution record
    stayed "running" forever and the next occurrence was never re-armed.
    """

    async def test_the_execution_is_failed_with_the_reason_and_the_cancel_propagates(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.chat = AsyncMock(side_effect=asyncio.CancelledError())

        with pytest.raises(asyncio.CancelledError):
            await _fire(harness)

        harness.complete_execution.assert_awaited_once()
        kwargs = last_await(harness.complete_execution).kwargs
        assert kwargs["status"] == "failed"
        assert "stopped after 30 minutes" in kwargs["error_message"]


class TestReviewFixes:
    async def test_a_heal_runs_rewrite_is_not_audited_for_emptiness_again(self) -> None:
        """A quiet source: the heal probes broadly, confirms nothing is there and rewrites the same sequence."""
        workflow = _workflow()
        harness = _Harness(workflow)
        distrusted = _distrusted(workflow)
        rewritten = distrusted.model_copy(
            update={
                "last_run_status": PlaybookRunStatus.NOT_RUN,
                "revision": distrusted.revision + 1,
                "steps": [ToolStep(id="mail", tool="GMAIL_FETCH_MESSAGES", args={})],
            }
        )
        harness.get_for_workflow = AsyncMock(side_effect=[distrusted, rewritten])
        harness.chat = AsyncMock(
            return_value=(
                "conv_1",
                [
                    RecordedCall(
                        tool_name="GMAIL_FETCH_MESSAGES",
                        result_digest='{"data": {"messages": []}, "successful": true}',
                    ),
                    RecordedCall(
                        tool_name="write_playbook",
                        result_digest='{"success": true, "data": {"playbook_id": "pb_1"}}',
                    ),
                ],
            )
        )

        await _fire(harness)

        assert harness.summary() == HEAL_RUN_SUMMARY
        harness.record_run_outcome.assert_not_awaited()

    async def test_the_same_fire_handover_after_a_suspect_replay_spends_a_heal_attempt(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(
            return_value=(
                "conv_1",
                PlaybookRunResult(
                    ok=True,
                    text="",
                    trace=[RecordedCall(tool_name="list_events", replayed=True)],
                    completed=["events (list_events {}) -> []"],
                    llm_calls=0,
                    suspect="list_events was empty",
                    suspect_source="record",
                ),
            )
        )
        harness.record_run_outcome = AsyncMock(
            return_value=playbook.model_copy(
                update={
                    "last_run_status": PlaybookRunStatus.SUSPECT,
                    "suspect_streak": 1,
                }
            )
        )

        await _fire(harness)

        harness.chat.assert_awaited_once()
        harness.increment_heal_attempts.assert_awaited_once_with(
            workflow.id,
            workflow.user_id,
            playbook_id=playbook.playbook_id,
            revision=playbook.revision,
        )

    async def test_a_job_timeout_records_the_playbook_run_as_failed(self) -> None:
        """The cancelled replay may have run its side effects; the next fire must heal with that on record, not replay them again as if nothing happened."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(side_effect=asyncio.CancelledError())

        with pytest.raises(asyncio.CancelledError):
            await _fire(harness)

        harness.record_run_outcome.assert_awaited_once()
        outcome = last_await(harness.record_run_outcome).args[2]
        assert outcome.status is PlaybookRunStatus.FAILED
        assert "stopped after" in outcome.reason

    def test_the_fallback_note_bounds_each_completed_line(self) -> None:
        result = PlaybookRunResult(
            ok=False,
            text="",
            trace=[],
            completed=["events (list_events {}) -> " + "x" * 10_000],
            failure="stopped",
            llm_calls=0,
        )

        note = _fallback_note(result)

        assert len(note) < 3_000
        assert "x" * 200 in note


class TestOnlyTheRecordsSuspectCountsTowardDeletion:
    async def test_a_record_suspect_counts(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_suspect_replay("empty", source="record"))

        await _fire(harness)

        assert last_await(harness.record_run_outcome).args[2].counts_toward_streak is True

    async def test_the_narrations_suspect_sends_the_fire_to_the_agent_but_does_not_count(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(
            return_value=_suspect_replay("the model's own take", source="narration")
        )

        await _fire(harness)

        assert last_await(harness.record_run_outcome).args[2].counts_toward_streak is False
        harness.chat.assert_awaited_once()
        harness.delete_revision.assert_not_awaited()


async def _fire_with_context(harness: _Harness, context: dict[str, object]) -> str:
    """Fire the workflow with a caller-supplied trigger context."""
    with ExitStack() as stack:
        for patcher in harness.patches():
            stack.enter_context(patcher)
        return await execute_workflow_by_id({}, harness.workflow.id or "", context)


#: What ``_run_workflow`` hands the agent for a fire with no extra context.
AGENT_USER = AuthenticatedUser(user_id=USER_ID)


def _agent_call(
    harness: _Harness, context: dict[str, object] | None = None, close: FireClose = AGENT_CLOSE
) -> object:
    """Make the call the agent path makes: the fire's context, for its record."""
    return call(
        harness.workflow,
        AGENT_USER,
        context or {},
        execution_id=harness.execution.execution_id,
        replayed=(),
        close=close,
    )


@pytest.mark.unit
class TestTheFallbackBriefTheAgentReads:
    """The brief is the only thing standing between a stopped replay and a second copy of every side effect, so its wording is a contract."""

    def test_a_line_at_the_bound_is_left_whole_and_the_next_one_is_cut(self) -> None:
        at_bound = "a" * FALLBACK_LINE_MAX_CHARS
        result = PlaybookRunResult(ok=False, completed=[at_bound, at_bound + "a"], failure="boom")

        note = _fallback_note(result)

        assert f"- {at_bound}\n- {at_bound}..." in note

    def test_a_stopped_replay_that_did_nothing_says_so_in_both_slots(self) -> None:
        result = PlaybookRunResult(ok=False, text="", trace=[], completed=[], failure=None)

        note = _fallback_note(result)

        assert note == wrap_agent_payload(
            AgentTag.PLAYBOOK_FALLBACK,
            PLAYBOOK_FALLBACK_TEMPLATE.format(
                failure="The replay stopped without saying why.", completed="- nothing"
            ),
        )

    def test_a_flagged_replay_that_gave_no_reason_says_so(self) -> None:
        result = PlaybookRunResult(ok=True, text="Done.", trace=[], completed=[], suspect=None)

        note = _fallback_note(result)

        # ``ok`` with no suspect still routes through the suspect template here:
        # the caller only builds a note for a replay it did not trust.
        assert note == wrap_agent_payload(
            AgentTag.PLAYBOOK_FALLBACK,
            PLAYBOOK_SUSPECT_FALLBACK_TEMPLATE.format(
                reason="no reason was recorded", completed="- nothing"
            ),
        )

    def test_each_completed_step_is_its_own_line(self) -> None:
        result = PlaybookRunResult(
            ok=False,
            text="",
            trace=[],
            completed=["read calendar", "drafted mail"],
            failure="boom",
        )

        note = _fallback_note(result)

        assert "- read calendar\n- drafted mail" in note

    def test_the_brief_is_framed_as_the_playbook_fallback_channel(self) -> None:
        """The tag is how the agent tells this block from the user's own words."""
        result = PlaybookRunResult(ok=False, text="", trace=[], completed=[], failure="boom")

        note = _fallback_note(result)

        body = note.removeprefix(f"<{AgentTag.PLAYBOOK_FALLBACK}>\n").removesuffix(
            f"\n</{AgentTag.PLAYBOOK_FALLBACK}>\n"
        )
        assert body != note, "the brief must be framed in the playbook-fallback tag"
        assert note == wrap_agent_payload(AgentTag.PLAYBOOK_FALLBACK, body)


@pytest.mark.asyncio
class TestEveryFireIsChargedAndLookedUpForItsOwnOwner:
    async def test_the_fire_is_charged_once_for_this_user_against_the_run_quota(
        self,
    ) -> None:
        """One fire, one execution charged — and against the workflow's owner, never a stray id: the charge is what stops a runaway schedule."""
        workflow = _workflow()
        harness = _Harness(workflow)

        await _fire(harness)

        assert harness.tiered_limit.await_args_list == [
            call(USER_ID, "trigger_workflow_executions")
        ]

    async def test_a_fire_over_its_run_quota_records_no_failed_run_and_keeps_its_batch(
        self,
    ) -> None:
        """222k quota refusals were stored as failed runs, and each one had already drained its trigger events."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.tiered_limit = AsyncMock(
            side_effect=RateLimitExceededException(
                feature="trigger_workflow_executions", plan_required="pro"
            )
        )

        result = await _fire_with_context(harness, {"trigger_batch_key": "batch_1"})

        assert "skipped" in result
        harness.create_execution.assert_not_awaited()
        harness.complete_execution.assert_not_awaited()
        harness.drain.assert_not_awaited()
        harness.chat.assert_not_awaited()

    async def test_the_shortcut_is_looked_up_for_this_workflow_and_this_user(
        self,
    ) -> None:
        """A lookup keyed on the wrong id would replay someone else's shortcut."""
        workflow = _workflow()
        harness = _Harness(workflow)

        await _fire(harness)

        assert harness.get_for_workflow.await_args_list == [call("wf_1", USER_ID)]

    async def test_a_lookup_failure_names_itself_and_hands_the_fire_over_unchanged(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(side_effect=ConnectionError("database away"))

        await _fire(harness)

        harness.log.warning.assert_any_call(
            f"{LogTag.WORKFLOW} playbook lookup failed; running the workflow agentically",
            workflow_id="wf_1",
            error_type="ConnectionError",
            error="database away",
        )
        assert harness.chat.await_args_list == [_agent_call(harness)]
        assert harness.summary() == AGENT_RUN_SUMMARY


@pytest.mark.asyncio
class TestDiscardingAShortcutSaysWhichOneAndWhy:
    """A discard is silent data loss unless the log names the playbook and the reason — that pair is how a replay regression is traced back in production."""

    async def test_a_stale_shortcut_is_deleted_named_and_the_agent_takes_the_fire(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow, stale=True))

        await _fire(harness)

        harness.delete_revision.assert_awaited_once_with(
            "wf_1", USER_ID, playbook_id="pb_1", revision=0
        )
        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Playbook discarded",
            workflow_id="wf_1",
            playbook_id="pb_1",
            reason="stale_workflow_hash",
        )
        assert harness.playbook_event() == {
            "mode": "agent",
            "reason": "stale_workflow_hash",
            "playbook_id": "pb_1",
            "llm_calls": 0,
        }
        assert harness.chat.await_args_list == [
            _agent_call(
                harness,
                close=FireClose(summary=SHORTCUT_DISCARDED_SUMMARY, checks_fresh_playbook=True),
            )
        ]
        assert harness.summary() == SHORTCUT_DISCARDED_SUMMARY

    async def test_a_delete_that_fails_says_the_shortcut_stays_on_file(self) -> None:
        """The delete failing costs the next check, not this run — but a silent failure would leave a stale playbook nobody knows is still there."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow, stale=True))
        harness.delete_revision = AsyncMock(side_effect=ConnectionError("database away"))

        await _fire(harness)

        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Playbook discard failed; it stays on file for now",
            workflow_id="wf_1",
            playbook_id="pb_1",
            reason="stale_workflow_hash",
            error_type="ConnectionError",
        )
        assert harness.summary() == SHORTCUT_DISCARDED_SUMMARY

    async def test_an_exhausted_shortcut_is_discarded_with_its_attempt_count(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(
            return_value=_distrusted(workflow, attempts=PLAYBOOK_HEAL_ATTEMPT_LIMIT)
        )

        await _fire(harness)

        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Playbook discarded",
            workflow_id="wf_1",
            playbook_id="pb_1",
            reason="heal_attempts_exhausted",
            heal_attempts=PLAYBOOK_HEAL_ATTEMPT_LIMIT,
        )
        assert harness.playbook_event() == {
            "mode": "agent",
            "reason": "heal_attempts_exhausted",
            "playbook_id": "pb_1",
            "heal_attempts": PLAYBOOK_HEAL_ATTEMPT_LIMIT,
            "llm_calls": 0,
        }
        assert harness.chat.await_args_list == [_agent_call(harness)]
        assert harness.summary() == AGENT_RUN_SUMMARY


@pytest.mark.asyncio
class TestTheHealRunCarriesTheFireItWasGiven:
    async def test_the_heal_event_names_the_body_its_status_and_its_attempt_count(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_distrusted(workflow))

        await _fire(harness)

        assert harness.playbook_event() == {
            "mode": "agent",
            "reason": "heal",
            "playbook_id": "pb_1",
            "last_run_status": PlaybookRunStatus.SUSPECT.value,
            "heal_attempts": 0,
            "llm_calls": 0,
        }
        # The heal it is rides with the run, so a run that outlives its job still spends it.
        assert harness.chat.await_args_list == [
            call(
                harness.workflow,
                AGENT_USER,
                {},
                execution_id=harness.execution.execution_id,
                replayed=(),
                close=FireClose(
                    summary=HEAL_RUN_SUMMARY,
                    checks_fresh_playbook=False,
                    heal=PendingHeal(playbook_id="pb_1", revision=0),
                ),
            )
        ]
        assert harness.summary() == HEAL_RUN_SUMMARY


@pytest.mark.asyncio
class TestTheReplayIsHandedTheFireItWasGiven:
    async def test_the_replay_gets_the_workflow_the_user_the_trigger_and_the_playbook(
        self,
    ) -> None:
        """Dropping any one of these replays the wrong thing for the wrong person, or replays with no trigger payload at all."""
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(
            return_value=(
                "conv_1",
                PlaybookRunResult(ok=True, text="Agenda sent.", trace=[]),
            )
        )

        await _fire(harness)

        assert harness.playbook_run.await_args_list == [
            call(workflow, AGENT_USER, {}, playbook, execution_id=harness.execution.execution_id)
        ]


def _trusted_replay() -> tuple[str, PlaybookRunResult]:
    return (
        "conv_1",
        PlaybookRunResult(
            ok=True,
            text="Agenda sent.",
            trace=[RecordedCall(tool_name="list_events")],
            llm_calls=1,
        ),
    )


@pytest.mark.asyncio
class TestATrustedReplayWritesTheTurnAndTellsTheUser:
    async def test_the_turn_carries_this_replays_own_result(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        _, result = _trusted_replay()
        harness.playbook_run = AsyncMock(return_value=("conv_1", result))

        await _fire(harness)

        assert harness.add_messages.await_args_list == [
            call("conv_1", USER_ID, workflow, "Agenda sent.")
        ]
        assert harness.summary() == REPLAY_SUMMARY

    async def test_the_result_reaches_the_users_platforms_as_this_workflows_own(
        self,
    ) -> None:
        """The origin line is what a user sees in Slack/Telegram; a replay must be indistinguishable from an agent run there."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_trusted_replay())

        await _fire(harness)

        assert harness.platform_delivery.await_args_list == [
            call(
                workflow_id="wf_1",
                workflow_title="Daily agenda",
                user_id=USER_ID,
                run=WorkflowRunResult(
                    execution_id="exec_1",
                    conversation_id="conv_1",
                    text="Agenda sent.",
                    message_class=ProactiveMessageClass.ROUTINE,
                ),
            )
        ]

    async def test_an_outcome_the_playbook_no_longer_matches_is_reported_not_swallowed(
        self,
    ) -> None:
        """Record_run_outcome answering None means the body changed mid-run."""
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_trusted_replay())

        await _fire(harness)

        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Playbook replay outcome not recorded; the playbook changed mid-run",
            workflow_id="wf_1",
            playbook_id="pb_1",
            revision=playbook.revision,
            outcome=PlaybookRunStatus.SUCCESS.value,
        )


@pytest.mark.asyncio
class TestAnUntrustedReplayHandsOverWithItsRecord:
    async def test_a_stopped_replay_stamps_the_agent_takeover_on_the_event(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        _, result = _stopped_replay()
        harness.playbook_run = AsyncMock(return_value=("conv_1", result))

        await _fire(harness)

        assert harness.playbook_event() == {
            "mode": "agent",
            "reason": "replay_stopped",
            "playbook_id": "pb_1",
            "llm_calls": result.llm_calls,
            "outcome": PlaybookRunStatus.FAILED.value,
        }
        assert harness.summary() == REPLAY_STOPPED_SUMMARY
        # The hand-off was a heal run too, so it spends an attempt on this body.
        harness.increment_heal_attempts.assert_awaited_once_with(
            "wf_1", USER_ID, playbook_id="pb_1", revision=_playbook(workflow).revision
        )

    async def test_a_flagged_replay_names_the_reason_everywhere_it_lands(self) -> None:
        """The reason reaches three places — the wide event, the warning, and the summary the workflow's owner reads — and the summary drops only a trailing full stop so it reads as one sentence."""
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        # Ends in a letter the strip must leave alone; only "." is trailing noise.
        reason = "the record's check flagged step X"
        _, result = _suspect_replay(reason)
        harness.playbook_run = AsyncMock(return_value=("conv_1", result))
        harness.record_run_outcome = AsyncMock(return_value=_recorded(playbook, streak=1))

        await _fire(harness)

        assert harness.playbook_event() == {
            "mode": "agent",
            "reason": "replay_suspect",
            "playbook_id": "pb_1",
            "llm_calls": result.llm_calls,
            "outcome": PlaybookRunStatus.SUSPECT.value,
            "suspect_reason": reason,
            "disabled": False,
        }
        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Playbook replay not trusted; the agent is finishing this run",
            workflow_id="wf_1",
            playbook_id="pb_1",
            reason=reason,
        )
        assert harness.summary() == REPLAY_FLAGGED_SUMMARY.format(reason=reason)
        harness.increment_heal_attempts.assert_awaited_once()

    async def test_a_trailing_full_stop_is_dropped_from_the_summarys_reason(
        self,
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay("the mail body was empty."))
        harness.record_run_outcome = AsyncMock(return_value=_recorded(playbook, streak=1))

        await _fire(harness)

        assert harness.summary() == REPLAY_FLAGGED_SUMMARY.format(reason="the mail body was empty")

    async def test_the_agent_is_told_what_the_replay_already_did(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        _, result = _stopped_replay()
        harness.playbook_run = AsyncMock(return_value=("conv_1", result))

        await _fire(harness)

        assert harness.chat.await_args_list == [
            call(
                harness.workflow,
                AGENT_USER,
                {PLAYBOOK_FALLBACK_CONTEXT_KEY: _fallback_note(result)},
                execution_id=harness.execution.execution_id,
                replayed=result.trace,
                close=FireClose(
                    summary=REPLAY_STOPPED_SUMMARY,
                    checks_fresh_playbook=False,
                    heal=PendingHeal(playbook_id="pb_1", revision=0),
                ),
            )
        ]

    async def test_a_disabled_shortcut_is_named_with_its_streak_and_spends_no_attempt(
        self,
    ) -> None:
        """Past the streak limit the body is gone, so an attempt counted against it would land nowhere — and the log is the only record it was dropped."""
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        reason = "the mail body was empty"
        harness.playbook_run = AsyncMock(return_value=_suspect_replay(reason))
        harness.record_run_outcome = AsyncMock(
            return_value=_recorded(playbook, streak=PLAYBOOK_SUSPECT_STREAK_LIMIT)
        )

        await _fire(harness)

        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Playbook discarded",
            workflow_id="wf_1",
            playbook_id="pb_1",
            reason="suspect_streak_exhausted",
            suspect_streak=PLAYBOOK_SUSPECT_STREAK_LIMIT,
            suspect_reason=reason,
        )
        assert harness.playbook_event()["disabled"] is True
        harness.increment_heal_attempts.assert_not_awaited()


@pytest.mark.asyncio
class TestTheRunCompletionNotificationEdges:
    async def test_a_delivery_failure_is_named_and_never_fails_the_run(self) -> None:
        workflow = _workflow()
        log_seam = MagicMock()
        with (
            patch(
                f"{MODULE}.notify_workflow_result",
                AsyncMock(side_effect=TimeoutError("platform down")),
            ),
            patch(f"{MODULE}.log", log_seam),
        ):
            await _notify_run_finished(
                workflow,
                "exec_1",
                "conv_1",
                "Agenda sent.",
                delivery=WorkflowDelivery.NOW,
                broke_through=False,
            )

        log_seam.warning.assert_called_once_with(
            f"{LogTag.WORKER} Run completion delivery failed",
            workflow_id="wf_1",
            error="platform down",
            error_type="TimeoutError",
        )


@pytest.mark.asyncio
class TestTheReplayRunsAsTheWorkflowsOwnerInItsOwnConversation:
    async def test_the_conversation_is_this_workflows_own(self) -> None:
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=True)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire(harness)

        # Looked up twice — once by the admission, to know what is busy, and once
        # when the fire is logged, to know where. Both land on the workflow's one conversation.
        assert harness.conversation.await_args_list == [call(USER_ID, "wf_1")] * 2
        harness.get_user.assert_awaited_once_with(USER_ID)
        # The admission token is the fire's own, so giving it back can prove it still holds it.
        assert UUID(harness.admission_token()).version == 4

    async def test_the_replay_carries_the_playbook_the_profile_and_the_trigger(
        self,
    ) -> None:
        """The replay's $now/$today come from this bag: a wrong zone or a blanked profile silently runs the user's day at the wrong hour."""
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=True)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.get_user = AsyncMock(
            return_value=AuthenticatedUser(
                user_id=USER_ID,
                email="ada@example.com",
                name="Ada",
                timezone="Asia/Kolkata",
            )
        )
        context: dict[str, object] = {"trigger_type": TriggerType.MANUAL.value, "note": "run it"}

        await _fire_with_context(harness, context)

        assert harness.run_playbook.await_args_list == [
            call(
                playbook,
                user=PlaybookUser(
                    email="ada@example.com",
                    name="Ada",
                    timezone=Timezone.parse("Asia/Kolkata").value,
                ),
                conversation_id="conv_1",
                stream_id=last_await(harness.work_started).args[2],
                # The workflow's own words decide how the replay's result reads.
                fire=ReplayFire(trigger=context, instructions="Mail me today's agenda"),
            )
        ]

    async def test_a_profile_with_no_name_or_mail_replays_with_empty_strings(
        self,
    ) -> None:
        """PlaybookUser is a string contract — None would reach the prompt renderer as the literal "None"."""
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=True)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.get_user = AsyncMock(
            return_value=AuthenticatedUser(user_id=USER_ID, timezone="Asia/Kolkata")
        )

        await _fire(harness)

        replayed_as = last_await(harness.run_playbook).kwargs["user"]
        assert replayed_as.email == ""
        assert replayed_as.name == ""

    async def test_a_held_lock_names_the_holder_and_records_the_skip(self) -> None:
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=False, holder="stream_9:task_9")
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire(harness)

        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Workflow fire skipped; another run of this workflow "
            "holds its conversation",
            workflow_id="wf_1",
            conversation_id="conv_1",
            lock_holder="stream_9:task_9",
        )
        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Workflow fire overlapped an in-flight run — nothing executed",
            workflow_id="wf_1",
            conversation_id="conv_1",
            lock_holder="stream_9:task_9",
            holder_awaiting_approval=False,
        )
        skipped = harness.skipped()
        assert (skipped.status, skipped.summary, skipped.conversation_id) == (
            "skipped",
            OVERLAPPED_SUMMARY,
            "conv_1",
        )


@pytest.mark.asyncio
class TestTheZoneAWorkflowRunsIn:
    """Both run paths read $now/$today off this bag, and there is no request header in a worker — a silent UTC fallback runs someone's morning briefing in the middle of their night."""

    async def test_no_profile_and_no_schedule_zone_falls_back_to_utc_and_says_so(
        self,
    ) -> None:
        workflow = _workflow()
        log_seam = MagicMock()
        with patch(f"{MODULE}.log", log_seam):
            resolved = _in_run_timezone(workflow, AuthenticatedUser(user_id=USER_ID))

        assert resolved.timezone == Timezone.utc().value
        log_seam.warning.assert_any_call(
            f"{LogTag.WORKER} Workflow agent time falling back to UTC; "
            "no real user/schedule timezone",
            workflow_id="wf_1",
            user_id=USER_ID,
        )


@pytest.mark.asyncio
class TestAFailureAfterAReplayIsStillTheWorkflowsOwn:
    async def test_the_failed_fire_notifies_for_this_workflow(self) -> None:
        """The wrapped-with-trace failure path has its own call into the bookkeeping; a blank workflow there loses the notice."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_stopped_replay())
        harness.chat = AsyncMock(side_effect=RuntimeError("agent exploded"))

        with (
            patch(f"{MODULE}.tell_user", AsyncMock()) as notify,
            pytest.raises(PlaybookFallbackFailed, match="^agent exploded$"),
        ):
            await _fire(harness)

        notify.assert_awaited_once()


@pytest.mark.asyncio
class TestTheDisabledFlagStartsFalseNotUnset:
    async def test_a_suspect_replay_whose_outcome_write_missed_still_reports_not_disabled(
        self,
    ) -> None:
        """Record_run_outcome answers None when the body changed mid-run, so the streak is unknown and nothing is dropped."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_suspect_replay("the mail body was empty"))
        harness.record_run_outcome = AsyncMock(return_value=None)

        await _fire(harness)

        assert harness.playbook_event()["disabled"] is False
        harness.delete_revision.assert_not_awaited()


def _recurring(workflow: Workflow) -> Workflow:
    """Build the workflow shape a re-arm actually acts on: repeating and live."""
    return workflow.model_copy(
        update={"trigger_config": _EVERY_FIVE_MINUTES, "activated": True, "occurrence_count": 0}
    )


SCHEDULE_CONTEXT: dict[str, object] = {"trigger_type": TriggerType.SCHEDULE.value}


@pytest.mark.asyncio
class TestARearmFailureAfterAnOverlapNamesTheWorkflow:
    async def test_the_error_line_carries_the_id_of_the_schedule_that_stalled(
        self,
    ) -> None:
        """A re-arm that fails silently stops a recurring workflow for good; the id is the only thing that ties the line back to which one."""
        workflow = _recurring(_workflow())
        harness = _LockedReplayHarness(workflow, lock_free=False, holder="stream_9:task_9")
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.scheduler.handle_recurring_task = AsyncMock(side_effect=RuntimeError("redis away"))

        await _fire_with_context(harness, SCHEDULE_CONTEXT)

        assert harness.summary() == OVERLAPPED_SUMMARY
        logged = [str(entry.args[0]) for entry in harness.log.error.call_args_list if entry.args]
        assert any("wf_1" in line for line in logged), logged


@pytest.mark.asyncio
class TestTheScheduleZoneIsTheFallbackForABlankProfile:
    """The profile wins only when it names a real zone; a blank or plain-UTC profile falls back to the zone the user picked for the schedule itself."""

    async def test_a_blank_profile_runs_in_the_schedules_own_zone(self) -> None:
        workflow = _workflow()
        workflow.trigger_config.timezone = "Asia/Kolkata"
        with patch(f"{MODULE}.log", MagicMock()):
            resolved = _in_run_timezone(workflow, AuthenticatedUser(user_id=USER_ID))

        assert resolved.timezone == Timezone.parse("Asia/Kolkata").value

    async def test_a_plain_utc_profile_still_defers_to_the_schedules_zone(self) -> None:
        workflow = _workflow()
        workflow.trigger_config.timezone = "Asia/Kolkata"
        with patch(f"{MODULE}.log", MagicMock()):
            resolved = _in_run_timezone(
                workflow, AuthenticatedUser(user_id=USER_ID, timezone="UTC")
            )

        assert resolved.timezone == Timezone.parse("Asia/Kolkata").value

    async def test_a_real_profile_zone_wins_over_the_schedules(self) -> None:
        workflow = _workflow()
        workflow.trigger_config.timezone = "Asia/Kolkata"
        with patch(f"{MODULE}.log", MagicMock()):
            resolved = _in_run_timezone(
                workflow, AuthenticatedUser(user_id=USER_ID, timezone="Europe/Lisbon")
            )

        assert resolved.timezone == Timezone.parse("Europe/Lisbon").value


def _narration_failed_replay(reason: str) -> tuple[str, PlaybookRunResult]:
    """Build a replay whose steps all ran and whose end-of-run summary raised."""
    return (
        "conv_1",
        PlaybookRunResult(
            ok=True,
            text=f"The saved steps ran, but the summary could not be written ({reason}).",
            completed=["events (list_events) -> 12 events"],
            trace=[RecordedCall(tool_name="list_events")],
            narration_failed=reason,
            llm_calls=0,
        ),
    )


@pytest.mark.asyncio
class TestANarrationFailureIsADeliveredRunNotAFailedOne:
    """Prod: 13 of 15 failed playbooks had every step complete and only the end-of-run summary raise.

    Marked FAILED, the user got nothing and the next fire spent a ~20-call heal run repairing a
    sequence that had just worked.
    """

    REASON = "the narration raised TimeoutError: model"

    async def test_the_frozen_sequence_is_recorded_as_a_success(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_narration_failed_replay(self.REASON))

        await _fire(harness)

        harness.record_run_outcome.assert_awaited_once_with(
            workflow.id,
            workflow.user_id,
            PlaybookRunOutcome(PlaybookRunStatus.SUCCESS, reason=None, counts_toward_streak=True),
            playbook_id="pb_1",
            revision=0,
        )
        # SUCCESS is what keeps the next fire on the replay: a heal status there
        # would send it to the agent with the heal brief, at full agent cost.
        assert PlaybookRunStatus.SUCCESS not in HEAL_STATUSES
        harness.chat.assert_not_awaited()
        harness.delete_revision.assert_not_awaited()
        harness.increment_heal_attempts.assert_not_awaited()

    async def test_the_user_reads_the_record_of_what_ran(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        _, result = _narration_failed_replay(self.REASON)
        harness.playbook_run = AsyncMock(return_value=("conv_1", result))

        await _fire(harness)

        assert harness.delivered_text() == result.text
        assert last_await(harness.platform_delivery).kwargs["run"].text == result.text

    async def test_the_execution_record_says_the_summary_is_the_part_that_is_missing(
        self,
    ) -> None:
        """The run is not a plain replay and not a stopped one; the workflows page has to say which of the two it was."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_narration_failed_replay(self.REASON))

        await _fire(harness)

        assert harness.summary() == REPLAY_NARRATION_FAILED_SUMMARY

    async def test_the_dead_model_call_is_still_named_on_the_wide_event(self) -> None:
        """Delivering the run is not the same as the call being fine: a fleet-wide narration outage has to stay visible even though no fire failed."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_narration_failed_replay(self.REASON))

        await _fire(harness)

        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Playbook replayed but the narration failed; "
            "delivered the steps' record instead",
            workflow_id="wf_1",
            playbook_id="pb_1",
            reason=self.REASON,
        )


@pytest.mark.asyncio
class TestADiscardedShortcutLeavesARecordOnTheWorkflow:
    """wf_0d05167369cf lost a working playbook and nothing said why: the log line ages out, and the workflow itself never knew it had one."""

    async def test_a_stale_shortcut_records_the_hash_reason(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow, stale=True))

        await _fire(harness)

        discard = harness.discard_record()
        assert (discard.playbook_id, discard.revision) == ("pb_1", 0)
        assert discard.reason == "stale_workflow_hash"
        assert discard.details == {}
        # Stamped in UTC, not on the worker's local clock: a naive timestamp
        # read back six months later says the wrong hour and cannot be compared
        # with anything else in the record.
        assert discard.at.tzinfo is UTC
        assert last_await(harness.update_workflow).args[:2] == ("wf_1", USER_ID)

    async def test_an_exhausted_heal_records_the_attempts_it_spent(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(
            return_value=_distrusted(workflow, attempts=PLAYBOOK_HEAL_ATTEMPT_LIMIT)
        )

        await _fire(harness)

        discard = harness.discard_record()
        assert discard.reason == "heal_attempts_exhausted"
        assert discard.details == {"heal_attempts": str(PLAYBOOK_HEAL_ATTEMPT_LIMIT)}

    async def test_a_streak_that_ran_out_records_the_streak_and_what_flagged_it(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_suspect_replay("the mail body was empty"))
        harness.record_run_outcome = AsyncMock(
            return_value=_recorded(playbook, streak=PLAYBOOK_SUSPECT_STREAK_LIMIT)
        )

        await _fire(harness)

        discard = harness.discard_record()
        assert discard.reason == "suspect_streak_exhausted"
        assert discard.details == {
            "suspect_streak": str(PLAYBOOK_SUSPECT_STREAK_LIMIT),
            "suspect_reason": "the mail body was empty",
        }

    async def test_a_replay_that_spends_the_last_heal_attempt_drops_the_shortcut(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        playbook = _playbook(workflow)
        harness.get_for_workflow = AsyncMock(return_value=playbook)
        harness.playbook_run = AsyncMock(return_value=_stopped_replay())
        harness.record_run_outcome = AsyncMock(
            return_value=playbook.model_copy(
                update={
                    "last_run_status": PlaybookRunStatus.FAILED,
                    "heal_attempts": PLAYBOOK_HEAL_ATTEMPT_LIMIT,
                }
            )
        )

        await _fire(harness)

        harness.delete_revision.assert_awaited_once_with(
            "wf_1", USER_ID, playbook_id="pb_1", revision=0
        )
        assert last_await(harness.update_workflow).args[:2] == ("wf_1", USER_ID)
        discard = harness.discard_record()
        assert discard.reason == "heal_attempts_exhausted"
        assert discard.details == {
            "heal_attempts": str(PLAYBOOK_HEAL_ATTEMPT_LIMIT),
            "failure": "Playbook stopped at step 2 (send_email): boom.",
        }

    async def test_a_record_that_fails_keeps_the_shortcut_and_never_fails_the_fire(self) -> None:
        """The delete and its record land together, so a failed record leaves the shortcut on file; the run goes on."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow, stale=True))
        harness.update_workflow = AsyncMock(side_effect=ConnectionError("database away"))

        await _fire(harness)

        harness.chat.assert_awaited_once()
        assert harness.summary() == SHORTCUT_DISCARDED_SUMMARY
        harness.log.warning.assert_any_call(
            f"{LogTag.WORKER} Playbook discard failed; it stays on file for now",
            workflow_id="wf_1",
            playbook_id="pb_1",
            reason="stale_workflow_hash",
            error_type="ConnectionError",
        )


class TestAnAgentFireOverlapsToo:
    """A workflow owns ONE conversation across all its runs, so live work in it means the previous fire is still going.

    BUG: only the replay path checked, and it checked by taking the lock inside itself. On the
    agent path nothing was claimed until call_executor ran, a whole comms model call later — so a
    second fire arriving in that window found the lock free, ran, and had its dispatch absorbed by
    the first run's inbox, while THIS fire completed as a clean success whose trace held none of
    the work and whose completion notification never fired.
    """

    async def test_an_agent_fire_is_dropped_when_the_conversation_is_held(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.hold("task_9")

        await _fire(harness)

        harness.chat.assert_not_awaited()
        harness.playbook_run.assert_not_awaited()
        assert harness.skipped().status == "skipped"

    async def test_two_fires_admitted_at_once_take_turns(self) -> None:
        """The log refuses an overlapping run only after the quota charge; the admission key stops it before."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.acquire = AsyncMock(return_value=False)

        await _fire(harness)

        assert (
            last_await(harness.acquire).args[0] == f"{WORKFLOW_FIRE_ADMISSION_PREFIX}{workflow.id}"
        )
        assert last_await(harness.acquire).kwargs["nx"] is True
        harness.chat.assert_not_awaited()
        harness.tiered_limit.assert_not_awaited()
        assert harness.skipped().status == "skipped"

    async def test_a_busy_conversation_gives_the_admission_back_at_once(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.hold("task_9")

        await _fire(harness)

        harness.release.assert_awaited_once_with(f"{WORKFLOW_FIRE_ADMISSION_PREFIX}{workflow.id}")

    async def test_an_overlapped_fire_is_not_charged_a_plan_execution(self) -> None:
        """It ran nothing, so it must cost nothing: a workflow that overlaps itself repeatedly would otherwise eat the user's monthly quota on runs whose own record says they were skipped."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.hold("task_9")

        await _fire(harness)

        harness.tiered_limit.assert_not_awaited()

    async def test_an_overlapped_fire_leaves_its_trigger_batch_alone(self) -> None:
        """The batch is read-and-deleted in one step, so a fire that drains it and then drops out loses those events for good — the run it collided with already took its own batch and will never see these."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.hold("task_9")

        await _fire_with_context(harness, {"trigger_batch_key": "batch_1"})

        harness.drain.assert_not_awaited()

    async def test_a_fire_that_overlaps_an_approval_says_so_on_the_record(self) -> None:
        """Work waiting on an approval stays live work in the log for the whole approval window."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.hold("task_9", awaiting=("ap_1",))

        await _fire(harness)

        assert harness.summary() == OVERLAPPED_AWAITING_APPROVAL_SUMMARY

    async def test_an_overlapped_fire_gets_its_own_skipped_row_in_the_workflows_history(
        self,
    ) -> None:
        """Without a row the user sees a workflow that silently stopped producing runs."""
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.hold("task_9")

        await _fire(harness)

        row = harness.skipped()
        assert (row.workflow_id, row.user_id, row.trigger_type, row.status) == (
            "wf_1",
            USER_ID,
            TriggerType.MANUAL.value,
            "skipped",
        )
        assert row.completed_at == row.started_at
        harness.complete_execution.assert_not_awaited()


@pytest.mark.asyncio
class TestAHealRunReadsTheStoppedReplaysCalls:
    """Regression for exec_7f36ffbe9825: the heal run's read_run_record listed only its own calls."""

    REPLAYED = (
        RecordedCall(
            tool_name="web_search_tool",
            args={"query_text": "latest stable Python release"},
            result_digest=json.dumps({"results": [{"title": "Python 3.15.2"}]}),
            replayed=True,
        ),
        RecordedCall(
            tool_name="send_notification",
            args={"title": "Python release check", "message": "3.15.2"},
            result_digest=json.dumps({"sent": True}),
            replayed=True,
        ),
    )
    OWN = RecordedCall(
        tool_name="fetch_webpages",
        args={"urls": ["https://www.python.org/downloads/"]},
        result_digest=json.dumps({"pages": [{"title": "Downloads"}]}),
    )

    async def test_the_record_opens_with_the_replays_calls_and_the_trace_keeps_them_once(
        self, fake_redis: object
    ) -> None:
        listed: list[tuple[object, object]] = []

        async def heal_turn(
            _ports: object, _conversation_id: str, _user_id: str, fired: WorkflowFired
        ) -> MagicMock:
            record = fired.run.execution_id
            await append_call(record, self.OWN)
            config: RunnableConfig = {
                "configurable": {"stream_id": record, "workflow_id": "wf_1", "user_id": USER_ID}
            }
            listing = await read_run_record_tool.ainvoke({}, config=config)
            listed.extend((line["call"], line["tool"]) for line in listing["data"]["calls"])
            return MagicMock()

        with _step_seams(heal_turn):
            _, trace = await execute_workflow_as_chat(
                _workflow(),
                AGENT_USER,
                {},
                execution_id="exec_heal",
                replayed=self.REPLAYED,
            )

        assert listed == [
            ("web_search_tool#1", "web_search_tool"),
            ("send_notification#1", "send_notification"),
            ("fetch_webpages#1", "fetch_webpages"),
        ]
        assert trace == [*self.REPLAYED, self.OWN]

    async def test_each_fire_opens_a_record_of_its_own(self, fake_redis: object) -> None:
        """A later fire must not inherit an earlier fire's calls as its own history."""
        with _step_seams(AsyncMock()):
            await execute_workflow_as_chat(
                _workflow(),
                AGENT_USER,
                {},
                execution_id="exec_first",
                replayed=self.REPLAYED,
            )
            _, later = await execute_workflow_as_chat(
                _workflow(), AGENT_USER, {}, execution_id="exec_later"
            )

        assert later == []


def _logged_in(conversation: AsyncMock, append: AsyncMock) -> AsyncMock:
    """Stand in for log_in_workflow_conversation: conversation finds its chat, append is the accept."""

    async def log_in(workflow: Workflow, user_id: str, entry: Entry) -> OpenedConversation:
        conversation_id = await conversation(user_id, workflow.id)
        return OpenedConversation(
            conversation_id, await append(None, conversation_id, user_id, entry)
        )

    return AsyncMock(side_effect=log_in)


@contextmanager
def _step_seams(on_fire: Callable[..., Awaitable[object]]) -> Generator[None]:
    """Answer a fire without the step: on_fire stands in for the append, the outcome is a reply."""
    answered = EntryOutcome(
        settled=ReplySettled(
            id="s",
            reply_id="r",
            outcome=ReplyOutcome.ANSWERED,
            answers=("fired",),
            through=1,
            quote_target=None,
        ),
        reply=None,
        work=(),
    )
    with (
        patch(f"{MODULE}.runtime_ports"),
        patch(
            f"{MODULE}.log_in_workflow_conversation",
            _logged_in(AsyncMock(return_value="c1"), AsyncMock(side_effect=on_fire)),
        ),
        patch(f"{MODULE}.await_outcome", AsyncMock(return_value=answered)),
    ):
        yield


_MEETING = "someone is waiting on you for a meeting happening soon"


@pytest.mark.asyncio
class TestQuietHoursOnTheRecord:
    """A fire held for, or let through, the user's quiet hours says so in its history and message."""

    async def test_a_let_through_replay_opens_its_message_with_why_it_interrupts(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_finished_replay())

        await _fire_with_context(harness, {"quiet_hours": {"kind": "bypass", "reason": _MEETING}})

        delivered = last_await(harness.platform_delivery).kwargs["run"].text
        assert delivered == (
            f"I'm interrupting your quiet hours because {_MEETING}.\n\nAgenda sent."
        )
        assert last_await(harness.add_messages).args[3] == delivered
        assert harness.summary() == f"Ran during quiet hours: {_MEETING}. {REPLAY_SUMMARY}"
        # Let through as urgent, so delivery does not hold it for the end of quiet hours.
        assert (
            last_await(harness.platform_delivery).kwargs["run"].message_class
            is ProactiveMessageClass.URGENT
        )

    async def test_a_held_agent_run_says_it_waited(self) -> None:
        harness = _Harness(_workflow())

        await _fire_with_context(harness, {"quiet_hours": {"kind": "hold"}})

        assert harness.summary() == f"Held until your quiet hours ended. {AGENT_RUN_SUMMARY}"

    async def test_a_held_replay_delivers_its_text_unchanged(self) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=_finished_replay())

        await _fire_with_context(harness, {"quiet_hours": {"kind": "hold"}})

        assert last_await(harness.platform_delivery).kwargs["run"].text == "Agenda sent."


@pytest.mark.asyncio
class TestTheReplayIsLoggedAsOneUnitOfWork:
    """A replay is carried and finished in its workflow's log under one task id, so the screen shows it start and end."""

    CARDS: ClassVar[list[ToolDataEntry]] = [{"tool_name": "list_events", "data": {}}]

    def _harness(self, result: PlaybookRunResult | Exception) -> _LockedReplayHarness:
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=True)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.replay_result = result
        harness.cards.return_value = self.CARDS
        return harness

    async def _replay(self, result: PlaybookRunResult) -> _LockedReplayHarness:
        harness = self._harness(result)
        await _fire(harness)
        return harness

    def _finished(self, harness: _LockedReplayHarness, outcome: WorkOutcome) -> None:
        task_id = last_await(harness.work_started).args[2]
        assert harness.work_finished.await_args_list == [
            call(
                "conv_1",
                USER_ID,
                task_id,
                outcome,
                WorkReport(text="", tool_data=self.CARDS, nothing_for_user=True),
            )
        ]

    async def test_the_replay_takes_its_own_detached_exclusive_task(self) -> None:
        harness = await self._replay(PlaybookRunResult(ok=True, text="Agenda sent."))

        assert last_await(harness.work_started).args[:2] == ("conv_1", USER_ID)
        assert last_await(harness.work_started).kwargs == {"detached": True, "exclusive": True}
        task_id = last_await(harness.work_started).args[2]
        assert task_id.startswith(PLAYBOOK_REPLAY_STREAM_ID_PREFIX)
        assert UUID(task_id.removeprefix(PLAYBOOK_REPLAY_STREAM_ID_PREFIX)).version == 4

    async def test_the_replay_keeps_its_own_task_alive_in_its_conversation(self) -> None:
        harness = await self._replay(PlaybookRunResult(ok=True, text="Agenda sent."))

        task_id = last_await(harness.work_started).args[2]
        assert last_await(harness.alive).args == ("conv_1", f":{task_id}")
        harness.alive_task.cancel.assert_called_once_with()

    async def test_a_replay_the_log_refuses_fails_the_fire_naming_its_conversation(self) -> None:
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=True)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.work_started = AsyncMock(return_value=False)

        with pytest.raises(
            PlaybookReplayRefused, match="^workflow wf_1's conversation refused the replay"
        ):
            await _fire(harness)

        harness.run_playbook.assert_not_awaited()
        assert last_await(harness.complete_execution).kwargs["error_message"] == (
            "workflow wf_1's conversation refused the replay: other work runs there"
        )

    @pytest.mark.regression
    async def test_the_replay_logs_its_fire_with_the_agent_runs_workflow_card_first(
        self,
    ) -> None:
        harness = await self._replay(PlaybookRunResult(ok=True, text="Agenda sent."))

        (_ports, conversation_id, user_id, fire) = last_await(harness.fire_logged).args
        assert (conversation_id, user_id) == ("conv_1", USER_ID)
        assert isinstance(fire, WorkflowFired)
        assert (fire.id, fire.replayed) == ("workflow:exec_1:replay", True)
        assert fire.run.workflow == build_selected_workflow_data(harness.workflow)
        assert fire.run.execution_id == "exec_1"
        # The replay's work is caused by that fire, so a Stop logged after it refuses the work.
        cause = last_await(harness.work_started).args[3]
        assert cause is harness.fire_logged.return_value.appended.logged

    async def test_a_fire_the_log_refuses_stops_the_replay_before_its_work(self) -> None:
        workflow = _workflow()
        harness = _LockedReplayHarness(workflow, lock_free=True)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.fire_logged.side_effect = EntryRejected(RejectReason.FIRE_OVERLAPS)

        with pytest.raises(
            PlaybookReplayRefused, match="^workflow wf_1's conversation refused the replay"
        ):
            await _fire(harness)

        harness.work_started.assert_not_awaited()
        harness.run_playbook.assert_not_awaited()

    async def test_a_replay_that_held_finishes_done_with_its_calls_as_cards(self) -> None:
        trace = [RecordedCall(tool_name="list_events")]
        harness = await self._replay(PlaybookRunResult(ok=True, text="Agenda sent.", trace=trace))

        self._finished(harness, WorkOutcome.DONE)
        assert last_await(harness.cards).args[:2] == (trace, USER_ID)
        assert last_await(harness.cards).args[2].workflow_id == "wf_1"

    async def test_a_stopped_replay_finishes_cancelled(self) -> None:
        harness = await self._replay(PlaybookRunResult(ok=False, text="", stopped=True))

        self._finished(harness, WorkOutcome.CANCELLED)

    async def test_a_replay_that_did_not_hold_finishes_failed(self) -> None:
        harness = await self._replay(PlaybookRunResult(ok=False, text=""))

        self._finished(harness, WorkOutcome.FAILED)

    async def test_a_replay_that_raised_finishes_failed_with_no_calls(self) -> None:
        harness = self._harness(RuntimeError("tool exploded"))

        with pytest.raises(RuntimeError, match="^tool exploded$"):
            await _fire(harness)

        self._finished(harness, WorkOutcome.FAILED)
        assert last_await(harness.cards).args[0] == []


@pytest.mark.asyncio
class TestTheAdmissionNamesWhatHoldsTheConversation:
    """The overlap's holder and approval state are the only record of why a fire never ran."""

    @staticmethod
    def _workflow_event(harness: _Harness) -> dict[str, object]:
        event: dict[str, object] = {}
        for entry in harness.log.set_ns.call_args_list:
            if entry.args and entry.args[0] == "workflow":
                event.update(entry.kwargs)
        return event

    async def test_the_admission_is_a_bounded_set_nx_over_this_conversations_log(self) -> None:
        harness = _Harness(_workflow())

        await _fire(harness)

        assert last_await(harness.acquire).kwargs == {"ex": WORKFLOW_FIRE_ADMISSION_TTL, "nx": True}
        assert last_await(harness.log_state).args == ("conv_1", USER_ID)

    async def test_a_fire_beaten_to_the_admission_names_that_fire(self) -> None:
        harness = _Harness(_workflow())
        harness.acquire = AsyncMock(return_value=False)

        await _fire(harness)

        event = self._workflow_event(harness)
        assert event["lock_holder"] == "another fire being admitted"
        assert event["holder_awaiting_approval"] is False

    async def test_every_task_holding_the_conversation_is_named(self) -> None:
        harness = _Harness(_workflow())
        harness.live_work = (
            LiveWork(task_id="task_a", cause_through=1, answers=(), pending_approvals=()),
            LiveWork(task_id="task_b", cause_through=1, answers=(), pending_approvals=()),
        )

        await _fire(harness)

        assert self._workflow_event(harness)["lock_holder"] == "task_a,task_b"

    async def test_a_fire_still_waiting_for_its_answer_holds_the_conversation(self) -> None:
        harness = _Harness(_workflow())
        harness.log_state = AsyncMock(
            return_value=EMPTY.model_copy(update={"unsettled_fires": (4,)})
        )

        await _fire(harness)

        assert self._workflow_event(harness)["lock_holder"] == "an unanswered fire"

    async def test_a_manual_fire_that_overlaps_keeps_the_id_it_answered_with(self) -> None:
        harness = _Harness(_workflow())
        harness.hold("task_9")

        await _fire_with_context(harness, {"execution_id": "exec_manual"})

        assert harness.skipped().execution_id == "exec_manual"


def _cancelled_replay() -> tuple[str, PlaybookRunResult]:
    return (
        "conv_1",
        PlaybookRunResult(
            ok=False,
            stopped=True,
            failure="Playbook stopped at step 2 (send_email): the replay was stopped.",
            trace=[RecordedCall(tool_name="list_events")],
            llm_calls=2,
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("replay", [_finished_replay, _cancelled_replay])
async def test_a_replay_never_checks_its_own_playbook_as_freshly_frozen(
    replay: Callable[[], tuple[str, PlaybookRunResult]],
) -> None:
    """A replay runs the playbook it was given: the run that froze it already had its check."""
    workflow = _workflow()
    harness = _Harness(workflow)
    harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
    harness.playbook_run = AsyncMock(return_value=replay())
    distrust = AsyncMock(return_value=None)
    harness.extra.append(patch(f"{MODULE}.distrust_fresh_playbook", distrust))

    await _fire(harness)

    assert last_await(distrust).kwargs == {"healing": True}


def _recorded_paths(run_ledger: RunLedger) -> list[tuple[RunMode, RunPathReason]]:
    """Return the (mode, reason) pairs a fire wrote onto its run, in order."""
    return [
        (recorded.kwargs["run_mode"], recorded.kwargs["playbook_reason"])
        for recorded in run_ledger.run_path.await_args_list
    ]


class TestEveryPathIsRecordedOnItsRun:
    async def test_a_wait_met_fire_is_recorded_as_the_agents(self, run_ledger: RunLedger) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))

        await _fire_with_context(harness, {"wait_met": "The user just connected Gmail."})

        assert _recorded_paths(run_ledger) == [(RunMode.AGENT, RunPathReason.WAIT_MET)]

    async def test_a_playbook_lookup_failure_is_recorded_as_the_agents(
        self, run_ledger: RunLedger
    ) -> None:
        harness = _Harness(_workflow())
        harness.get_for_workflow = AsyncMock(side_effect=RuntimeError("database down"))

        await _fire(harness)

        assert _recorded_paths(run_ledger) == [(RunMode.AGENT, RunPathReason.LOOKUP_FAILED)]

    async def test_a_stale_playbook_is_recorded_as_the_agents(self, run_ledger: RunLedger) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow, stale=True))

        await _fire(harness)

        assert _recorded_paths(run_ledger) == [(RunMode.AGENT, RunPathReason.STALE_WORKFLOW_HASH)]

    async def test_a_playbook_out_of_heal_attempts_is_recorded_as_the_agents(
        self, run_ledger: RunLedger
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(
            return_value=_distrusted(workflow, PLAYBOOK_HEAL_ATTEMPT_LIMIT)
        )

        await _fire(harness)

        assert _recorded_paths(run_ledger) == [
            (RunMode.AGENT, RunPathReason.HEAL_ATTEMPTS_EXHAUSTED)
        ]

    async def test_a_heal_run_is_recorded_as_a_heal(self, run_ledger: RunLedger) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_distrusted(workflow))

        await _fire(harness)

        assert _recorded_paths(run_ledger) == [(RunMode.HEAL, RunPathReason.HEAL)]

    @pytest.mark.parametrize(
        ("result", "reason"),
        [
            (
                PlaybookRunResult(ok=False, failure="stopped at step 2", llm_calls=0),
                RunPathReason.REPLAY_STOPPED,
            ),
            (
                PlaybookRunResult(
                    ok=True,
                    text="t",
                    suspect="empty",
                    suspect_source="record",
                    trace=[],
                    llm_calls=1,
                ),
                RunPathReason.REPLAY_SUSPECT,
            ),
        ],
        ids=["stopped", "suspect"],
    )
    async def test_a_replay_handed_to_the_agent_is_recorded_as_a_replay_fallback(
        self, run_ledger: RunLedger, result: PlaybookRunResult, reason: RunPathReason
    ) -> None:
        workflow = _workflow()
        harness = _Harness(workflow)
        harness.get_for_workflow = AsyncMock(return_value=_playbook(workflow))
        harness.playbook_run = AsyncMock(return_value=("conv_1", result))

        await _fire(harness)

        assert _recorded_paths(run_ledger)[-1] == (RunMode.REPLAY_FALLBACK, reason)
