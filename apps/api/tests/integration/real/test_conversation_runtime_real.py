"""The conversation runtime wired end to end on real Postgres and Redis, with a scripted model.

Production ports throughout (the Postgres log, the comms graph runner, the Redis frames stream,
the effects that kick steps), except the turn builder, which skips the user's memory and
context slots, and the instant reaction, which is never asked for.
"""

import asyncio
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Generator,
    Mapping,
    Sequence,
)
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
import json
import time
from typing import Any, Literal, Protocol, TypeVar
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolCallChunk,
    ToolMessage,
)
from langchain_core.outputs import ChatGenerationChunk
from langgraph.config import get_config
from pydantic import PrivateAttr
import pytest
from redis import Redis as SyncRedis
from redis.asyncio import Redis
from redis.asyncio.client import Pipeline
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agents.context.slots import TIME_CONTEXT_MARKER, PromptSlot, mark, slot_of
from app.agents.core.background import (
    executor_runner,
    todo_run,
    todo_run_delivery,
)
from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.executor_queue import (
    PreparedQueuedTask,
    build_lock_value,
    hold_run_alive,
    keep_alive,
    try_acquire_lock,
)
from app.agents.core.background.executor_runner import (
    deliver_to_executor,
    leave_for_executor,
    wake_executor_for_inbox,
)
from app.agents.core.background.session import ExecutorRun, RunKind
from app.agents.core.background.todo_run import (
    ExecutorBusyError,
    TodoRunRequest,
    run_todo_on_executor,
)
from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.agents.core.graph_manager import GraphManager
from app.agents.core.nodes.follow_up_actions_node import FollowUpActions
from app.agents.core.nodes.memory_node import memory_node
from app.agents.core.subagents.subagent_runner import prepare_executor_execution
from app.agents.llm.recorded import RecordedChatModel
from app.agents.middleware.factory import create_comms_history_fold
from app.agents.tools import executor_tool
from app.agents.tools.core.registry import init_tool_registry
from app.agents.tools.run_record import append_call
from app.api.v1.middleware.tiered_rate_limiter import CostBudgetExceededException
from app.config.settings import settings
from app.constants import conversation as conversation_constants
from app.constants.agents import AgentTag
from app.constants.browser import (
    BrowserEngine,
    HandoffDecision,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
from app.constants.cache import (
    EXECUTOR_BUSY_PREFIX,
    EXECUTOR_BUSY_TTL,
    EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS,
)
from app.constants.chat import ConversationSource
from app.constants.comms import ANSWERED_TOOL_NAME, REACT_TOOL_NAME, STAY_SILENT_TOOL_NAME
from app.constants.conversation import (
    EVENTS_STREAM_MAXLEN,
    RUNNER_ALIVE_BEATS_PER_TTL,
    RUNNER_ALIVE_KEY_PREFIX,
    RUNNER_ALIVE_TTL_SECONDS,
    STEP_TICK_SECONDS,
)
from app.constants.graphs import GraphName
from app.constants.hil import (
    APPROVAL_REQUEST_TOOL_NAME,
    APPROVAL_TICKET_CONTEXT_KEY,
    BackgroundOwner,
)
from app.constants.notifications import NotificationChannel
from app.constants.todos import TodoWakeKind
from app.constants.waits import WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.core.lazy_loader import providers
from app.db.redis import redis_cache
from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.files import file_repository
from app.db.repositories.llm_calls import llm_calls_repository
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.waits import wait_repository
from app.db.repositories.workflows import workflow_repository
from app.models.agent_config import AgentConfigurable, StepTurnRef, agent_configurable
from app.models.agent_models import AgentRunnableConfig
from app.models.chat_models import ReactionBy, SourceCategory
from app.models.conversation_frame_models import (
    EntryFrame,
    EntryUpdatedFrame,
    OutputFrame,
    StateFrame,
    ToolDataEvent,
    WorkDeltaFrame,
)
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    Batch,
    CancelWork,
    DisplayState,
    Entry,
    LoggedEntry,
    Notice,
    Reaction,
    Reply,
    ReplySettled,
    StepClaim,
    StopBy,
    StopRequested,
    TodoRun,
    TodoWoke,
    UserMessage,
    WorkFinished,
    WorkflowFired,
    WorkOutcome,
    WorkStarted,
)
from app.models.conversation_screen_models import (
    ScreenFrame,
    ScreenInsertFrame,
    ScreenItem,
    ScreenUpdateFrame,
    WorkflowFiredItem,
    WorkItem,
    WorkStatus,
)
from app.models.conversation_send_models import SendMessageRequest
from app.models.files_models import FileDocument
from app.models.hil_models import ApprovalProposal
from app.models.llm_call_models import LLMCallDocument
from app.models.notification.notification_models import (
    ChannelDeliveryStatus,
    NotificationRecord,
    NotificationRequest,
    NotificationStatus,
)
from app.models.playbook_models import PlaybookDocument, ToolStep
from app.models.stream_events import ApprovalRequestEntry
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument
from app.models.todo_wake_models import TodoRunWake
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import WaitKey, WaitUpdate
from app.models.work_cancel_models import WorkCancelled
from app.models.workflow_execution_models import RecordedCall
from app.models.workflow_models import (
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowDocument,
    WorkflowStep,
)
from app.services import analytics_service, conversation_service, conversation_stop_service
from app.services.browser import host_client
from app.services.browser.handoff_buttons import decide_handoff_by_button
from app.services.browser.session import BrowserHostSession
from app.services.browser.store import BrowserRecord, PendingHandoff, save_record
from app.services.checkpoint_thread_reset import ThreadReset
from app.services.conversation import (
    composition,
    event_stream,
    log_store_claim,
    log_store_hint,
    step as step_module,
    sweeper,
)
from app.services.conversation.bot_followers import list_active_bot_conversations
from app.services.conversation.comms_runner import (
    CommsGraphRunner,
    CommsTurn,
    CommsTurnBuilder,
    step_turn_ref,
)
from app.services.conversation.comms_turn import build_comms_turn
from app.services.conversation.composition import (
    PostHogTurnAnalytics,
    RuntimeEffects,
)
from app.services.conversation.event_stream import (
    RedisStreamFrames,
    StreamedFrame,
    follow,
    read_frames,
)
from app.services.conversation.log import Accepted, accept
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import (
    AnswerPlainReply,
    Appended,
    EntryRejected,
    RuntimePorts,
)
from app.services.conversation.runtime import install_runtime_ports
from app.services.conversation.screen import project_screen
from app.services.conversation.send import send_message, submit_message
from app.services.conversation.step import advance
from app.services.conversation.sweeper import SweepReport, sweep_conversations
from app.services.conversation.tool_cards import fold_cards
from app.services.conversation.work_deltas import WorkDeltas, work_payloads
from app.services.conversation.work_log import (
    WorkReport,
    record_approval_decided,
    record_approval_requested,
    record_user_stop,
    record_work_carried,
    record_work_finished,
    record_work_started,
    work_of_run,
)
from app.services.conversation_stop_service import press_stop
from app.services.delivery.chat_channel import ChatChannel
from app.services.hil import jev_client, ledger_decide
from app.services.hil.answer_check import Justification, SaidTurn
from app.services.hil.gate import GateContext, read_gate_context
from app.services.hil.jev_client import decisions_url
from app.services.hil.open_items import (
    AnswerOutcome,
    ItemAnswer,
    answer_open_item,
    answer_plain_reply,
    open_items,
)
from app.services.hil.prompts import INSTANT_DENY_FACT
from app.services.hil.their_words import TheirWords
from app.services.llm_attribution import CallSubject, calling_with
from app.services.llm_metering import recorded_call
from app.services.notification.orchestrator import Notified
from app.services.notification_service import notification_service
from app.services.providers.provider_credentials_service import ProviderConfig
from app.services.workflow import thread_reset
from app.services.workflow.conversation_service import (
    build_selected_workflow_data,
    log_playbook_run,
)
from app.services.workflow.execution_service import (
    WorkflowFireOverlapped,
    WorkflowRunContinues,
    WorkflowTurnFailed,
)
from app.services.workflow.playbook import runner as playbook_runner
from app.services.workflow.playbook.runner import PlaybookNarration
from app.services.workflow.playbook.scripted_model import ScriptedCall
from app.utils.artifact_utils import FILE_LINKS
from app.utils.errors import ConversationIdTakenError
from app.workers.tasks import workflow_tasks
from app.workers.tasks.wait_tasks import resume_waiter
from app.workers.tasks.workflow_tasks import (
    _admit_fire_to_conversation,
    _Fire,
    _run_and_record_success,
    execute_workflow_as_chat,
    execute_workflow_as_playbook,
)
from shared.py.analytics.catalog.agents import AgentRunStarted
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.chat import (
    ChatMessageCancelled,
    ChatMessageCompleted,
    ChatWorkStopped,
)
from shared.py.analytics.catalog.workflows import WorkflowExecuted
from shared.py.analytics.context import (
    AnalyticsContext,
    analytics_context,
    current_analytics_context,
    worker_context,
)
from shared.py.approvals import ActionResult, ApprovalDecider, ApprovalOutcome
from shared.py.conversation_wire import (
    NEW_MESSAGE_BREAKER,
    BubbleTextDelta,
    ImageData,
    ReplyDeltaFrame,
    ReplyItem,
    ReplyOutcome,
    ReplyToMessageData,
    TimelineStepKind,
    ToolDataEntry,
)
from shared.py.ids import new_object_id
from shared.py.wide_events import _spawned_tasks
from tests._harness.steps import running_steps
from tests._harness.worker_redis import WorkerRedis
from tests.e2e._harness.graph_run import call as graph_call, comms_graph
from tests.factories import stable_object_id
from tests.helpers import item_text, last_await, present, shown_items
from tests.integration.real.ledger_fixtures import Edges
from tests.model_wire import LedgerRecorder
from tests.unit.services.conversation.log_helpers import described, workflow_run
from tests.unit.services.conversation.runtime_doubles import ScriptedApprovals
from tests.unit.services.conversation.test_comms_runner import (
    TEST_ATTRIBUTION,
    GatedModel,
    gated,
    humans,
    patched_graph,
    recall_call,
)
from tests.unit.services.hil.conftest import make_request

EntryT = TypeVar("EntryT")
_SETTLE_SECONDS = 30.0
_CONFIRM_SECONDS = 0.05
# Later than the approval register grace and a decision hand-off lease: what a sweep that late finds stuck is stuck.
_PAST_EVERY_SWEEP_GRACE = timedelta(minutes=3)


class _SweptLog(ConversationLogStore):
    """The production log; a claim that lapsed is swept at once, as production's sweep does within seconds.

    Only a lapse sweeps: a step that dies any other way leaves its inputs unanswered, for the test to see.
    """

    def __init__(self, sweeps: list[asyncio.Task[SweepReport]]) -> None:
        super().__init__(conversation_log_repository, _now)
        self._sweeps = sweeps

    async def beat(self, claim: StepClaim) -> bool:
        alive = await super().beat(claim)
        if not alive:
            self._sweeps.append(asyncio.create_task(sweep_conversations()))
        return alive


class _Effects(RuntimeEffects):
    """The production effects, recording cancels; kicks can be held so a test lines inputs up first."""

    def __init__(
        self,
        log: ConversationLogStore,
        frames: RedisStreamFrames,
        ports: Callable[[], RuntimePorts],
    ) -> None:
        super().__init__(log, frames, ports)
        self.cancelled: list[tuple[str, ...]] = []
        self.hold_kicks = False

    async def kick(self, conversation_id: str, user_id: str) -> None:
        if not self.hold_kicks:
            await super().kick(conversation_id, user_id)

    async def cancel_work(
        self, conversation_id: str, user_id: str, cancel: CancelWork
    ) -> WorkCancelled:
        self.cancelled.append(cancel.task_ids)
        return await super().cancel_work(conversation_id, user_id, cancel)

    async def start_ack(self, conversation_id: str, user_id: str, message_id: str) -> None:
        return None


@dataclass
class Rig:
    """One step-run conversation on the production ports."""

    conversation_id: str
    user_id: str
    ports: RuntimePorts
    effects: _Effects
    sweeps: list[asyncio.Task[SweepReport]]
    turns: list[tuple[StepClaim, Batch]] = field(default_factory=list)

    async def send(
        self, message_id: str, text: str, source: ConversationSource = ConversationSource.WEB
    ) -> int:
        sent = await send_message(
            self.conversation_id,
            AuthenticatedUser(user_id=self.user_id),
            SendMessageRequest(message_id=message_id, text=text),
            source,
        )
        return sent.accepted.seq

    async def submit(self, message_id: str, text: str) -> int:
        accepted = await submit_message(
            self.conversation_id,
            AuthenticatedUser(user_id=self.user_id),
            SendMessageRequest(message_id=message_id, text=text),
            ConversationSource.WEB,
        )
        return accepted.seq

    async def settle(self) -> None:
        """Wait until no step or sweep runs here; either may kick another step, so wait again."""
        async with asyncio.timeout(_SETTLE_SECONDS):
            while self.sweeps or running_steps():
                if self.sweeps:
                    await self.sweeps.pop()
                else:
                    await asyncio.wait(running_steps())

    async def entries(self) -> list[LoggedEntry]:
        return list(await self.ports.log.read_after(self.conversation_id, self.user_id, 0))

    async def of(self, kind: type[EntryT]) -> list[EntryT]:
        return [e.entry for e in await self.entries() if isinstance(e.entry, kind)]

    async def answered(self) -> list[tuple[ReplyOutcome, tuple[str, ...]]]:
        return [(s.outcome, s.answers) for s in await self.of(ReplySettled)]

    def step(self) -> StepTurnRef:
        """Return what the attempt running now hands the work it dispatches, read from its run as call_executor does."""
        step = agent_configurable(get_config()).get("conversation_step")
        assert step is not None
        return step

    async def start_work(self, task_id: str) -> bool:
        """Do what call_executor does inside the attempt running now."""
        return await record_work_started(
            self.step(),
            self.conversation_id,
            self.user_id,
            task_id,
        )


class RigFactory(Protocol):
    """Builds a conversation answered by model, holding history as the entries migration leaves it."""

    def __call__(
        self,
        model: GatedModel,
        history: Sequence[dict[str, str]] = (),
        build_turn: CommsTurnBuilder | None = None,
        tick: Callable[[], Awaitable[None]] = ...,
        approvals: AnswerPlainReply | None = None,
    ) -> Awaitable[Rig]: ...


def _run_config(conversation_id: str, user_id: str) -> AgentRunnableConfig:
    return {
        "configurable": {
            "thread_id": conversation_id,
            "conversation_id": conversation_id,
            "user_id": user_id,
            "agent_name": "comms_agent",
        },
        "metadata": {"user_id": user_id},
        "recursion_limit": 25,
        "agent_name": "comms_agent",
    }


def _turn_builder(
    turns: list[tuple[StepClaim, Batch]], user_id: str
) -> Callable[[StepClaim, Batch], Awaitable[CommsTurn]]:
    async def build(claim: StepClaim, batch: Batch) -> CommsTurn:
        turns.append((claim, batch))
        config = _run_config(claim.conversation_id, user_id)
        config["configurable"]["conversation_step"] = step_turn_ref(claim, batch)
        return CommsTurn(
            config=config,
            opening=[SystemMessage(content="STATIC PROMPT")],
            closing=[mark(HumanMessage(content="[clock]"), TIME_CONTEXT_MARKER)],
            state={"intent": "", "integration_usernames": {}},
            analytics=AnalyticsContext(attribution=TEST_ATTRIBUTION),
            run_started=AgentRunStarted(
                agent="comms", mode="interactive", conversation_id=claim.conversation_id
            ),
        )

    return build


async def _no_tick() -> None:
    """Never tick, so a budgeted turn's hint reads follow its events, not the wall clock."""
    await asyncio.Event().wait()


def _now() -> datetime:
    return datetime.now(UTC)


@pytest.fixture
async def rig_for(
    checkpointer_manager: CheckpointerManager,
    make_conversation: Callable[..., Awaitable[str]],
    user_id: str,
    real_redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[RigFactory]:
    """Build a step-run conversation whose comms graph answers with model, its step ticking fast."""
    monkeypatch.setattr(composition, "STEP_TICK_SECONDS", 0.01)
    async with AsyncExitStack() as stack:
        sweeps: list[asyncio.Task[SweepReport]] = []

        async def build(
            model: GatedModel,
            history: Sequence[dict[str, str]] = (),
            build_turn: CommsTurnBuilder | None = None,
            tick: Callable[[], Awaitable[None]] = composition._tick,
            approvals: AnswerPlainReply | None = None,
        ) -> Rig:
            conversation_id = f"convrt-{uuid4().hex[:10]}"
            await make_conversation(user_id, conversation_id, messages=list(history))
            turns: list[tuple[StepClaim, Batch]] = []
            log = _SweptLog(sweeps)
            frames = RedisStreamFrames()
            holder: list[RuntimePorts] = []
            effects = _Effects(log, frames, lambda: holder[0])
            ports = RuntimePorts(
                log=log,
                runner=CommsGraphRunner(
                    build_turn or _turn_builder(turns, user_id),
                    cancel_confirm_seconds=_CONFIRM_SECONDS,
                    history_fold=lambda: create_comms_history_fold(model),
                ),
                frames=frames,
                effects=effects,
                approvals=approvals or ScriptedApprovals(),
                analytics=PostHogTurnAnalytics(),
                clock=_now,
                tick=tick,
                links=FILE_LINKS,
            )
            holder.append(ports)
            install_runtime_ports(ports)
            graph = await stack.enter_async_context(
                comms_graph([], model=model, checkpointer_manager=checkpointer_manager)
            )
            stack.enter_context(patched_graph(graph))
            # The harness swaps in a fake Redis; this suite runs on the real one.
            stack.enter_context(patch.object(redis_cache, "redis", real_redis))
            return Rig(conversation_id, user_id, ports, effects, sweeps, turns)

        yield build
        await asyncio.gather(*sweeps)
        steps = running_steps()
        for task in steps:
            task.cancel()
        # A cancelled step still holds its connection until it has unwound.
        await asyncio.gather(*steps, return_exceptions=True)


@pytest.fixture
def tool_registry() -> None:
    """Register the real tool registry: tool cards resolve their categories through it."""
    if not providers.is_initialized("tool_registry"):
        init_tool_registry()


def _during(model: GatedModel, call: int, action: Callable[[], Awaitable[object]]) -> None:
    model._during[call] = action


@pytest.mark.service
async def test_a_message_sent_before_the_reply_commits_gets_one_reply_using_both(
    rig_for: RigFactory,
) -> None:
    model = gated("never shown", "booked at $900", hold=[0])
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.send("m2", "actually make it $900"))
    await rig.send("m1", "book it for $600")
    await rig.settle()
    assert [reply.text for reply in await rig.of(Reply)] == ["booked at $900"]
    assert await rig.answered() == [(ReplyOutcome.ANSWERED, ("m1", "m2"))]
    assert humans(model.prompts[1]).count("actually make it $900") == 1


def _ending(name: str, **args: object) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}"}])


@pytest.mark.service
async def test_a_react_call_puts_the_chat_models_reaction_on_the_message_and_says_nothing(
    rig_for: RigFactory,
) -> None:
    model = gated(_ending(REACT_TOOL_NAME, emoji="🙏", message_id=1), "a second model call")
    rig = await rig_for(model)
    await rig.send("m1", "thanks!")
    await rig.settle()
    [message] = await rig.of(UserMessage)
    assert message.reaction == Reaction(emoji="🙏", by=ReactionBy.CHAT_MODEL)
    assert [reply.text for reply in await rig.of(Reply) if reply.text] == []
    assert len(model.prompts) == 1


@pytest.mark.service
async def test_a_stay_silent_call_answers_with_nothing(rig_for: RigFactory) -> None:
    model = gated(
        _ending(STAY_SILENT_TOOL_NAME, reason="nothing to add", message_ids=[1]),
        "a second model call",
    )
    rig = await rig_for(model)
    await rig.send("m1", "ok")
    await rig.settle()
    [message] = await rig.of(UserMessage)
    assert message.reaction is None
    assert [reply.text for reply in await rig.of(Reply) if reply.text] == []
    assert len(model.prompts) == 1


async def _flights_being_found(rig: Rig, model: GatedModel) -> None:
    """m1 asks for flights and is told "on it"; the work t1 is left running."""

    async def dispatch() -> None:
        assert await rig.start_work("t1")

    _during(model, 0, dispatch)
    await rig.send("m1", "find me flights")
    await rig.settle()


async def _flights_found(rig: Rig) -> None:
    report = WorkReport("3 flights")
    await record_work_finished(rig.conversation_id, rig.user_id, "t1", WorkOutcome.DONE, report)


def _reacts_to(rig: Rig, model: GatedModel, call: int, message_id: str) -> None:
    """Script model call number call as a reaction to message_id, whose handle is known only once it is logged."""

    async def aim() -> None:
        [seq] = [e.seq for e in await rig.entries() if e.entry.id == message_id]
        model._replies[call] = _ending(REACT_TOOL_NAME, emoji="🙏", message_id=seq)

    _during(model, call, aim)


async def _heard(rig: Rig) -> list[str]:
    return [reply.text for reply in await rig.of(Reply) if reply.text]


@pytest.mark.service
async def test_a_reaction_to_one_message_never_covers_the_result_that_came_with_it(
    rig_for: RigFactory,
) -> None:
    model = gated("on it", "aimed below", "Found three flights.")
    rig = await rig_for(model)
    await _flights_being_found(rig, model)
    _reacts_to(rig, model, 1, "m2")
    # No step starts for m2 alone, so the one the result starts reads both.
    rig.effects.hold_kicks = True
    await rig.send("m2", "thanks!")
    rig.effects.hold_kicks = False
    await _flights_found(rig)
    await rig.settle()
    together = " ".join(humans(model.prompts[1]))
    assert "thanks!" in together and "3 flights" in together
    thanks = (await rig.of(UserMessage))[-1]
    assert thanks.reaction == Reaction(emoji="🙏", by=ReactionBy.CHAT_MODEL)
    assert await _heard(rig) == ["on it", "Found three flights."]


@pytest.mark.service
@pytest.mark.usefixtures("tool_registry")
async def test_a_result_that_joins_a_running_turn_is_told_though_the_turn_ends_on_a_reaction(
    rig_for: RigFactory,
) -> None:
    model = gated(
        "on it", recall_call("c1"), recall_call("c2"), "aimed below", "Found three flights."
    )
    rig = await rig_for(model)
    await _flights_being_found(rig, model)
    # The work ends while the turn on m2 is in its second model call, which goes on to a tool: it joins.
    _during(model, 2, lambda: _flights_found(rig))
    _reacts_to(rig, model, 3, "m2")
    await rig.send("m2", "ok cool")
    await rig.settle()
    assert "3 flights" not in " ".join(humans(model.prompts[2]))
    assert "3 flights" in " ".join(humans(model.prompts[3]))
    assert await _heard(rig) == ["on it", "Found three flights."]


@pytest.mark.service
@pytest.mark.usefixtures("tool_registry")
async def test_a_lookup_card_alone_does_not_tell_a_result(rig_for: RigFactory) -> None:
    named = _ending(ANSWERED_TOOL_NAME, message_ids=[1])
    model = gated("on it", recall_call("c1"), named, "Found three flights.")
    rig = await rig_for(model)
    await _flights_being_found(rig, model)
    await _flights_found(rig)
    await rig.settle()
    assert await _heard(rig) == ["on it", "Found three flights."]


@pytest.mark.service
async def test_a_reply_that_looks_like_a_reaction_tag_is_shown_as_the_text_it_is(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("<❤️>"))
    await rig.send("m1", "add milk to my list")
    await rig.settle()
    [message] = await rig.of(UserMessage)
    assert message.reaction is None
    assert [reply.text for reply in await rig.of(Reply)] == ["<❤️>"]
    assert await rig.answered() == [(ReplyOutcome.ANSWERED, ("m1",))]


@pytest.mark.service
async def test_a_side_question_during_work_is_answered_while_the_work_runs(
    rig_for: RigFactory,
) -> None:
    model = gated("on it", "it is noon")
    rig = await rig_for(model)
    started: list[bool] = []

    async def dispatch() -> None:
        started.append(await rig.start_work("t1"))

    _during(model, 0, dispatch)
    await rig.send("m1", "find me flights")
    await rig.settle()
    await rig.send("m2", "what time is it?")
    await rig.settle()
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert started == [True]
    assert [work.task_id for work in state.work] == ["t1"]
    assert [reply.text for reply in await rig.of(Reply)] == ["on it", "it is noon"]
    assert await rig.answered() == [
        (ReplyOutcome.ANSWERED, ("m1",)),
        (ReplyOutcome.ANSWERED, ("m2",)),
    ]


@pytest.mark.service
@pytest.mark.usefixtures("tool_registry")
async def test_a_side_question_mid_run_gets_its_own_reply_and_the_ask_is_still_answered(
    rig_for: RigFactory,
) -> None:
    model = gated(recall_call("c1"), recall_call("c2"), "36", "the summary")
    rig = await rig_for(model)
    # m2 lands while the committed run is still calling tools: it joins that run.
    _during(model, 1, lambda: rig.send("m2", "quick side question: what is 15% of 240?"))
    await rig.send("m1", "research the latest artemis news")
    await rig.settle()
    assert humans(model.prompts[2]).count("quick side question: what is 15% of 240?") == 1
    # The run answered only m2, so it went on with a note that m1 is still open.
    assert '#1 "research the latest artemis news"' in humans(model.prompts[3])[-1]
    assert [(reply.text, bool(reply.tool_data)) for reply in await rig.of(Reply)] == [
        ("", True),
        ("36", False),
        ("the summary", False),
    ]
    assert await rig.answered() == [
        (ReplyOutcome.INTERIM, ()),
        (ReplyOutcome.ANSWERED, ("m2",)),
        (ReplyOutcome.ANSWERED, ("m1",)),
    ]
    assert (await rig.of(ReplySettled))[-1].quote_target == "m1"


@pytest.mark.service
@pytest.mark.usefixtures("tool_registry")
async def test_work_started_after_a_message_joined_the_attempt_answers_that_message_too(
    rig_for: RigFactory,
) -> None:
    # "on it" names both messages: m1 (seq 1) and m2, logged below the cards' reply (seq 3).
    on_it = AIMessage(
        content="on it",
        tool_calls=[{"name": ANSWERED_TOOL_NAME, "args": {"message_ids": [1, 3]}, "id": "named"}],
    )
    model = gated(recall_call("c1"), recall_call("c2"), on_it, "both done")
    rig = await rig_for(model)
    # m2 lands after the first tool call committed the attempt, so it joins rather than restarts.
    _during(model, 1, lambda: rig.send("m2", "and a hotel"))
    _during(model, 2, lambda: rig.start_work("t1"))
    await rig.send("m1", "find me flights")
    await rig.settle()
    await record_work_finished(
        rig.conversation_id, rig.user_id, "t1", WorkOutcome.DONE, WorkReport("booked both")
    )
    await rig.settle()
    write_up = (await rig.of(ReplySettled))[-1]
    [m2_seq] = [e.seq for e in await rig.entries() if e.entry.id == "m2"]
    assert len(rig.turns) == 2
    assert [(w.task_id, w.cause_through, w.answers) for w in await rig.of(WorkStarted)] == [
        ("t1", m2_seq, ("m1", "m2"))
    ]
    assert {"m1", "m2"} <= set(write_up.answers)
    # The cards sit above m2, so they end answering nothing; "on it" opens below m2 and names both.
    assert [(reply.text, bool(reply.tool_data)) for reply in await rig.of(Reply)] == [
        ("", True),
        ("on it", False),
        ("both done", False),
    ]
    # The write-up answers both messages, so it quotes neither.
    assert write_up.quote_target is None


@pytest.mark.service
async def test_stop_mid_work_cancels_that_work_and_wakes_nothing(
    rig_for: RigFactory,
) -> None:
    model = gated("on it")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "find me flights")
    await rig.settle()
    await record_user_stop(rig.conversation_id, rig.user_id, "s1")
    await rig.settle()
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert rig.effects.cancelled == [("t1",)]
    assert state.work == ()
    assert len(await rig.of(StopRequested)) == 1
    assert len(await rig.of(Reply)) == 1


@pytest.mark.service
async def test_a_stop_cancels_only_the_work_before_it_and_reports_what_it_cancelled(
    rig_for: RigFactory, real_redis: Redis
) -> None:
    model = gated("on it")
    rig = await rig_for(model)
    lock = f"{EXECUTOR_BUSY_PREFIX}{rig.conversation_id}"
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "find me flights")
    await rig.settle()
    await real_redis.set(lock, "stream-1:t1")
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id="approval:a1",
            task_id="t1",
            approval_id="a1",
            description=described("Book it"),
            expires_at=None,
        ),
    )
    cancel_work = rig.effects.cancel_work
    asked: list[CancelWork] = []

    async def then_new_work_starts(
        conversation_id: str, user_id: str, cancel: CancelWork
    ) -> WorkCancelled:
        asked.append(cancel)
        cancelled = await cancel_work(conversation_id, user_id, cancel)
        # Work the user asks for right after the Stop starts and takes the executor.
        assert await record_work_carried(rig.conversation_id, rig.user_id, "t2")
        await real_redis.set(lock, "stream-2:t2")
        return cancelled

    captured: list[ServerEvent] = []

    def record(_user: object, event: ServerEvent, *_args: object, **_kwargs: object) -> None:
        captured.append(event)

    with (
        patch.object(rig.effects, "cancel_work", side_effect=then_new_work_starts),
        patch.object(conversation_stop_service, "capture", side_effect=record),
    ):
        stopped = await press_stop(rig.conversation_id, rig.user_id)
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert asked == [CancelWork(task_ids=("t1",), approval_ids=("a1",), by=StopBy.USER)]
    assert (stopped.work.executor_stopped, stopped.work.executor_task_id) == (True, "t1")
    assert await real_redis.get(lock) == "stream-2:t2"
    assert [work.task_id for work in state.work] == ["t2"]
    stops = [e for e in captured if isinstance(e, ChatWorkStopped)]
    assert stops == captured
    assert [(e.executor_stopped, e.pending_tasks, e.approvals) for e in stops] == [(True, 0, 0)]


@pytest.mark.service
async def test_work_started_after_a_stop_in_its_own_attempt_is_refused(
    rig_for: RigFactory,
) -> None:
    model = gated("stopped")
    rig = await rig_for(model)
    started: list[bool] = []

    async def stop_then_dispatch() -> None:
        await record_user_stop(rig.conversation_id, rig.user_id, "s1")
        started.append(await rig.start_work("t2"))

    dispatching: list[asyncio.Future[None]] = []

    async def a_tool_call_the_stop_lands_on() -> None:
        # The Stop cancels the run; the tool call already under way still reaches its dispatch.
        dispatching.append(asyncio.ensure_future(stop_then_dispatch()))
        await asyncio.shield(dispatching[0])

    _during(model, 0, a_tool_call_the_stop_lands_on)
    await rig.send("m1", "send the report")
    await rig.settle()
    await asyncio.gather(*dispatching)
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert started == [False]
    assert state.work == ()


@pytest.mark.service
async def test_a_result_landing_with_a_new_ask_is_delivered_in_the_same_reply(
    rig_for: RigFactory,
) -> None:
    model = gated("searching", "3 flights found, and I am booking the hotel")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "find me flights")
    await rig.settle()
    rig.effects.hold_kicks = True
    await record_work_finished(
        rig.conversation_id, rig.user_id, "t1", WorkOutcome.DONE, WorkReport("3 flights found")
    )
    await rig.send("m2", "also book a hotel")
    rig.effects.hold_kicks = False
    await advance(rig.ports, rig.conversation_id, rig.user_id)
    replies = await rig.of(Reply)
    shown = "\n".join(humans(model.prompts[1]))
    assert [settled.narrates for settled in await rig.of(ReplySettled)][1:] == [("t1",)]
    assert len(replies) == 2
    assert "3 flights found" in shown
    assert "also book a hotel" in shown
    assert {"m1", "m2"} <= set((await rig.answered())[-1][1])


async def _frames_until_settled(
    rig: Rig, connected: asyncio.Event | None = None
) -> list[StreamedFrame]:
    seen: list[StreamedFrame] = []
    async for streamed in follow(rig.ports.log, rig.conversation_id, rig.user_id, 0):
        if connected is not None:
            connected.set()
        if streamed is None:
            continue
        seen.append(streamed)
        if isinstance(streamed.frame, EntryFrame) and isinstance(
            streamed.frame.entry, ReplySettled
        ):
            return seen
    return seen


def _live(frames: Sequence[StreamedFrame]) -> list[tuple[str | None, dict[str, object]]]:
    """Return the frames read off the stream with their ids; a log replay depends on when a client connected."""
    return [(f.stream_id, f.frame.model_dump(mode="json")) for f in frames if f.stream_id]


@pytest.mark.service
async def test_two_clients_on_one_conversation_see_the_same_frames(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("hello there"))
    connected = (asyncio.Event(), asyncio.Event())
    first = asyncio.create_task(_frames_until_settled(rig, connected[0]))
    second = asyncio.create_task(_frames_until_settled(rig, connected[1]))
    # Both clients have connected (their catch-up is sent) before anything is said.
    await asyncio.gather(*(event.wait() for event in connected))
    await rig.send("m1", "hi")
    async with asyncio.timeout(_SETTLE_SECONDS):
        a, b = await asyncio.gather(first, second)
    await rig.settle()
    assert _live(a) == _live(b)
    kinds = [frame["kind"] for _, frame in _live(a)]
    assert "reply_delta" in kinds
    assert kinds[-1] == "entry"


@pytest.mark.service
async def test_a_client_resuming_from_a_seq_replays_what_it_missed(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("hello there"))
    await rig.send("m1", "hi")
    await rig.settle()
    resumed = [streamed.frame for streamed in await _frames_until_settled(rig)]
    entries = [frame.entry.kind.value for frame in resumed if isinstance(frame, EntryFrame)]
    assert entries[:3] == ["user_message", "reply", "reply_settled"]


async def _never_disconnected() -> bool:
    return False


@pytest.mark.service
async def test_the_events_stream_sends_only_json_data_lines_and_comment_keepalives(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("hello there"))
    await rig.send("m1", "hi")
    await rig.settle()
    lines = event_stream.event_lines(
        event_stream.follow_screen(rig.ports.log, rig.conversation_id, rig.user_id),
        rig.user_id,
        _never_disconnected,
        asyncio.Event(),
    )
    blocks: list[str] = []
    with patch.object(event_stream, "read_frames", partial(read_frames, block_ms=1)):
        async for block in lines:
            blocks.append(block)
            if block.startswith(":"):
                break
    await lines.aclose()
    data = [line for block in blocks for line in block.splitlines() if line.startswith("data:")]
    assert blocks[-1] == ": keepalive\n\n"
    assert data and all(json.loads(line.removeprefix("data: ")) for line in data)


@pytest.mark.service
async def test_an_open_events_stream_ends_at_once_when_the_process_is_stopping(
    rig_for: RigFactory, real_redis: WorkerRedis
) -> None:
    rig = await rig_for(gated("hello there"))
    stopping = asyncio.Event()
    lines = event_stream.event_lines(
        event_stream.follow_screen(rig.ports.log, rig.conversation_id, rig.user_id),
        rig.user_id,
        _never_disconnected,
        stopping,
    )
    await anext(lines)
    await anext(lines)
    # The screen and state frames are sent; the next read blocks in XREAD for EVENTS_BLOCK_MS.
    waiting = asyncio.ensure_future(anext(lines))
    await real_redis.wait_for_blocked_reader()
    stopping.set()
    async with asyncio.timeout(1):
        with pytest.raises(StopAsyncIteration):
            await waiting


@pytest.mark.service
async def test_the_events_stream_opens_on_the_screen_and_patches_it_to_the_log_projection(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("first answer", "second answer"))
    await rig.send("m1", "hi")
    await rig.settle()
    with patch.object(event_stream, "read_frames", partial(read_frames, block_ms=1)):
        frames = event_stream.follow_screen(rig.ports.log, rig.conversation_id, rig.user_id)
        opened = await anext(frames)
        assert isinstance(opened, ScreenFrame)
        assert list(opened.items) == project_screen(
            rig.conversation_id, await rig.entries(), FILE_LINKS
        )
        shown = list(opened.items)
        while await anext(frames) is not None:
            pass
        await rig.send("m2", "and again")
        await rig.settle()
        while (frame := await anext(frames)) is not None:
            if isinstance(frame, ScreenInsertFrame):
                later = [at for at, item in enumerate(shown) if item.seq > frame.item.seq]
                shown.insert(later[0] if later else len(shown), frame.item)
            elif isinstance(frame, ScreenUpdateFrame):
                shown = [frame.item if item.id == frame.item.id else item for item in shown]
        await frames.aclose()
    assert shown == project_screen(rig.conversation_id, await rig.entries(), FILE_LINKS)
    assert [item.id for item in shown][: len(opened.items)] == [item.id for item in opened.items]


def _settles(frame: OutputFrame) -> bool:
    return isinstance(frame, EntryFrame) and isinstance(frame.entry, ReplySettled)


async def _whole_stream(rig: Rig) -> list[StreamedFrame]:
    return await read_frames(rig.conversation_id, "0-0", block_ms=1)


async def _resumed_after(rig: Rig, seq: int) -> list[StreamedFrame]:
    """Every frame a client resuming after seq is sent before it waits for new ones."""
    seen: list[StreamedFrame] = []
    with patch.object(event_stream, "read_frames", partial(read_frames, block_ms=1)):
        async for streamed in follow(rig.ports.log, rig.conversation_id, rig.user_id, seq):
            if streamed is None:
                return seen
            seen.append(streamed)
    return seen


@pytest.mark.service
async def test_one_append_streams_one_entry_frame_and_at_most_one_state_frame(
    rig_for: RigFactory,
) -> None:
    """Regression (live test): every accept streamed its entry and state twice, every append re-sent ~3 entries."""
    rig = await rig_for(gated("first answer", "second answer"))
    await rig.send("m1", "hi")
    await rig.settle()
    await rig.send("m2", "and again")
    await rig.settle()
    frames = [streamed.frame for streamed in await _whole_stream(rig)]
    entry_seqs = [frame.seq for frame in frames if isinstance(frame, EntryFrame)]
    states = [frame for frame in frames if isinstance(frame, StateFrame)]
    assert entry_seqs == [logged.seq for logged in await rig.entries()]
    assert len(states) <= len(entry_seqs)


@dataclass(frozen=True)
class _Budget:
    """Postgres statements and Redis round trips (a pipeline is one), before the reply opened and in all."""

    postgres: int
    postgres_before_text: int
    redis: int
    redis_before_text: int


# Second turn at the production tick (no hint read, no memory work); Redis counts one PUBLISH per
# activity advance; after the text the usage row locks its chat first (live_parents).
PLAIN_TURN = _Budget(postgres=28, postgres_before_text=11, redis=30, redis_before_text=17)
# The same turn with the attempt also logging the work it hands the executor before any text (its push too).
WORK_TURN = _Budget(postgres=46, postgres_before_text=21, redis=32, redis_before_text=20)


class _RecordedModel(RecordedChatModel, GatedModel):
    """A scripted model that writes its ledger rows, as every production client does."""

    # The recorder's _astream makes any model look like it streams, and this one cannot.
    disable_streaming: bool | Literal["tool_calling"] = True


@contextmanager
def _counting_statements(engine: AsyncEngine) -> Generator[list[str]]:
    """Record every statement the repository engine sends while the block runs."""
    statements: list[str] = []

    def record(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


@contextmanager
def _marking_reply_opens(
    rig: Rig, statements: list[str], trips: list[float], marks: list[tuple[int, int]]
) -> Generator[None]:
    """Just before the turn's reply is appended, note the statements and Redis trips so far."""
    append_fenced = rig.ports.log.append_fenced

    async def mark_then_append(claim: StepClaim, entry: Entry) -> Appended:
        if isinstance(entry, Reply) and not marks:
            marks.append((len(statements), len(trips)))
        return await append_fenced(claim, entry)

    with patch.object(rig.ports.log, "append_fenced", mark_then_append):
        yield


def _count_redis_trips(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the time of every Redis round trip from now on, a pipeline counting as one."""
    trips: list[float] = []
    command, flush = Redis.execute_command, Pipeline.execute

    async def counted_command(self: Redis, *args: Any, **options: Any) -> Any:
        trips.append(time.time())
        return await command(self, *args, **options)

    async def counted_flush(self: Pipeline, raise_on_error: bool = True) -> list[Any]:
        trips.append(time.time())
        return await flush(self, raise_on_error)

    monkeypatch.setattr(Redis, "execute_command", counted_command)
    monkeypatch.setattr(Pipeline, "execute", counted_flush)
    return trips


@dataclass(frozen=True)
class _Turn:
    spent: _Budget
    statements: list[str]
    #: One entry per llm_calls ledger insert in the turn: whether the reply had opened by then.
    ledger_after_text: list[bool]


async def _measured_turn(rig: Rig, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> _Turn:
    """Submit a second message, settle, and count what its turn cost before its first text and in all."""
    # The spawned memory work (retain, precompute, chat index) is no turn's own: unawaited, so the
    # first turn's lands in the second's window, and it costs what the process's models make it.
    with (
        patch(f"{memory_node.__module__}._store_user_memory_background", new=AsyncMock()),
        patch(f"{memory_node.__module__}._precompute_next_turn_background", new=AsyncMock()),
        patch("app.services.conversation.composition.index_chat", new=AsyncMock()),
    ):
        await rig.send("m1", "hi")
        await rig.settle()
        marks: list[tuple[int, int]] = []
        ledger_after_text: list[bool] = []
        insert = llm_calls_repository.create

        async def noted_insert(doc: LLMCallDocument) -> LLMCallDocument:
            ledger_after_text.append(bool(marks))
            return await insert(doc)

        monkeypatch.setattr(llm_calls_repository, "create", noted_insert)
        trips = _count_redis_trips(monkeypatch)
        with (
            _counting_statements(engine) as statements,
            _marking_reply_opens(rig, statements, trips, marks),
            # The claim's liveness beat is the wall clock's (an EXPIRE every 2.5 s held), not the turn's.
            patch.object(rig.ports.log, "beat", AsyncMock(return_value=True)),
        ):
            with patch("app.services.conversation.send.capture"):
                await rig.submit("m2", "and again")
            await rig.settle()
    [(postgres_before_text, redis_before_text)] = marks
    spent = _Budget(
        postgres=len(statements),
        postgres_before_text=postgres_before_text,
        redis=len(trips),
        redis_before_text=redis_before_text,
    )
    return _Turn(spent=spent, statements=statements, ledger_after_text=ledger_after_text)


def _within(spent: _Budget, budget: _Budget) -> None:
    assert spent.postgres <= budget.postgres, spent
    assert spent.postgres_before_text <= budget.postgres_before_text, spent
    assert spent.redis <= budget.redis, spent
    assert spent.redis_before_text <= budget.redis_before_text, spent


@pytest.mark.service
async def test_a_plain_turn_stays_within_its_postgres_and_redis_budget(
    rig_for: RigFactory, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = gated("first answer", "second answer", model=_RecordedModel)
    rig = await rig_for(model, tick=_no_tick)
    turn = await _measured_turn(rig, pg_engine, monkeypatch)
    _within(turn.spent, PLAIN_TURN)
    # The optional writes wait for the first text and still happen exactly once.
    assert turn.ledger_after_text == [True]


@pytest.mark.service
async def test_a_message_over_the_budget_is_refused_before_it_is_logged_or_answered(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("first answer", "never said"))
    await rig.send("m1", "hi")
    await rig.settle()
    before = await rig.entries()
    refused = AsyncMock(side_effect=CostBudgetExceededException(feature="chat_messages"))
    with (
        patch("app.services.conversation.send.charge_turn", refused),
        pytest.raises(CostBudgetExceededException),
    ):
        await rig.submit("m2", "and again")
    await rig.settle()
    assert await rig.entries() == before


@pytest.mark.service
async def test_a_turn_that_hands_off_work_stays_within_its_postgres_and_redis_budget(
    rig_for: RigFactory, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = gated("first answer", "on it")
    rig = await rig_for(model, tick=_no_tick)
    started: list[bool] = []

    async def dispatch() -> None:
        started.append(await rig.start_work("t1"))

    _during(model, 1, dispatch)
    turn = await _measured_turn(rig, pg_engine, monkeypatch)
    assert started == [True]
    _within(turn.spent, WORK_TURN)


@pytest.mark.service
async def test_a_reply_settles_before_its_follow_up_suggestions_are_made(
    rig_for: RigFactory,
) -> None:
    """Regression (live test): every turn settled ~4 s after its answer, waiting on the follow-up call."""
    rig = await rig_for(gated("first answer", "second answer"))
    await rig.send("m1", "hi")
    await rig.settle()
    release = asyncio.Event()

    async def suggest_slowly(*_args: object, **_kwargs: object) -> FollowUpActions:
        await release.wait()
        return FollowUpActions(actions=["Ask more"])

    with patch(f"{FollowUpActions.__module__}.ainvoke_structured", side_effect=suggest_slowly):
        before = (await rig.entries())[-1].seq
        await rig.send("m2", "and again")
        # The follow-up call is still held, so the reply can only settle without it.
        async with asyncio.timeout(_SETTLE_SECONDS):
            async for streamed in follow(rig.ports.log, rig.conversation_id, rig.user_id, before):
                if streamed is not None and _settles(streamed.frame):
                    break
        release.set()
        await rig.settle()

    assert (await rig.of(Reply))[-1].follow_up_actions == ("Ask more",)
    updated = [s.frame for s in await _whole_stream(rig) if isinstance(s.frame, EntryUpdatedFrame)]
    assert [frame.entry.follow_up_actions for frame in updated if isinstance(frame.entry, Reply)][
        -1
    ] == ("Ask more",)


@pytest.mark.service
async def test_a_client_resuming_from_a_seq_gets_each_later_frame_once(
    rig_for: RigFactory,
) -> None:
    """Regression (live test): after=<seq> replayed the log and then the whole stream from its start."""
    rig = await rig_for(gated("first answer", "second answer"))
    await rig.send("m1", "hi")
    await rig.settle()
    resume_after = (await rig.entries())[-1].seq
    await rig.send("m2", "and again")
    await rig.settle()

    resumed = [streamed.frame for streamed in await _resumed_after(rig, resume_after)]

    entry_seqs = [frame.seq for frame in resumed if isinstance(frame, EntryFrame)]
    later = [logged.seq for logged in await rig.entries() if logged.seq > resume_after]
    assert entry_seqs == later
    first_reply = next(e.reply_id for e in await rig.of(Reply))
    assert not [
        frame
        for frame in resumed
        if isinstance(frame, ReplyDeltaFrame) and frame.reply_id == first_reply
    ]


@pytest.mark.service
async def test_a_step_killed_mid_thinking_is_answered_after_the_sweep(
    rig_for: RigFactory, real_redis: Redis
) -> None:
    model = gated("never shown", "here you go", hold=[0])
    rig = await rig_for(model)
    await rig.send("m1", "what's on today?")
    async with asyncio.timeout(_SETTLE_SECONDS):
        await model.entered(0).wait()
    killed = running_steps()
    for step in killed:
        step.cancel()
    await asyncio.wait(killed)
    # The dead process's liveness lapses; nothing else of it survives.
    for key in await real_redis.keys("conv:alive:*"):
        await real_redis.delete(key)
    await sweep_conversations()
    await rig.settle()
    assert [reply.text for reply in await rig.of(Reply)] == ["here you go"]
    assert (await rig.answered())[-1] == (ReplyOutcome.ANSWERED, ("m1",))


@pytest.mark.service
async def test_the_sweep_reports_work_whose_executor_died_in_a_reply_narrating_it(
    rig_for: RigFactory,
) -> None:
    model = gated("working on it", "sorry, that stopped before it finished")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t9"))
    await rig.send("m1", "clean my inbox")
    await rig.settle()
    await sweep_conversations()
    await rig.settle()
    finished = await rig.of(WorkFinished)
    assert [(f.task_id, f.outcome) for f in finished] == [("t9", WorkOutcome.LOST)]
    assert (await rig.of(Reply))[-1].narrates == ("t9",)


@pytest.mark.service
@pytest.mark.regression
async def test_a_connect_the_chat_waited_on_is_answered_without_the_user_typing(
    rig_for: RigFactory,
) -> None:
    model = gated("connect Gmail first", "Gmail is in, the report is on its way")
    rig = await rig_for(model)
    await rig.send("m1", "email Sam the report")
    await rig.settle()
    await wait_repository.keep(
        WaitKey(
            user_id=rig.user_id,
            condition=WaitCondition.INTEGRATION_CONNECTED,
            subject_id="gmail",
            waiter=WaiterKind.CHAT,
            waiter_id=rig.conversation_id,
        ),
        WaitUpdate(subject_name="Gmail", stream_id=None),
    )
    [wait] = await wait_repository.find_met(
        rig.user_id, WaitCondition.INTEGRATION_CONNECTED, "gmail"
    )
    await resume_waiter({"job_id": "job-wait-met"}, rig.user_id, wait.id)
    await rig.settle()
    await asyncio.gather(*_spawned_tasks, return_exceptions=True)
    assert [reply.text for reply in await rig.of(Reply)][-1] == (
        "Gmail is in, the report is on its way"
    )
    assert any("The user just connected Gmail." in text for text in humans(model.prompts[1]))


async def _paused_on(rig: Rig, model: GatedModel, expires_at: datetime | None) -> None:
    """Start t1 in a chat turn and pause it on approval a1, as the gate logs it."""
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "send the invoice")
    await rig.settle()
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id="approval:a1",
            task_id="t1",
            approval_id="a1",
            description=described("Send it"),
            expires_at=expires_at,
        ),
    )


async def _settled_by_sweeps(rig: Rig) -> tuple[list[ApprovalDecided], list[WorkFinished]]:
    """Sweep twice, past every grace a sweep waits out, and let the step answer: what the log then holds."""
    later = replace(rig.ports, clock=lambda: _now() + _PAST_EVERY_SWEEP_GRACE)
    install_runtime_ports(later)
    try:
        for _ in range(2):
            await sweep_conversations()
            await rig.settle()
    finally:
        install_runtime_ports(rig.ports)
    return await rig.of(ApprovalDecided), await rig.of(WorkFinished)


@pytest.mark.service
async def test_work_waiting_on_an_approval_no_store_holds_is_settled_once(
    rig_for: RigFactory,
) -> None:
    model = gated("on it", "I could not send it")
    rig = await rig_for(model)
    await _paused_on(rig, model, expires_at=None)
    spawned = _Spawned(rig, finish_with="Withdrawn.")

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        decided, _ = await _settled_by_sweeps(rig)
        await asyncio.gather(*spawned.finishing)
        await rig.settle()
        _, finished = await _settled_by_sweeps(rig)

    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert [(d.approval_id, d.outcome) for d in decided] == [("a1", "withdrawn")]
    # The delivered run reports the skip; t1's own run is gone, so a later sweep finds it lost.
    assert [(f.task_id, f.outcome) for f in finished] == [
        (spawned.task_ids[0], WorkOutcome.DONE),
        ("t1", WorkOutcome.LOST),
    ]
    assert state.work == ()
    assert state.display is DisplayState.IDLE
    # The step tells the user in a reply that narrates the task.
    assert any("t1" in settled.narrates for settled in await rig.of(ReplySettled))


@pytest.mark.service
async def test_work_waiting_on_an_expired_approval_is_settled_once_as_expired(
    rig_for: RigFactory,
) -> None:
    model = gated("on it", "the approval expired")
    rig = await rig_for(model)
    await _paused_on(rig, model, expires_at=datetime.now(UTC) - timedelta(hours=1))
    spawned = _Spawned(rig, finish_with="Expired.")

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        decided, _ = await _settled_by_sweeps(rig)
        await asyncio.gather(*spawned.finishing)
        await rig.settle()
        _, finished = await _settled_by_sweeps(rig)

    assert [(d.approval_id, d.outcome) for d in decided] == [("a1", "expired")]
    # The delivered run reports the skip; t1's own run is gone, so a later sweep finds it lost.
    assert [(f.task_id, f.outcome) for f in finished] == [
        (spawned.task_ids[0], WorkOutcome.DONE),
        ("t1", WorkOutcome.LOST),
    ]


@pytest.mark.service
async def test_an_approval_holds_the_work_until_the_user_decides(
    rig_for: RigFactory,
) -> None:
    model = gated("on it")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "send the invoice")
    await rig.settle()
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id="approval:a1",
            task_id="t1",
            approval_id="a1",
            description=described("Send the invoice"),
            expires_at=None,
        ),
    )
    waiting = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    await record_approval_decided(
        rig.conversation_id, rig.user_id, "a1", ApprovalOutcome.APPROVED, ApprovalDecider.USER
    )
    await record_approval_decided(
        rig.conversation_id, rig.user_id, "a1", ApprovalOutcome.APPROVED, ApprovalDecider.USER
    )
    decided = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert [work.pending_approvals for work in waiting.work] == [("a1",)]
    assert waiting.display is DisplayState.AWAITING_APPROVAL
    assert [work.pending_approvals for work in decided.work] == [()]
    assert len(await rig.of(ApprovalDecided)) == 1
    assert [(a.description.headline, a.expires_at) for a in await rig.of(ApprovalRequested)] == [
        ("Send the invoice", None)
    ]


@pytest.mark.service
async def test_work_that_ended_on_a_pending_approval_waits_for_it_and_a_stop_closes_it(
    rig_for: RigFactory,
) -> None:
    """Regression (live test): the proposing task finished at once, so its question landed after the decision and Stop missed the approval."""
    model = gated("on it", "unused")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "add a todo")
    await rig.settle()
    approval_id = await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=rig.conversation_id,
            user_id=rig.user_id,
            fingerprint=f"fp-{uuid4().hex}",
            tool_name="CREATE_TODO",
            summary="Create the todo",
            owner_agent="executor",
            task_id="t1",
        ),
        new_approval_id(),
    )
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id=f"approval:{approval_id}",
            task_id="t1",
            approval_id=approval_id,
            description=described("Create it"),
            expires_at=None,
        ),
    )
    await record_work_finished(
        rig.conversation_id,
        rig.user_id,
        "t1",
        WorkOutcome.DONE,
        WorkReport("Approve it?"),
        continued_by_decision=True,
    )
    await rig.settle()
    waiting = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert waiting.display is DisplayState.AWAITING_APPROVAL
    assert "t1" not in [reply.reply_id for reply in await rig.of(Reply)]

    stopped = await record_user_stop(rig.conversation_id, rig.user_id, "s1")
    late = await ledger_decide.decide_ledger(
        approval_id, user_id=rig.user_id, kind="approve", via="card"
    )

    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert stopped.approval_ids == [approval_id]
    assert row is not None and row.outcome is ApprovalOutcome.CANCELLED
    assert (late.committed, late.outcome) == (False, ApprovalOutcome.CANCELLED)
    assert (await rig.ports.log.state(rig.conversation_id, rig.user_id)).work == ()


async def _legacy_turn(rig: Rig, said: str) -> None:
    """Run one turn the way the legacy stream path did: the comms graph straight on the conversation's thread."""
    graph = await GraphManager.get_graph(GraphName.COMMS)
    await graph.ainvoke(
        {"messages": [HumanMessage(content=said)], "intent": "", "integration_usernames": {}},
        _run_config(rig.conversation_id, rig.user_id),
    )


@pytest.mark.service
async def test_a_conversation_continues_on_the_step_with_its_logged_history(
    rig_for: RigFactory,
) -> None:
    model = gated("Paris is lovely in May", "May 12 to 19 then")
    rig = await rig_for(
        model,
        history=[
            {"type": "user", "response": "when should I visit Paris?", "message_id": "old-u"},
            {"type": "bot", "response": "Paris is lovely in May", "message_id": "old-b"},
        ],
    )
    await _legacy_turn(rig, "when should I visit Paris?")
    with (
        patch("app.services.conversation.send.charge_turn", new_callable=AsyncMock),
        patch("app.services.conversation.send.capture"),
    ):
        accepted = await submit_message(
            rig.conversation_id,
            AuthenticatedUser(user_id=rig.user_id),
            SendMessageRequest(message_id="m1", text="book a week then"),
            ConversationSource.WEB,
        )
    await rig.settle()
    shown = model.prompts[1]
    assert accepted.seq == 4
    assert [reply.text for reply in await rig.of(Reply)] == [
        "Paris is lovely in May",
        "May 12 to 19 then",
    ]
    assert (await rig.answered())[-1] == (ReplyOutcome.ANSWERED, ("m1",))
    assert humans(shown).count("when should I visit Paris?") == 1
    assert [str(m.content) for m in shown if isinstance(m, AIMessage)] == ["Paris is lovely in May"]
    assert humans(shown).count("book a week then") == 1


def _card(tool_name: str) -> ToolDataEntry:
    return {"tool_name": tool_name, "data": {"n": 1}, "timestamp": "2026-11-13T00:00:00+00:00"}


@pytest.mark.service
async def test_executor_cards_stream_as_work_deltas_and_stay_on_the_finished_work(
    rig_for: RigFactory,
) -> None:
    model = gated("searching", "3 flights found")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "find me flights")
    await rig.settle()
    raw = [_card("search_flights"), _card("flight_list")]
    deltas = WorkDeltas(rig.conversation_id, "t1")
    deltas({"tool_data": raw[0]})
    deltas({"reasoning": {"content": "thinking"}})
    deltas({"tool_data": [raw[1], _card("price_chart")]})
    await deltas.drain()
    resumed = WorkDeltas(rig.conversation_id, "t1")
    resumed({"tool_data": _card("booking")})
    await resumed.drain()
    cards = (_card("search_flights"), _card("flight_list"), _card("price_chart"), _card("booking"))
    await record_work_finished(
        rig.conversation_id,
        rig.user_id,
        "t1",
        WorkOutcome.DONE,
        WorkReport("3 flights found", cards),
    )
    await rig.settle()
    streamed = await read_frames(rig.conversation_id, "0", block_ms=1)
    work = [s.frame for s in streamed if isinstance(s.frame, WorkDeltaFrame)]
    shown = [f.payload.tool_data["tool_name"] for f in work if isinstance(f.payload, ToolDataEvent)]
    task_reply = [reply for reply in await rig.of(Reply) if reply.narrates == ("t1",)]
    # Thinking is recorded as one block, ended by the next card.
    assert [(f.task_id, f.index) for f in work] == [("t1", index) for index in range(5)]
    assert shown == ["search_flights", "flight_list", "price_chart", "booking"]
    # The cards stay with the work; the reply narrating it carries only its own words.
    assert [(r.text, r.tool_data) for r in task_reply] == [("3 flights found", ())]
    assert [f.tool_data for f in await rig.of(WorkFinished)] == [cards]


def _tool_call(call_id: str, name: str, subagent_id: str | None = None) -> dict[str, object]:
    call = {
        "tool_name": name,
        "tool_category": "search",
        "message": name,
        "show_category": True,
        "tool_call_id": call_id,
        "inputs": {},
        "icon_url": None,
        "integration_name": None,
    }
    card: dict[str, object] = {
        "tool_name": "tool_calls_data",
        "tool_category": "search",
        "data": call,
    }
    return {"tool_data": card if subagent_id is None else {**card, "subagent_id": subagent_id}}


@dataclass
class _Screen:
    """A client's screen built only from the stream: the items it was patched to, and each reply's live bubbles."""

    items: list[ScreenItem]
    bubbles: dict[str, list[str]] = field(default_factory=dict)
    running: dict[str, WorkItem] = field(default_factory=dict)

    def take(self, frame: object) -> None:
        match frame:
            case ScreenInsertFrame(item=item):
                later = [at for at, held in enumerate(self.items) if held.seq > item.seq]
                self.items.insert(later[0] if later else len(self.items), item)
                self._note(item)
            case ScreenUpdateFrame(item=item):
                self.items = [item if held.id == item.id else held for held in self.items]
                self._note(item)
            case ReplyDeltaFrame(reply_id=str(reply_id), payload=BubbleTextDelta() as delta):
                shown = self.bubbles.setdefault(reply_id, [])
                if delta.bubble == len(shown):
                    shown.append("")
                shown[delta.bubble] += delta.text
            case _:
                pass

    def _note(self, item: ScreenItem) -> None:
        if isinstance(item, WorkItem) and item.status is WorkStatus.RUNNING:
            self.running[item.task_id] = item


async def _until_quiet(frames: AsyncIterator[object | None], screen: _Screen) -> None:
    while (frame := await anext(frames)) is not None:
        screen.take(frame)


@pytest.mark.service
async def test_a_multi_bubble_reply_with_work_shows_live_exactly_what_a_reload_shows(
    rig_for: RigFactory,
) -> None:
    model = gated(
        f"on it{NEW_MESSAGE_BREAKER}checking flights",
        f"3 flights found{NEW_MESSAGE_BREAKER}the cheapest is $90",
    )
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    with patch.object(event_stream, "read_frames", partial(read_frames, block_ms=1)):
        frames = event_stream.follow_screen(rig.ports.log, rig.conversation_id, rig.user_id)
        opened = await anext(frames)
        assert isinstance(opened, ScreenFrame)
        screen = _Screen(items=list(opened.items))
        await _until_quiet(frames, screen)
        await rig.send("m1", "find me flights")
        await rig.settle()
        deltas = WorkDeltas(rig.conversation_id, "t1")
        deltas({"reasoning": {"content": "comparing "}})
        deltas({"reasoning": {"content": "airlines"}})
        deltas(_tool_call("c1", "search_flights"))
        started = {"subagent_id": "s1", "subagent_name": "Prices", "agent_type": "spawned"}
        deltas({"subagent_start": {**started, "started_at": "2026-11-13T00:00:00+00:00"}})
        deltas(_tool_call("c2", "price_lookup", subagent_id="s1"))
        deltas({"tool_output": {"tool_call_id": "c2", "output": "$90", "subagent_id": "s1"}})
        deltas({"subagent_end": {"subagent_id": "s1", "duration_ms": 5}})
        deltas({"tool_data": _card("flight_list")})
        await deltas.drain()
        await _until_quiet(frames, screen)
        cards = fold_cards(await work_payloads(rig.conversation_id, "t1")).tool_data
        report = WorkReport(f"3 flights found{NEW_MESSAGE_BREAKER}the cheapest is $90", cards)
        await record_work_finished(rig.conversation_id, rig.user_id, "t1", WorkOutcome.DONE, report)
        await rig.settle()
        await _until_quiet(frames, screen)
        await frames.aclose()
    reloaded = project_screen(rig.conversation_id, await rig.entries(), FILE_LINKS)
    replies = [item for item in reloaded if isinstance(item, ReplyItem)]
    work = next(item for item in reloaded if isinstance(item, WorkItem))
    assert screen.items == reloaded
    assert [r.bubbles for r in replies] == [
        ("on it", "checking flights"),
        ("3 flights found", "the cheapest is $90"),
    ]
    assert [tuple(screen.bubbles[r.id]) for r in replies] == [r.bubbles for r in replies]
    assert screen.running["t1"].timeline == work.timeline
    assert [(step.kind, step.key) for step in work.timeline.steps] == [
        (TimelineStepKind.TOOL, "head#0"),
        (TimelineStepKind.TOOL, "tc-c1"),
        (TimelineStepKind.SUBAGENT, "sa-s1"),
    ]
    assert [card.key for card in work.timeline.cards] == ["flight_list-2026-11-13T00:00:00+00:00"]


@pytest.mark.service
async def test_an_image_the_work_generated_stays_on_its_work_and_survives_a_reload(
    rig_for: RigFactory,
) -> None:
    """Regression: a generated image showed live and was gone on reload; no log entry carried it."""
    model = gated("drawing it", "Here is your fox")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "draw me a fox")
    await rig.settle()
    image = ImageData(
        url="https://img.example/fox.png", prompt="a fox", improved_prompt="a red fox"
    )
    await record_work_finished(
        rig.conversation_id,
        rig.user_id,
        "t1",
        WorkOutcome.DONE,
        WorkReport("drew a red fox", image=image),
    )
    await rig.settle()
    [task_reply] = [reply for reply in await rig.of(Reply) if reply.narrates == ("t1",)]
    reloaded = await conversation_repository.get(rig.conversation_id, user_id=rig.user_id)
    assert reloaded is not None
    assert task_reply.text == "Here is your fox"
    assert [
        item.image
        for item in shown_items(rig.conversation_id, reloaded)
        if isinstance(item, WorkItem)
    ] == [image]


@pytest.mark.service
async def test_an_approved_action_that_failed_still_says_so_on_its_card_after_a_reload(
    rig_for: RigFactory,
) -> None:
    """Regression: after a reload an approval card said only "Approved"; the action's result was never logged."""
    model = gated("on it", "The email did not go through")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "send the invoice")
    await rig.settle()
    approval_id = await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=rig.conversation_id,
            user_id=rig.user_id,
            fingerprint=f"fp-{uuid4().hex}",
            tool_name="GMAIL_SEND_EMAIL",
            summary="Send the invoice",
            owner_agent="gmail_agent",
            task_id="t1",
        ),
        new_approval_id(),
    )
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id=f"approval:{approval_id}",
            task_id="t1",
            approval_id=approval_id,
            description=described("Send the invoice"),
            expires_at=None,
        ),
    )
    failed = MagicMock(ok=False, output=None, error=None)
    with (
        patch.object(ledger_decide, "_deliver_ticket", AsyncMock()),
        patch.object(ledger_decide, "_wake_agent", AsyncMock()),
        patch.object(ledger_decide, "resume_owner_after_approval", AsyncMock()),
        patch.object(ledger_decide, "dispatch_tool", AsyncMock(return_value=failed)),
        patch.object(ledger_decide, "dispatch_config_for", return_value={}),
    ):
        await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="approve", via="card"
        )
        await ledger_decide.redeem_approved(
            approval_id,
            user_id=rig.user_id,
            conversation_id=rig.conversation_id,
            caller="gmail_agent",
            run_config={},
        )
    await record_work_finished(
        rig.conversation_id, rig.user_id, "t1", WorkOutcome.FAILED, WorkReport("the send failed")
    )
    await rig.settle()
    [work] = [
        item
        for item in project_screen(rig.conversation_id, await rig.entries(), FILE_LINKS)
        if isinstance(item, WorkItem)
    ]
    [card] = work.approvals
    assert (card.tool_name, card.data.approval_id) == (APPROVAL_REQUEST_TOOL_NAME, approval_id)
    assert (card.data.outcome, card.data.action) == (ApprovalOutcome.APPROVED, ActionResult.FAILED)


@pytest.mark.service
async def test_an_agent_withdrawing_its_approval_reaches_the_log_and_every_device(
    rig_for: RigFactory,
) -> None:
    """Regression: a revoke settled only the ledger row, so another device's card stayed open."""
    model = gated("on it")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "send the invoice")
    await rig.settle()
    approval_id = await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=rig.conversation_id,
            user_id=rig.user_id,
            fingerprint=f"fp-{uuid4().hex}",
            tool_name="GMAIL_SEND_EMAIL",
            summary="Send the invoice",
            owner_agent="gmail_agent",
            task_id="t1",
        ),
        new_approval_id(),
    )
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id=f"approval:{approval_id}",
            task_id="t1",
            approval_id=approval_id,
            description=described("Send it"),
            expires_at=None,
        ),
    )

    await ledger_decide.revoke_ticket(
        approval_id,
        user_id=rig.user_id,
        conversation_id=rig.conversation_id,
        caller="gmail_agent",
    )

    logged = [(d.approval_id, d.outcome, d.decider) for d in await rig.of(ApprovalDecided)]
    assert logged == [(approval_id, ApprovalOutcome.WITHDRAWN, None)]
    streamed = [
        (f.frame.entry.approval_id, f.frame.entry.outcome)
        for f in await read_frames(rig.conversation_id, "0", block_ms=1)
        if isinstance(f.frame, EntryFrame) and isinstance(f.frame.entry, ApprovalDecided)
    ]
    assert streamed == [(approval_id, ApprovalOutcome.WITHDRAWN)]
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert [w.pending_approvals for w in state.work] == [()]


@pytest.mark.service
async def test_a_messages_attached_files_are_listed_to_the_model(rig_for: RigFactory) -> None:
    model = gated("that invoice is due Friday")
    rig = await rig_for(model)
    await file_repository.create(
        FileDocument(
            file_id="f-1",
            user_id=rig.user_id,
            conversation_id=rig.conversation_id,
            filename="invoice-march.pdf",
            type="application/pdf",
            size=10,
            url="https://files.example/f-1",
            description="An invoice for March, due Friday",
            created_at=_now(),
        )
    )
    message = UserMessage(
        id="m1", text="when is this due?", surface=ConversationSource.WEB, file_ids=("f-1",)
    )
    await accept(rig.ports, rig.conversation_id, rig.user_id, message)
    await rig.settle()
    said = [text for text in humans(model.prompts[0]) if "when is this due?" in text]
    assert len(said) == 1
    assert "invoice-march.pdf" in said[0]
    assert "An invoice for March, due Friday" in said[0]


@pytest.mark.service
async def test_work_handed_to_running_work_is_logged_and_stopped_with_it(
    rig_for: RigFactory,
) -> None:
    model = gated("on it", "added that too")
    rig = await rig_for(model)
    joined: list[bool] = []

    async def hand_over() -> None:
        step = rig.step()
        joined.append(
            await record_work_started(step, rig.conversation_id, rig.user_id, "t2", joins="t1")
        )

    _during(model, 0, lambda: rig.start_work("t1"))
    _during(model, 1, hand_over)
    await rig.send("m1", "find me flights")
    await rig.settle()
    await rig.send("m2", "and a hotel")
    await rig.settle()
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    started = await rig.of(WorkStarted)
    await record_user_stop(rig.conversation_id, rig.user_id, "s1")
    await rig.settle()
    assert joined == [True]
    assert [(w.task_id, w.joins) for w in started] == [("t1", None), ("t2", "t1")]
    assert [(w.task_id, w.answers, w.joined) for w in state.work] == [("t1", ("m1", "m2"), ("t2",))]
    assert rig.effects.cancelled == [("t1", "t2")]


@pytest.mark.service
async def test_a_ledger_approval_is_held_by_the_logged_work_its_run_belongs_to(
    rig_for: RigFactory, real_redis: Redis
) -> None:
    """Regression: a background subagent's approval was held by the executor's task, or by no work."""
    model = gated("on it")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "send the invoice")
    await rig.settle()
    with pytest.raises(LookupError):
        await work_of_run(rig.conversation_id, rig.user_id, "stream-1")
    await real_redis.set(f"{EXECUTOR_BUSY_PREFIX}{rig.conversation_id}", "stream-1:t1")
    held_by = await work_of_run(rig.conversation_id, rig.user_id, "stream-1")
    assert await record_work_carried(rig.conversation_id, rig.user_id, "bg-1", detached=True)
    detached = await work_of_run(rig.conversation_id, rig.user_id, "bg-1")
    await real_redis.set(f"{EXECUTOR_BUSY_PREFIX}{rig.conversation_id}", "stream-2:t-legacy")
    with pytest.raises(LookupError):
        await work_of_run(rig.conversation_id, rig.user_id, "stream-2")
    assert (held_by, detached) == ("t1", "bg-1")


@pytest.mark.service
async def test_a_pinned_tool_and_a_replied_to_message_reframe_the_turn_as_a_chat_send_did(
    rig_for: RigFactory,
) -> None:
    model = gated("drafting it now")
    rig = await rig_for(model)
    await send_message(
        rig.conversation_id,
        AuthenticatedUser(user_id=rig.user_id),
        SendMessageRequest(
            message_id="m1",
            text="reply to this one",
            selected_tool="gmail",
            tool_category="email",
            reply_to_message=ReplyToMessageData(
                id="old-b", content="Sam asked about Friday", role="assistant"
            ),
        ),
        ConversationSource.WEB,
    )
    await rig.settle()
    [said] = [text for text in humans(model.prompts[0]) if "reply to this one" in text]
    [message] = await rig.of(UserMessage)
    assert 'earlier message: "Sam asked about Friday"' in said
    assert "Gmail" in said
    assert (message.reply_to, message.selected_tool) == ("old-b", "gmail")


@pytest.mark.service
async def test_a_restarted_bot_finds_the_conversation_whose_work_is_still_running(
    rig_for: RigFactory, pg_engine: AsyncEngine
) -> None:
    model = gated("on it", "here are your flights")
    rig = await rig_for(model)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE conversations SET source = 'telegram' WHERE conversation_id = :c"),
            {"c": rig.conversation_id},
        )
    platform_user = f"tg-{uuid4().hex[:8]}"
    await bot_session_repository.claim_session(
        session_key=f"telegram:{platform_user}:{platform_user}",
        platform="telegram",
        platform_user_id=platform_user,
        channel_id=None,
        candidate_conversation_id=rig.conversation_id,
    )
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "find me flights")
    await rig.settle()
    [active] = [
        a
        for a in await list_active_bot_conversations("telegram")
        if a.conversation_id == rig.conversation_id
    ]
    await record_work_finished(
        rig.conversation_id, rig.user_id, "t1", WorkOutcome.DONE, WorkReport("3 flights")
    )
    await rig.settle()
    after = await rig.ports.log.read_after(rig.conversation_id, rig.user_id, active.after_seq)
    assert (active.platform_user_id, active.is_dm) == (platform_user, True)
    assert [type(e.entry).__name__ for e in after if not isinstance(e.entry, WorkStarted)][:2] == [
        "WorkFinished",
        "Reply",
    ]
    assert all(
        a.conversation_id != rig.conversation_id
        for a in await list_active_bot_conversations("telegram")
    )


@pytest.mark.service
async def test_the_production_turn_builder_frames_the_message_with_prompt_context_and_clock(
    rig_for: RigFactory,
) -> None:
    model = gated("it is noon")
    rig = await rig_for(model, build_turn=build_comms_turn)
    await rig.send("m1", "what time is it?")
    await rig.settle()
    prompt = model.prompts[0]
    system = "\n".join(str(m.content) for m in prompt if isinstance(m, SystemMessage))
    shown = humans(prompt)
    asked = shown.index("what time is it?")
    assert "Tasks in flight" in system
    assert PromptSlot.DYNAMIC_STABLE in {slot_of(m) for m in prompt}
    assert any(m.additional_kwargs.get(TIME_CONTEXT_MARKER) for m in prompt[asked + 1 :])
    assert shown.count("what time is it?") == 1
    assert [reply.text for reply in await rig.of(Reply)] == ["it is noon"]


@pytest.mark.service
async def test_a_comms_run_on_the_step_emits_run_started_once_attributed_to_the_message_it_answers(
    rig_for: RigFactory,
) -> None:
    model = gated("it is noon")
    rig = await rig_for(model, build_turn=build_comms_turn)
    runs: list[tuple[str, Attribution]] = []

    def record(_user: object, event: ServerEvent, **_kwargs: object) -> None:
        if event.event.startswith("agent:run"):
            runs.append((event.event, current_analytics_context().attribution))

    # The kick inherits the sender's context; the run must be attributed to the message instead.
    with (
        patch.object(analytics_service, "capture", side_effect=record),
        analytics_context(worker_context(Trigger.SCHEDULE)),
    ):
        await rig.send("m1", "what time is it?")
        await rig.settle()
    by_user_on_web = Attribution(
        actor=Actor.AGENT, trigger=Trigger.INTERACTIVE, surface=EntrySurface.WEB
    )
    assert runs == [
        ("agent:run_started", by_user_on_web),
        ("agent:run_completed", by_user_on_web),
    ]


@pytest.mark.service
async def test_a_handoff_decided_by_its_button_continues_the_conversation(
    rig_for: RigFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = gated("Signing in now", "Continuing, and skipping the upvote")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "log in and upvote the post")
    await rig.settle()
    host = BrowserHostSession(
        session_id="sess-1",
        cdp_url="ws://host/cdp/sess-1",
        host_url="http://host",
        engine=BrowserEngine.CHROMIUM,
        live_ws=None,
        start_domain="news.test",
    )
    waiting = BrowserRecord(
        user_id=rig.user_id,
        host=host,
        task="Log in and upvote",
        source=None,
        opened_at=0.0,
        handoff=PendingHandoff(
            handoff_id="h1",
            category=SensitiveCategory.CREDENTIALS,
            mode=HandoffMode.TAKE_OVER,
            url="https://news.test/login",
        ),
    )
    await save_record(rig.conversation_id, waiting)
    # The settle's write holds the host context as long as the record lives; no host runs here.
    monkeypatch.setattr(host_client, "renew_session_lease", AsyncMock())
    decided = await decide_handoff_by_button(
        "h1", HandoffDecision.CONTINUE, rig.user_id, "skip the upvote"
    )
    await rig.settle()
    assert decided is HandoffStatus.COMPLETED
    said = [m.text for m in await rig.of(UserMessage)]
    assert said[-1] == "[From the browser handoff card] continue: skip the upvote"
    assert [r.text for r in await rig.of(Reply)][-1] == "Continuing, and skipping the upvote"
    assert humans(model.prompts[1]).count(said[-1]) == 1


# ---- work started outside a step ----


@dataclass
class _Spawned:
    """The carry runs deliver_to_executor started, finished as their executor would when told to."""

    rig: Rig
    finish_with: str | None = None
    task_ids: list[str] = field(default_factory=list)
    finishing: list[asyncio.Task[None]] = field(default_factory=list)

    def spawn(self, prepared: PreparedQueuedTask, conversation_id: str) -> None:
        task_id = prepared.run.task_id
        assert task_id is not None
        self.task_ids.append(task_id)
        if self.finish_with is not None:
            finished = record_work_finished(
                conversation_id,
                self.rig.user_id,
                task_id,
                WorkOutcome.DONE,
                WorkReport(self.finish_with),
            )
            self.finishing.append(asyncio.ensure_future(finished))


async def _approve_after_the_turn(rig: Rig, spawned: _Spawned) -> int:
    """Decide a ledger approval once its turn is over, as decide_ledger does; return the decision's seq."""
    await record_approval_decided(
        rig.conversation_id, rig.user_id, "a1", ApprovalOutcome.APPROVED, ApprovalDecider.USER
    )
    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        await deliver_to_executor(
            rig.conversation_id,
            AuthenticatedUser(user_id=rig.user_id),
            "APPROVAL_READY a1: the user approved Send the invoice",
        )
    decided = await rig.entries()
    return next(e.seq for e in decided if isinstance(e.entry, ApprovalDecided))


@pytest.mark.service
async def test_an_approval_decided_after_its_turn_ended_runs_its_work_under_the_step(
    rig_for: RigFactory,
) -> None:
    model = gated("I need your approval to send it", "Sent the invoice to Acme")
    rig = await rig_for(model)
    await rig.send("m1", "send the invoice")
    await rig.settle()
    spawned = _Spawned(rig, finish_with="invoice sent")
    decided_seq = await _approve_after_the_turn(rig, spawned)
    await asyncio.gather(*spawned.finishing)
    await rig.settle()
    [task_id] = spawned.task_ids
    [started] = [w for w in await rig.of(WorkStarted) if w.task_id == task_id]
    assert started.cause_through == decided_seq
    replies = await rig.of(Reply)
    [narrator] = [s.reply_id for s in await rig.of(ReplySettled) if task_id in s.narrates]
    assert [(r.reply_id, r.text) for r in replies][-1] == (narrator, "Sent the invoice to Acme")
    assert any("invoice sent" in text for text in humans(model.prompts[1]))
    # What a client (web or a bot) follows: the task's reply is entered once, never twice.
    frames = await read_frames(rig.conversation_id, "0", block_ms=1)
    opened = [
        f.frame.entry.reply_id
        for f in frames
        if isinstance(f.frame, EntryFrame) and isinstance(f.frame.entry, Reply)
    ]
    assert opened.count(narrator) == 1


@pytest.mark.service
async def test_a_stop_cancels_the_work_an_approval_started_after_its_turn(
    rig_for: RigFactory,
) -> None:
    model = gated("I need your approval to send it")
    rig = await rig_for(model)
    await rig.send("m1", "send the invoice")
    await rig.settle()
    spawned = _Spawned(rig)
    await _approve_after_the_turn(rig, spawned)
    working = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    await record_user_stop(rig.conversation_id, rig.user_id, "s1")
    await rig.settle()
    stopped = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert working.display is DisplayState.WORKING
    assert rig.effects.cancelled == [tuple(spawned.task_ids)]
    assert stopped.work == ()
    assert len(await rig.of(Reply)) == 1


@pytest.mark.service
async def test_a_stop_after_a_yes_the_running_work_never_read_starts_no_run(
    rig_for: RigFactory, real_redis: Redis, pg_engine: AsyncEngine
) -> None:
    """Regression for the s11 stop scenario: the yes left its ticket for the live run, and the stopped run's end started a run that redid the form."""
    model = gated("I need your approval to send it")
    rig = await rig_for(model)
    approval_id = await _asking_on_a_ledger_approval(rig, model)
    await real_redis.set(f"{EXECUTOR_BUSY_PREFIX}{rig.conversation_id}", "stream-1:t1")
    spawned = _Spawned(rig)
    stopped_run = ExecutorRun(
        stream_id="stream-1",
        conversation_id=rig.conversation_id,
        user=AuthenticatedUser(user_id=rig.user_id),
        kind=RunKind.QUEUED,
        task_id="t1",
        user_message_id=None,
    )

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="approve", via="card"
        )
        await press_stop(rig.conversation_id, rig.user_id)
        # The cut run's end hands on whatever its inbox still holds.
        await executor_runner._carry_pending_into_new_run(stopped_run, None)
    await rig.settle()

    assert spawned.task_ids == []
    assert [w.task_id for w in await rig.of(WorkStarted)] == ["t1"]
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM approval_ledger WHERE conversation_id = :conversation_id"),
            {"conversation_id": rig.conversation_id},
        )


# ---- tracked todo runs on the step ----


def _todo_doc(user_id: str, *, thread: bool = False) -> TodoDocument:
    ref = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="thread_1") if thread else None
    return TodoDocument.model_validate(
        {
            "id": stable_object_id("todo_acme"),
            "user_id": user_id,
            "title": "Watch the Acme thread",
            "external_ref": ref,
        }
    )


def _fake_executor(
    report: str, *, nothing_for_user: bool = False
) -> Callable[..., Awaitable[None]]:
    """Do what the executor's finalize does for a run on the log: log how its work ended."""

    async def run(run: ExecutorRun, task: str, configurable: AgentConfigurable) -> None:
        assert run.task_id is not None
        await record_work_finished(
            run.conversation_id,
            run.user.user_id,
            run.task_id,
            WorkOutcome.DONE,
            WorkReport(report, nothing_for_user=nothing_for_user),
        )

    return run


@dataclass
class _TodoDelivery:
    """The todo store and the chat-app send a finished todo run reaches, recorded."""

    sent: AsyncMock
    finished: AsyncMock


def _sent_on_telegram(request: NotificationRequest, channel: ChatChannel) -> Notified:
    delivered = NotificationStatus.DELIVERED
    record = NotificationRecord(
        id=request.id,
        user_id=request.user_id,
        status=delivered,
        created_at=request.created_at,
        channels=[
            ChannelDeliveryStatus(channel_type=NotificationChannel.TELEGRAM, status=delivered)
        ],
        original_request=request,
    )
    return Notified(record=record, target=channel)


@asynccontextmanager
async def _todo_rig(
    rig_for: RigFactory,
    model: GatedModel,
    todo: TodoDocument,
    executor: Callable[..., Awaitable[object]],
) -> AsyncGenerator[tuple[Rig, _TodoDelivery]]:
    rig = await rig_for(model, build_turn=build_comms_turn)
    repo = MagicMock()
    repo.get_by_id = AsyncMock(return_value=todo.model_copy(update={"user_id": rig.user_id}))
    channel = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg_1")
    delivery = _TodoDelivery(
        sent=AsyncMock(side_effect=lambda request: _sent_on_telegram(request, channel)),
        finished=AsyncMock(),
    )
    with (
        patch.object(todo_run, "run_executor_background", executor),
        patch.object(todo_run_delivery, "todo_repository", repo),
        patch.object(notification_service, "notify", delivery.sent),
        patch.object(todo_run_delivery, "record_run_finished", delivery.finished),
    ):
        yield rig, delivery


def _todo_request(rig: Rig, todo: TodoDocument) -> TodoRunRequest:
    return TodoRunRequest(
        user=AuthenticatedUser(user_id=rig.user_id),
        todo_run=TodoRun(
            todo_id=todo.id,
            run_id="run_acme",
            title=todo.title,
            trigger_type=TriggerType.TODO_TRIGGER,
            runs_once=False,
            wake=TodoRunWake(
                kind=TodoWakeKind.TRIGGER, trigger_names=["gmail"], approval_summary=None
            ),
            attribution=worker_context(Trigger.INTEGRATION_TRIGGER).attribution,
        ),
        task="Check the Acme thread for a reply",
        conversation_id=rig.conversation_id,
        fresh_thread=False,
        their_words=TheirWords((f"Tracked todo: {todo.title}",)),
    )


@pytest.mark.service
async def test_a_todo_wake_gets_one_write_up_in_its_chat_and_that_write_up_is_what_is_sent(
    rig_for: RigFactory,
) -> None:
    model = gated("Acme accepted the quote and asked for the invoice")
    todo = _todo_doc("owner")
    executor = _fake_executor("Acme replied at 10:02: quote accepted, invoice requested")
    async with _todo_rig(rig_for, model, todo, executor) as (rig, delivery):
        await run_todo_on_executor(_todo_request(rig, todo))
        await rig.settle()
    [woke] = await rig.of(TodoWoke)
    [started] = await rig.of(WorkStarted)
    replies = await rig.of(Reply)
    assert woke.run.run_id == "run_acme"
    assert started.answers == (woke.id,)
    assert [r.text for r in replies] == ["Acme accepted the quote and asked for the invoice"]
    assert [s.narrates for s in await rig.of(ReplySettled)] == [(started.task_id,)]
    assert [answers for _o, answers in await rig.answered()] == [
        (f"work:{started.task_id}:finished", woke.id)
    ]
    assert any("tracked todo" in text for text in humans(model.prompts[0]))
    delivery.sent.assert_awaited_once()
    assert (
        last_await(delivery.sent).args[0].message
        == "Acme accepted the quote and asked for the invoice"
    )
    assert last_await(delivery.finished).args[2] == "run_acme"
    assert {"outcome=delivered", "platform=telegram"} <= set(
        last_await(delivery.finished).args[3].split()
    )
    # The todo's chat is reached from the todo: its write-up leaves no unread dot.
    assert await _unread(rig) is False


@pytest.mark.service
@pytest.mark.regression
async def test_a_thread_todos_raw_report_never_reaches_the_user(rig_for: RigFactory) -> None:
    """Regression, Dec 10: a Gmail thread todo's run report reached Telegram as written, ids and all."""
    report = (
        "Relevant event: duplicate github_pr_event payloads for PR 55, CI run 48468047788. "
        "No reply is needed on the Vercel alert threads."
    )
    model = gated("The Vercel build on PR 55 is still running; lint and types passed")
    todo = _todo_doc("owner", thread=True)
    async with _todo_rig(rig_for, model, todo, _fake_executor(report)) as (rig, delivery):
        await run_todo_on_executor(_todo_request(rig, todo))
        await rig.settle()
    delivery.sent.assert_awaited_once()
    request = last_await(delivery.sent).args[0]
    assert request.message == "The Vercel build on PR 55 is still running; lint and types passed"
    assert report not in (request.message, request.content.body)


#: A run's lock from a worker that exited mid-run: old enough to judge, its liveness lapsed.
_DEAD_RUN_LOCK = build_lock_value("stream-dead", "t-dead")


async def _lock_left_by_a_run_that_died(conversation_id: str) -> None:
    await redis_cache.client.set(
        f"{EXECUTOR_BUSY_PREFIX}{conversation_id}",
        _DEAD_RUN_LOCK,
        ex=EXECUTOR_BUSY_TTL - EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS,
    )


@pytest.mark.service
@pytest.mark.regression
async def test_a_todo_run_takes_a_chat_whose_executor_died_with_its_worker(
    rig_for: RigFactory,
) -> None:
    """Regression: a deploy killed a todo run's executor, and its retry waited out the 30-minute lock."""
    model = gated("Acme accepted the quote")
    todo = _todo_doc("owner")
    async with _todo_rig(rig_for, model, todo, _fake_executor("quote accepted")) as (
        rig,
        delivery,
    ):
        await _lock_left_by_a_run_that_died(rig.conversation_id)
        await run_todo_on_executor(_todo_request(rig, todo))
        await rig.settle()
    [woke] = await rig.of(TodoWoke)
    assert woke.run.run_id == "run_acme"
    delivery.sent.assert_awaited_once()


@pytest.mark.service
async def test_a_todo_run_waits_for_a_chat_whose_executor_is_alive(
    rig_for: RigFactory,
) -> None:
    model = gated("unused")
    todo = _todo_doc("owner")
    async with _todo_rig(rig_for, model, todo, _fake_executor("unused")) as (rig, delivery):
        await _lock_left_by_a_run_that_died(rig.conversation_id)
        await hold_run_alive(rig.conversation_id, _DEAD_RUN_LOCK)
        with pytest.raises(ExecutorBusyError):
            await run_todo_on_executor(_todo_request(rig, todo))
    assert await rig.of(TodoWoke) == []
    delivery.sent.assert_not_awaited()
    assert await redis_cache.client.get(f"{EXECUTOR_BUSY_PREFIX}{rig.conversation_id}") == (
        _DEAD_RUN_LOCK
    )


@pytest.mark.service
@pytest.mark.regression
async def test_a_cancelled_todo_job_stops_its_run_and_its_retry_takes_the_chat_at_once(
    rig_for: RigFactory,
) -> None:
    """Regression: a deploy cancelled the todo job, its shielded run kept the chat, and the retry waited 30 minutes."""
    model = gated("Acme accepted the quote")
    todo = _todo_doc("owner")
    mid_run = asyncio.Event()

    async def a_long_executor_call(*_: object) -> None:
        mid_run.set()
        await asyncio.Event().wait()

    async with _todo_rig(rig_for, model, todo, executor_runner.run_executor_background) as (
        rig,
        delivery,
    ):
        with patch.object(executor_runner, "_execute_executor", a_long_executor_call):
            job = asyncio.create_task(run_todo_on_executor(_todo_request(rig, todo)))
            await asyncio.wait_for(mid_run.wait(), 5)
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job
        assert await redis_cache.client.get(f"{EXECUTOR_BUSY_PREFIX}{rig.conversation_id}") is None
        [stopped] = await rig.of(WorkFinished)
        assert (stopped.outcome, stopped.report) == (
            WorkOutcome.CANCELLED,
            conversation_constants.WORK_INTERRUPTED_REPORT,
        )
        with patch.object(todo_run, "run_executor_background", _fake_executor("quote accepted")):
            await run_todo_on_executor(_todo_request(rig, todo))
        await rig.settle()
    delivery.sent.assert_awaited_once()


@pytest.mark.service
async def test_a_todo_run_that_found_nothing_for_the_user_settles_silent_and_sends_nothing(
    rig_for: RigFactory,
) -> None:
    model = gated()
    todo = _todo_doc("owner", thread=True)
    executor = _fake_executor("No new mail on the thread", nothing_for_user=True)
    async with _todo_rig(rig_for, model, todo, executor) as (rig, delivery):
        await run_todo_on_executor(_todo_request(rig, todo))
        await rig.settle()
    [woke] = await rig.of(TodoWoke)
    assert model.prompts == []
    assert [(outcome, answers[-1]) for outcome, answers in await rig.answered()] == [
        (ReplyOutcome.SILENT, woke.id)
    ]
    assert [(r.text, r.tool_data) for r in await rig.of(Reply)] == [("", ())]
    delivery.sent.assert_not_awaited()
    assert last_await(delivery.finished).args[3].startswith("outcome=nothing_to_report ")


@pytest.mark.service
@pytest.mark.usefixtures("tool_registry")
async def test_a_playbook_replay_is_logged_work_whose_finish_carries_its_cards(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated())
    workflow = _workflow(rig.user_id)
    await _the_run_that_wrote_the_playbook(rig, workflow)
    replay = _GatedReplay()
    replay.release.set()
    with _replay_seams(rig, replay):
        conversation_id, result = await execute_workflow_as_playbook(
            workflow,
            AuthenticatedUser(user_id=rig.user_id),
            {},
            _playbook(rig.user_id),
            execution_id="exec_replay",
        )
        await log_playbook_run(conversation_id, rig.user_id, workflow, result.text)
    [started] = await rig.of(WorkStarted)
    [finished] = await rig.of(WorkFinished)
    notice = (await rig.of(Notice))[-1]
    assert (started.detached, started.exclusive) == (True, True)
    assert (finished.task_id, finished.outcome) == (started.task_id, WorkOutcome.DONE)
    assert [card["data"]["tool_name"] for card in finished.tool_data] == [
        "run_playbook",
        "GMAIL_FETCH_EMAILS",
        "GMAIL_SEND_EMAIL",
    ]
    assert (notice.text, notice.tool_data) == ("Two sent", ())
    assert (await rig.ports.log.state(rig.conversation_id, rig.user_id)).work == ()
    assert running_steps() == ()


@pytest.mark.regression
@pytest.mark.service
@pytest.mark.usefixtures("tool_registry")
async def test_a_playbook_replay_leads_with_the_workflow_card_an_agent_run_shows(
    rig_for: RigFactory,
) -> None:
    """The replay's fire is the card above its work, and a card nobody answers: no step runs for it."""
    model = gated()
    rig = await rig_for(model)
    workflow = _workflow(rig.user_id)
    replay = _GatedReplay()
    replay.release.set()
    with _replay_seams(rig, replay):
        await execute_workflow_as_playbook(
            workflow,
            AuthenticatedUser(user_id=rig.user_id),
            {},
            _playbook(rig.user_id),
            execution_id="exec_replay",
        )
    await rig.settle()

    screen = project_screen(rig.conversation_id, await rig.entries(), FILE_LINKS)
    [card] = [item for item in screen if isinstance(item, WorkflowFiredItem)]
    [work] = [item for item in screen if isinstance(item, WorkItem)]
    assert card.workflow == build_selected_workflow_data(workflow)
    assert card.seq < work.seq
    assert model.prompts == []


@pytest.mark.service
@pytest.mark.usefixtures("tool_registry")
async def test_a_replay_holds_its_conversation_against_fires_and_a_stop_cancels_it(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated())
    workflow = _workflow(rig.user_id)
    await _the_run_that_wrote_the_playbook(rig, workflow)
    replay = _GatedReplay()
    with _replay_seams(rig, replay):
        running = asyncio.create_task(
            execute_workflow_as_playbook(
                workflow,
                AuthenticatedUser(user_id=rig.user_id),
                {},
                _playbook(rig.user_id),
                execution_id="exec_replay",
            )
        )
        await replay.entered.wait()
        [live] = (await rig.ports.log.state(rig.conversation_id, rig.user_id)).work
        with pytest.raises(WorkflowFireOverlapped, match=live.task_id):
            await _admit_fire_to_conversation(workflow, workflow.id)
        with pytest.raises(EntryRejected):
            await accept(
                rig.ports,
                rig.conversation_id,
                rig.user_id,
                WorkflowFired(id="workflow:exec_x", run=workflow_run("exec_x")),
            )
        cancelled = await record_user_stop(rig.conversation_id, rig.user_id, "stop-replay")
        replay.release.set()
        _conversation_id, result = await running
    assert cancelled.replay_ids == [live.task_id]
    assert (result.stopped, replay.called) == (True, ["GMAIL_FETCH_EMAILS"])
    [finished] = await rig.of(WorkFinished)
    assert (finished.task_id, finished.outcome) == (live.task_id, WorkOutcome.CANCELLED)
    assert [card["data"]["tool_name"] for card in finished.tool_data] == [
        "run_playbook",
        "GMAIL_FETCH_EMAILS",
    ]
    # Only the replay's own fire: the one refused beside it was never logged.
    assert [fire.id for fire in await rig.of(WorkflowFired)] == ["workflow:exec_replay:replay"]


@dataclass
class _GatedReplay:
    """Each replayed call waits on release, answering as the tool would; entered is set by the first."""

    entered: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    called: list[str] = field(default_factory=list)

    async def call(self, call: ScriptedCall, run: object, space: object) -> ToolMessage:
        self.called.append(call.name)
        self.entered.set()
        await self.release.wait()
        return ToolMessage(content='{"sent": 2}', tool_call_id=f"call_{len(self.called)}")


def _playbook(user_id: str) -> PlaybookDocument:
    now = datetime.now(UTC)
    return PlaybookDocument(
        playbook_id="pb-1",
        workflow_id="wf-1",
        user_id=user_id,
        workflow_hash="h",
        description="Fetch unread mail and send a digest",
        steps=[
            ToolStep(id="fetch", tool="GMAIL_FETCH_EMAILS", args={}),
            ToolStep(id="send", tool="GMAIL_SEND_EMAIL", args={}),
        ],
        created_at=now,
        updated_at=now,
    )


async def _the_run_that_wrote_the_playbook(rig: Rig, workflow: Workflow) -> None:
    """Log the earlier agent run's delivery: a playbook is only ever written by a run in this conversation."""
    await log_playbook_run(rig.conversation_id, rig.user_id, workflow, "Last run: 1 sent")


@contextmanager
def _replay_seams(rig: Rig, replay: _GatedReplay) -> Generator[None]:
    """Replay against the rig's conversation; the tools answer through replay, the narration says Two sent."""
    with (
        patch.object(
            conversation_repository,
            "find_workflow_conversation_id",
            AsyncMock(return_value=rig.conversation_id),
        ),
        patch.object(playbook_runner, "_replay_call", replay.call),
        patch.object(playbook_runner, "tool_space_denial", MagicMock(return_value=None)),
        patch.object(
            playbook_runner,
            "ainvoke_structured",
            AsyncMock(return_value=PlaybookNarration(result="Two sent", outcome="ok")),
        ),
    ):
        yield


# ---- workflow fires on the step ----

_CALL = RecordedCall(tool_name="GMAIL_FETCH_EMAILS", args={"max_results": 3})


@dataclass
class _Turns:
    """Every production turn the step built, with the attempt it was built for."""

    built: list[tuple[StepClaim, Batch, CommsTurn]] = field(default_factory=list)

    async def build(self, claim: StepClaim, batch: Batch) -> CommsTurn:
        turn = await build_comms_turn(claim, batch)
        self.built.append((claim, batch, turn))
        return turn

    def configurable(self, index: int) -> AgentConfigurable:
        return agent_configurable(self.built[index][2].config)


def _workflow(user_id: str) -> WorkflowDocument:
    return WorkflowDocument(
        id=f"wf_{uuid4().hex[:8]}",
        user_id=user_id,
        title="Morning inbox",
        description="Summarise my unread mail",
        prompt="Fetch unread mail and summarise it",
        steps=[WorkflowStep(id="s1", title="Fetch mail", description="Read unread mail")],
        trigger_config=TriggerConfig(type=TriggerType.SCHEDULE),
        delivery=WorkflowDelivery.NOW,
    )


def _hand_off_work(
    rig: Rig, turns: _Turns, execution_id: str, outcome: WorkOutcome
) -> Callable[[], Awaitable[object]]:
    """Do what call_executor and its executor do: start work, record its call, finish it."""

    async def work() -> None:
        claim, batch, _turn = turns.built[-1]
        assert await record_work_started(
            step_turn_ref(claim, batch),
            rig.conversation_id,
            rig.user_id,
            "t1",
        )
        await append_call(execution_id, _CALL)
        await record_work_finished(
            rig.conversation_id, rig.user_id, "t1", outcome, WorkReport("3 unread")
        )

    return work


def _freeze_past_the_claim(redis_url: str) -> None:
    """Hold this process, its event loop included, until the running step's claim has lapsed unrenewed."""
    with SyncRedis.from_url(redis_url) as client:
        [claim] = client.keys(f"{RUNNER_ALIVE_KEY_PREFIX}*")
        client.pexpire(claim, 50)
        while client.exists(claim):
            pass


@asynccontextmanager
async def _fire_rig(
    rig_for: RigFactory, model: GatedModel, turns: _Turns
) -> AsyncGenerator[tuple[Rig, AsyncMock]]:
    """Build a workflow conversation answered by model, with the chat-app delivery recorded."""
    rig = await rig_for(model, build_turn=turns.build)
    notified = AsyncMock()
    with (
        patch.object(
            conversation_repository,
            "find_workflow_conversation_id",
            AsyncMock(return_value=rig.conversation_id),
        ),
        patch.object(workflow_tasks, "_notify_run_finished", notified),
    ):
        yield rig, notified


@pytest.mark.service
async def test_a_fire_gets_one_reply_in_its_conversation_and_the_job_sees_success_with_the_trace(
    rig_for: RigFactory,
) -> None:
    model = gated("on it", "Three unread: rent, dentist, flights")
    turns = _Turns()
    async with _fire_rig(rig_for, model, turns) as (rig, notified):
        workflow = await workflow_repository.create(_workflow(rig.user_id))
        model._during[0] = _hand_off_work(rig, turns, "exec_a", WorkOutcome.DONE)
        conversation_id, trace = await execute_workflow_as_chat(
            workflow,
            AuthenticatedUser(user_id=rig.user_id),
            {"trigger_type": TriggerType.SCHEDULE.value},
            execution_id="exec_a",
        )
        await rig.settle()
    assert (conversation_id, trace) == (rig.conversation_id, [_CALL])
    assert [entry.run.execution_id for entry in await rig.of(WorkflowFired)] == ["exec_a"]
    assert [r.text for r in await rig.of(Reply)] == [
        "on it",
        "Three unread: rent, dentist, flights",
    ]
    assert [answers for _outcome, answers in await rig.answered()][-1][-1] == "workflow:exec_a"
    notified.assert_awaited_once()
    assert last_await(notified).args[3] == "Three unread: rent, dentist, flights"
    fired_turn = turns.configurable(0)
    assert fired_turn["stream_id"] == "exec_a"
    assert fired_turn["workflow_id"] == workflow.id
    assert fired_turn["execution_mode"] == "background"
    assert any(
        "Scheduled workflow: Morning inbox" in m
        for m in present(present(fired_turn)["user_messages"])
    )
    assert any("Fetch mail" in text for text in humans(model.prompts[0]))


@pytest.mark.service
async def test_a_run_whose_work_fails_reports_failure_and_delivers_nothing(
    rig_for: RigFactory,
) -> None:
    model = gated("on it", "That did not work")
    turns = _Turns()
    async with _fire_rig(rig_for, model, turns) as (rig, notified):
        model._during[0] = _hand_off_work(rig, turns, "exec_b", WorkOutcome.FAILED)
        with pytest.raises(WorkflowTurnFailed, match="work failed") as raised:
            await execute_workflow_as_chat(
                _workflow(rig.user_id),
                AuthenticatedUser(user_id=rig.user_id),
                {},
                execution_id="exec_b",
            )
        await rig.settle()
    assert raised.value.trace == [_CALL]
    assert raised.value.conversation_id == rig.conversation_id
    notified.assert_not_awaited()


@pytest.mark.service
async def test_a_fire_whose_step_froze_past_its_claim_is_still_answered(
    rig_for: RigFactory, redis_url: str
) -> None:
    model = gated("never shown", "on it", "Three unread: rent, dentist, flights", hold=[0])
    turns = _Turns()
    async with _fire_rig(rig_for, model, turns) as (rig, notified):
        model._during[1] = _hand_off_work(rig, turns, "exec_z", WorkOutcome.DONE)
        firing = asyncio.create_task(
            execute_workflow_as_chat(
                _workflow(rig.user_id),
                AuthenticatedUser(user_id=rig.user_id),
                {"trigger_type": TriggerType.SCHEDULE.value},
                execution_id="exec_z",
            )
        )
        async with asyncio.timeout(_SETTLE_SECONDS):
            await model.entered(0).wait()
        _freeze_past_the_claim(redis_url)
        async with asyncio.timeout(_SETTLE_SECONDS):
            await firing
        await rig.settle()
    assert [reply.text for reply in await rig.of(Reply)] == [
        "on it",
        "Three unread: rent, dentist, flights",
    ]
    notified.assert_awaited_once()


@pytest.mark.service
async def test_the_rig_never_answers_for_a_step_that_died_any_other_way(
    rig_for: RigFactory, real_redis: Redis
) -> None:
    """A real lost reply must fail its test at once; only a lapsed claim is swept."""
    model = gated("never shown", "swept", hold=[0])
    rig = await rig_for(model)
    await rig.send("m1", "what's on today?")
    async with asyncio.timeout(_SETTLE_SECONDS):
        await model.entered(0).wait()
    died = running_steps()
    for step in died:
        step.cancel()
    await asyncio.wait(died)
    # Nothing would refuse a sweep now, so one the rig ran would answer.
    for claim in await real_redis.keys(f"{RUNNER_ALIVE_KEY_PREFIX}*"):
        await real_redis.delete(claim)
    await rig.settle()
    assert await rig.of(Reply) == []
    assert len(model.prompts) == 1


@pytest.mark.service
@pytest.mark.usefixtures("tool_registry")
@pytest.mark.parametrize("for_messages", [[], [1]])
async def test_a_fire_hands_its_work_to_the_executor_through_call_executor(
    rig_for: RigFactory, for_messages: list[int]
) -> None:
    # A fire reaches the model with no [#n] handle, so there is no message for the hand-off to name.
    hand_off = AIMessage(
        content="",
        tool_calls=[graph_call("call_executor", {"task": "t", "for_messages": for_messages})],
    )
    model = gated(hand_off, "on it", "Three unread: rent, dentist, flights")
    turns = _Turns()
    async with _fire_rig(rig_for, model, turns) as (rig, notified):
        with patch.object(executor_tool, "run_executor_background", _fake_executor("3 unread")):
            await execute_workflow_as_chat(
                _workflow(rig.user_id),
                AuthenticatedUser(user_id=rig.user_id),
                {"trigger_type": TriggerType.SCHEDULE.value},
                execution_id="exec_h",
            )
            await rig.settle()
    [handed] = [m for m in model.prompts[1] if isinstance(m, ToolMessage)]
    assert (str(handed.content)[:22], handed.status) == ("Handed to the executor", "success")
    assert [work.answers for work in await rig.of(WorkStarted)] == [("workflow:exec_h",)]
    assert last_await(notified).args[3] == "Three unread: rent, dentist, flights"


@pytest.mark.service
@pytest.mark.regression
@pytest.mark.usefixtures("tool_registry")
async def test_one_message_is_one_request_in_the_ledger_through_the_reply_delivering_its_work(
    rig_for: RigFactory, llm_ledger: LedgerRecorder
) -> None:
    """Regression: 52 messages were booked as 103 requests, the delivering reply as one of its own."""
    hand_off = AIMessage(
        content="",
        tool_calls=[graph_call("call_executor", {"task": "t", "for_messages": [1]})],
    )
    model = gated(hand_off, "on it", "It is booked", model=_RecordedModel)
    rig = await rig_for(model, build_turn=build_comms_turn)
    finishes = _fake_executor("booked")

    async def executor(run: ExecutorRun, task: str, configurable: AgentConfigurable) -> None:
        with calling_with({"configurable": dict(configurable)}):
            async with recorded_call("gpt-6-luna", CallSubject("executor_agent", agent_step=True)):
                pass
        await finishes(run, task, configurable)

    with patch.object(executor_tool, "run_executor_background", executor):
        await rig.send("m1", "book it")
        await rig.settle()

    said = [reply.text for reply in await rig.of(Reply) if reply.text]
    assert said == ["on it", "It is booked"]
    rows = await llm_ledger.rows()
    agents = [row.agent_name for row in rows]
    assert agents.count("comms_agent") == 3
    assert agents.count("executor_agent") == 1
    assert {row.root_request_id for row in rows} == {f"{rig.conversation_id}:m1"}


@pytest.mark.service
async def test_a_second_fire_of_the_same_workflow_is_refused_while_the_first_is_answered(
    rig_for: RigFactory,
) -> None:
    model = gated("brief sent", hold=[0])
    turns = _Turns()
    async with _fire_rig(rig_for, model, turns) as (rig, _notified):
        workflow = _workflow(rig.user_id)
        first = asyncio.create_task(
            execute_workflow_as_chat(
                workflow,
                AuthenticatedUser(user_id=rig.user_id),
                {},
                execution_id="exec_c",
            )
        )
        await model.entered(0).wait()
        with pytest.raises(WorkflowFireOverlapped, match="an unanswered fire"):
            await _admit_fire_to_conversation(workflow, workflow.id)
        first.cancel()
        await asyncio.wait({first})
    assert len(await rig.of(WorkflowFired)) == 1


@pytest.mark.service
async def test_a_fire_during_a_users_chat_turn_is_answered_after_it_never_merged(
    rig_for: RigFactory,
) -> None:
    model = gated("it is noon", "brief sent")
    turns = _Turns()
    appended = asyncio.Event()

    async def accept_and_say(
        ports: RuntimePorts, conversation_id: str, user_id: str, entry: Entry
    ) -> Accepted:
        accepted = await accept(ports, conversation_id, user_id, entry)
        appended.set()
        return accepted

    async with _fire_rig(rig_for, model, turns) as (rig, _notified):
        workflow = _workflow(rig.user_id)
        fire_task: list[asyncio.Task[tuple[str, list[RecordedCall]]]] = []

        async def fire_mid_chat() -> None:
            fire = execute_workflow_as_chat(
                workflow,
                AuthenticatedUser(user_id=rig.user_id),
                {},
                execution_id="exec_d",
            )
            fire_task.append(asyncio.create_task(fire))
            await appended.wait()

        model._during[0] = fire_mid_chat
        with patch.object(conversation_service, "accept", accept_and_say):
            await rig.send("m1", "what time is it?")
            await model.entered(0).wait()
            await appended.wait()
            await fire_task[0]
        await rig.settle()
    batches = [[logged.entry.kind for logged in batch.waking] for _c, batch, _t in turns.built]
    assert batches == [["user_message"], ["workflow_fired"]]
    assert await rig.answered() == [
        (ReplyOutcome.ANSWERED, ("m1",)),
        (ReplyOutcome.ANSWERED, ("workflow:exec_d",)),
    ]
    assert "what time is it?" not in humans(model.prompts[1])[-3:]
    assert [m.id for m in await rig.of(UserMessage)] == ["m1"]


@pytest.mark.service
async def test_a_successful_fire_records_success_and_emits_workflow_executed_once(
    rig_for: RigFactory,
) -> None:
    model = gated("Your brief: all quiet")
    turns = _Turns()
    async with _fire_rig(rig_for, model, turns) as (rig, notified):
        workflow = _workflow(rig.user_id)
        fire = _Fire(
            workflow=workflow,
            workflow_id=workflow.id,
            context={},
            user=AuthenticatedUser(user_id=rig.user_id),
            execution_id="exec_e",
        )
        captured = AsyncMock()
        completed = AsyncMock()
        with (
            patch.object(workflow_tasks, "enforce_tiered_limit", AsyncMock()),
            patch.object(
                playbook_repository,
                "get_for_workflow",
                AsyncMock(return_value=None),
            ),
            patch.object(workflow_tasks, "complete_execution", completed),
            patch.object(workflow_tasks, "distrust_fresh_playbook", AsyncMock()),
            patch.object(workflow_tasks, "_rearm_quietly", AsyncMock()),
            patch.object(workflow_tasks, "capture", captured),
        ):
            await _run_and_record_success(fire, TriggerType.SCHEDULE.value, "exec_e")
        await rig.settle()
    executed = [
        c.args[1] for c in captured.call_args_list if isinstance(c.args[1], WorkflowExecuted)
    ]
    assert executed == [WorkflowExecuted(workflow_id=workflow.id, trigger_type="schedule")]
    assert last_await(completed).kwargs["status"] == "success"
    assert last_await(completed).kwargs["conversation_id"] == rig.conversation_id
    notified.assert_awaited_once()


def _turn_ends(calls: list[ServerEvent]) -> list[tuple[str, str]]:
    return [
        (event.event, event.stream_id)
        for event in calls
        if isinstance(event, ChatMessageCancelled | ChatMessageCompleted)
    ]


@pytest.mark.service
async def test_a_stop_before_any_reply_is_shown_counts_the_message_cancelled_once(
    rig_for: RigFactory,
) -> None:
    model = gated("never shown", hold=(0,))
    rig = await rig_for(model)
    captured: list[ServerEvent] = []

    def record(_user: object, event: ServerEvent, *_args: object, **_kwargs: object) -> None:
        captured.append(event)

    with patch.object(composition, "capture", side_effect=record):
        await rig.send("m1", "find me flights")
        await model.entered(0).wait()
        await record_user_stop(rig.conversation_id, rig.user_id, "s1")
        await record_user_stop(rig.conversation_id, rig.user_id, "s2")
        await rig.settle()

    assert await rig.of(Reply) == []
    assert _turn_ends(captured) == [("chat:message_cancelled", "m1")]


@pytest.mark.service
async def test_a_stop_after_the_reply_settled_counts_nothing_more(rig_for: RigFactory) -> None:
    model = gated("it is noon")
    rig = await rig_for(model)
    captured: list[ServerEvent] = []

    def record(_user: object, event: ServerEvent, *_args: object, **_kwargs: object) -> None:
        captured.append(event)

    with patch.object(composition, "capture", side_effect=record):
        await rig.send("m1", "what time is it?")
        await rig.settle()
        await record_user_stop(rig.conversation_id, rig.user_id, "s1")
        await rig.settle()

    assert _turn_ends(captured) == [("chat:message_completed", "m1")]


async def _unread(rig: Rig) -> bool | None:
    stored = await conversation_repository.get(rig.conversation_id, user_id=rig.user_id)
    assert stored is not None
    return stored.is_unread


@pytest.mark.service
async def test_a_delivered_reminder_is_one_notice_shown_once(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated())
    reminder_notice = Notice(
        id="notice:stretch",
        text="time to stretch",
        origin="reminder",
    )
    for _ in range(2):  # a retried notification job
        await accept(rig.ports, rig.conversation_id, rig.user_id, reminder_notice)
    (notice,) = await rig.of(Notice)
    stored = await conversation_repository.get(rig.conversation_id, user_id=rig.user_id)
    assert notice.text == "time to stretch"
    assert stored is not None
    assert [(item.kind, item_text(item)) for item in shown_items(rig.conversation_id, stored)] == [
        ("notice", "time to stretch")
    ]
    assert await _unread(rig) is True


@pytest.mark.service
async def test_a_write_up_of_work_no_message_asked_for_marks_the_conversation_unread(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("it is noon", "your report is ready"))
    await rig.send("m1", "what time is it?")
    await rig.settle()
    assert await _unread(rig) is False
    await record_work_carried(rig.conversation_id, rig.user_id, "t1")
    await record_work_finished(
        rig.conversation_id, rig.user_id, "t1", WorkOutcome.DONE, WorkReport("report done")
    )
    await rig.settle()
    assert [reply.text for reply in await rig.of(Reply)] == ["it is noon", "your report is ready"]
    assert await _unread(rig) is True


@pytest.mark.service
async def test_a_reply_to_the_users_own_message_leaves_the_conversation_read(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("it is noon"))
    await rig.send("m1", "what time is it?")
    await rig.settle()
    assert await rig.answered() == [(ReplyOutcome.ANSWERED, ("m1",))]
    assert await _unread(rig) is False


class _ClaimClock:
    """The step claim's clock, driven by the test: advancing it ages the live key and fires the beat due."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._prove: Callable[[], Awaitable[bool]] | None = None
        self._context: Mapping[str, str] = {}
        self.every = 0.0
        self.user_id = ""

    def keep_proving(
        self,
        prove: Callable[[], Awaitable[bool]],
        *,
        every: float,
        give_up_after: float,
        name: str,
        what: str,
        context: Mapping[str, str],
    ) -> asyncio.Task[None]:
        """Take the step's beat instead of timing it on the wall clock; advance fires it."""
        self._prove, self._context, self.every = prove, context, every
        return asyncio.create_task(self._until_cancelled(), name=name)

    @staticmethod
    async def _until_cancelled() -> None:
        await asyncio.Event().wait()

    async def advance_one_beat(self) -> None:
        """Let one beat interval pass on the live key, then beat as the step's own task would."""
        assert self._prove is not None
        key = log_store_claim.alive_key(
            self._context["conversation_id"], self.user_id, int(self._context["epoch"])
        )
        left_ms = await self._redis.pttl(key) - round(self.every * 1000)
        if left_ms > 0:
            await self._redis.pexpire(key, left_ms)
        else:
            await self._redis.delete(key)
        assert await self._prove()


class _TrickleModel(GatedModel):
    """Streams its reply a character per beat of the claim's clock, pausing for the test at midway."""

    _clock: _ClaimClock = PrivateAttr()
    _midway: int = PrivateAttr()
    _paused: asyncio.Event = PrivateAttr(default_factory=asyncio.Event)
    _resume: asyncio.Event = PrivateAttr(default_factory=asyncio.Event)

    @classmethod
    def streaming(cls, reply: AIMessage, clock: _ClaimClock, midway: int) -> "_TrickleModel":
        model = cls(responses=[AIMessage(content="unused")], profile={"max_input_tokens": 10**6})
        model._replies = [reply]
        model._clock, model._midway = clock, midway
        return model

    async def wait_paused(self) -> None:
        async with asyncio.timeout(_SETTLE_SECONDS):
            await self._paused.wait()

    def resume(self) -> None:
        self._resume.set()

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self._prompts.append(list(messages))
        reply = self._replies[len(self._prompts) - 1]
        assert isinstance(reply, AIMessage)
        for index, char in enumerate(str(reply.content)):
            if index == self._midway:
                self._paused.set()
                await self._resume.wait()
            await self._clock.advance_one_beat()
            chunk = ChatGenerationChunk(message=AIMessageChunk(content=char))
            if run_manager is not None:
                await run_manager.on_llm_new_token(char, chunk=chunk)
            yield chunk
        # The call that names what the words answered streams after them, as a model's does.
        for index, call in enumerate(reply.tool_calls):
            part = ToolCallChunk(
                name=call["name"], args=json.dumps(call["args"]), id=call["id"], index=index
            )
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[part]))


@pytest.mark.service
async def test_a_reply_streaming_longer_than_the_claims_ttl_is_answered_once(
    rig_for: RigFactory,
    real_redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(composition, "STEP_TICK_SECONDS", STEP_TICK_SECONDS)
    clock = _ClaimClock(real_redis)
    # One character per beat: the reply streams for three TTLs, and the sweep comes after two.
    text = "x" * (3 * RUNNER_ALIVE_BEATS_PER_TTL)
    named = {"name": ANSWERED_TOOL_NAME, "args": {"message_ids": [1]}, "id": "named"}
    model = _TrickleModel.streaming(
        AIMessage(content=text, tool_calls=[named]), clock, midway=2 * RUNNER_ALIVE_BEATS_PER_TTL
    )
    rig = await rig_for(model)
    clock.user_id = rig.user_id
    with patch.object(step_module, "keep_proving", clock.keep_proving):
        await rig.send("m1", "tell me a long story")
        await model.wait_paused()
        assert clock.every == RUNNER_ALIVE_TTL_SECONDS / RUNNER_ALIVE_BEATS_PER_TTL
        # Two TTLs into the stream, the sweep looks for a dead holder.
        await sweep_conversations()
        model.resume()
        await rig.settle()
    assert await rig.answered() == [(ReplyOutcome.ANSWERED, ("m1",))]
    assert [reply.text for reply in await rig.of(Reply)] == [text]
    assert len(model.prompts) == 1


@pytest.mark.service
async def test_a_sweep_leaves_live_chat_work_alone_and_its_result_is_narrated(
    rig_for: RigFactory,
) -> None:
    model = gated("working on it", "your inbox is clean")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t9"))
    await rig.send("m1", "clean my inbox")
    await rig.settle()
    # The executor call_executor spawned from a chat turn: its lock carries the turn's stream id.
    lock_value = build_lock_value("stream-1", "t9")
    assert await try_acquire_lock(f"{EXECUTOR_BUSY_PREFIX}{rig.conversation_id}", lock_value)
    alive = await keep_alive(rig.conversation_id, lock_value)
    try:
        await sweep_conversations()
        await rig.settle()
        assert await rig.of(WorkFinished) == []
        await record_work_finished(
            rig.conversation_id, rig.user_id, "t9", WorkOutcome.DONE, WorkReport("done")
        )
        await rig.settle()
    finally:
        alive.cancel()
    assert [(f.task_id, f.outcome) for f in await rig.of(WorkFinished)] == [
        ("t9", WorkOutcome.DONE)
    ]
    assert (await rig.of(Reply))[-1].text == "your inbox is clean"


@pytest.mark.service
async def test_one_failing_conversation_never_stops_the_sweep_reaching_every_due_one(
    rig_for: RigFactory,
) -> None:
    first = await rig_for(gated("unused"))
    first.effects.hold_kicks = True
    await first.send("m1", "hello")
    second = await rig_for(gated("unused"))
    second.effects.hold_kicks = True
    await second.send("m2", "hello again")
    kicked: list[str] = []

    async def kick(conversation_id: str, user_id: str) -> None:
        kicked.append(conversation_id)
        if len(kicked) == 1:
            raise ConnectionError("redis down")

    # One head a page: the second is reached only by paging past the first.
    with (
        patch.object(sweeper, "SWEEP_BATCH", 1),
        patch.object(second.effects, "kick", kick),
    ):
        report = await sweep_conversations()
    assert {first.conversation_id, second.conversation_id} <= set(kicked)
    assert report.failed == 1


def _submit(conversation_id: str, user_id: str, message_id: str) -> Awaitable[object]:
    return submit_message(
        conversation_id,
        AuthenticatedUser(user_id=user_id),
        SendMessageRequest(message_id=message_id, text="hello"),
        ConversationSource.WEB,
    )


@pytest.mark.service
async def test_two_concurrent_first_sends_make_one_conversation_holding_both(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("hi", "hi again"))
    rig.effects.hold_kicks = True
    fresh = f"convrt-{uuid4().hex[:10]}"
    with (
        patch("app.services.conversation.send.charge_turn", new_callable=AsyncMock),
        patch("app.services.conversation.send.capture"),
    ):
        await asyncio.gather(*(_submit(fresh, rig.user_id, f"m{n}") for n in range(4)))
    heads = await conversation_repository.owners_of([fresh])
    entries = await rig.ports.log.read_after(fresh, rig.user_id, 0)
    assert len(heads) == 1
    assert sorted(logged.entry.id for logged in entries) == ["m0", "m1", "m2", "m3"]


@pytest.mark.service
async def test_another_users_conversation_id_is_refused(rig_for: RigFactory) -> None:
    rig = await rig_for(gated("hi"))
    rig.effects.hold_kicks = True
    with (
        patch("app.services.conversation.send.charge_turn", new_callable=AsyncMock),
        patch("app.services.conversation.send.capture"),
        pytest.raises(ConversationIdTakenError),
    ):
        await _submit(rig.conversation_id, new_object_id(), "x1")
    heads = await conversation_repository.owners_of([rig.conversation_id])
    assert heads == {rig.conversation_id: rig.user_id}


@pytest.mark.service
async def test_a_fire_resets_its_threads_inside_the_step_that_answers_it(
    rig_for: RigFactory,
) -> None:
    model = gated("brief sent")
    turns = _Turns()
    held_while_reset: list[bool] = []

    async def reset(conversation_id: str, **_: bool) -> ThreadReset:
        # Another claimer is refused only while the answering step holds the conversation.
        probe = await rig.ports.log.claim(conversation_id, rig.user_id)
        held_while_reset.append(probe is None)
        if probe is not None:
            await rig.ports.log.release_if_caught_up(probe)
        return ThreadReset(reset=2, skipped_inflight=0)

    async with _fire_rig(rig_for, model, turns) as (rig, _notified):
        with (
            patch.object(settings, "WORKFLOW_THREAD_RESET_ENABLED", True),
            patch.object(
                conversation_repository, "is_workflow_execution", AsyncMock(return_value=True)
            ),
            patch.object(thread_reset, "reset_conversation_threads", reset),
        ):
            await execute_workflow_as_chat(
                _workflow(rig.user_id),
                AuthenticatedUser(user_id=rig.user_id),
                {},
                execution_id="exec_r",
            )
            await rig.settle()
    assert held_while_reset == [True]


@pytest.mark.service
async def test_a_fire_that_outlives_its_wait_is_handed_on_never_stopped(
    rig_for: RigFactory,
) -> None:
    """Regression: the wait's end logged a GAIA Stop, so the run died and read "You stopped this"."""
    model = gated("too late", hold=[0])
    turns = _Turns()
    async with _fire_rig(rig_for, model, turns) as (rig, _notified):
        with (
            patch.object(workflow_tasks, "BACKGROUND_EXECUTOR_WAIT_TIMEOUT", 0.5),
            patch.object(workflow_tasks, "_hand_fire_wait_to_job", AsyncMock()) as handed,
            pytest.raises(WorkflowRunContinues),
        ):
            await execute_workflow_as_chat(
                _workflow(rig.user_id),
                AuthenticatedUser(user_id=rig.user_id),
                {},
                execution_id="exec_t",
            )
        entries = await rig.ports.log.read_after(rig.conversation_id, rig.user_id, 0)
        assert not any(isinstance(logged.entry, StopRequested) for logged in entries)
        (wait,) = last_await(handed).args
        assert (wait.execution_id, wait.conversation_id) == ("exec_t", rig.conversation_id)
        # Its run is still going, as it should be; the user's Stop is what ends it.
        await record_user_stop(rig.conversation_id, rig.user_id, "s1")
        await rig.settle()


@pytest.mark.service
async def test_a_stop_whose_hint_write_failed_is_still_what_the_step_reads(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("unused"))
    rig.effects.hold_kicks = True
    await rig.send("m1", "write me an essay")
    # The step answering m1 holds the conversation, so the hint is complete.
    assert await rig.ports.log.claim(rig.conversation_id, rig.user_id) is not None

    async def redis_down(*_: object) -> None:
        raise RedisConnectionError("redis down")

    with patch.object(log_store_hint, "raise_hint", redis_down):
        await record_user_stop(rig.conversation_id, rig.user_id, "s1")
    # A running attempt decides on this read: a stale hint would let its reply settle answered.
    hint = await rig.ports.log.hint(rig.conversation_id, rig.user_id)
    assert (hint.head, hint.stop_through) == (2, 1)


def _fire_entry(rig: Rig) -> Entry:
    del rig
    return WorkflowFired(id="workflow:exec_id", run=workflow_run("exec_id"))


def _chat_entry(rig: Rig) -> Entry:
    del rig
    return UserMessage(id="m1", text="hi", surface=ConversationSource.WEB)


@pytest.mark.service
@pytest.mark.parametrize("entry_for", [_chat_entry, _fire_entry], ids=["chat", "workflow"])
async def test_every_comms_run_carries_the_identity_the_approval_gate_needs(
    rig_for: RigFactory, entry_for: Callable[[Rig], Entry]
) -> None:
    built: list[CommsTurn] = []

    async def recording(claim: StepClaim, batch: Batch) -> CommsTurn:
        turn = await build_comms_turn(claim, batch)
        built.append(turn)
        return turn

    rig = await rig_for(gated("ok"), build_turn=recording)
    await accept(rig.ports, rig.conversation_id, rig.user_id, entry_for(rig))
    await rig.settle()
    configurable = built[0].config["configurable"]
    # The gate refuses a gated call when any of these is missing.
    assert configurable.get("stream_id")
    assert configurable.get("user_id") == rig.user_id
    assert configurable.get("conversation_id") == rig.conversation_id


@dataclass
class _Runs:
    """The executor runs a path started, by the configurable each was handed."""

    configurables: list[AgentConfigurable] = field(default_factory=list)

    async def run(
        self,
        run: ExecutorRun,
        task: str,
        configurable: AgentConfigurable,
        resume: object = None,
    ) -> None:
        self.configurables.append(configurable)

    def spawn(self, prepared: PreparedQueuedTask, conversation_id: str) -> None:
        self.configurables.append(prepared.configurable)


async def _executor_gate_context(configurable: AgentConfigurable) -> GateContext | None:
    """Return what the approval gate reads inside the executor run built from configurable."""
    ctx, error = await prepare_executor_execution(
        task="carry on", configurable=configurable, stream_id=configurable.get("stream_id")
    )
    assert ctx is not None, error
    return read_gate_context(make_request(configurable=dict(agent_configurable(ctx.config))))


async def _ticket(rig: Rig) -> None:
    await deliver_to_executor(
        rig.conversation_id, AuthenticatedUser(user_id=rig.user_id), "APPROVAL_READY a1"
    )


async def _subagent_landing(rig: Rig) -> None:
    await leave_for_executor(
        rig.conversation_id,
        AuthenticatedUser(user_id=rig.user_id),
        "the subagent found 3 flights",
        tag=AgentTag.SUBAGENT_RESULT,
    )


async def _browser_wake(rig: Rig) -> None:
    await ExecutorInbox(rig.conversation_id).append("job-1", "the browser task finished")
    await wake_executor_for_inbox(rig.conversation_id, AuthenticatedUser(user_id=rig.user_id))


@pytest.mark.service
@pytest.mark.parametrize(
    "start",
    [_ticket, _subagent_landing, _browser_wake],
    ids=["approved_ticket", "subagent_landing", "browser_wake"],
)
async def test_every_post_turn_run_carries_the_identity_the_approval_gate_needs(
    rig_for: RigFactory, start: Callable[[Rig], Awaitable[None]]
) -> None:
    rig = await rig_for(gated("ok"))
    await rig.send("m1", "find me flights")
    await rig.settle()
    runs = _Runs()
    with patch.object(executor_runner, "_spawn_detached_run", runs.spawn):
        await start(rig)
    [configurable] = runs.configurables
    context = await _executor_gate_context(configurable)
    assert context is not None
    assert (context.user_id, context.conversation_id) == (rig.user_id, rig.conversation_id)
    assert context.stream_id


@pytest.mark.service
async def test_a_todo_run_carries_the_identity_the_approval_gate_needs(
    rig_for: RigFactory,
) -> None:
    runs = _Runs()
    todo = _todo_doc("owner")
    async with _todo_rig(rig_for, gated("ok"), todo, runs.run) as (rig, _delivery):
        await run_todo_on_executor(_todo_request(rig, todo))
    [configurable] = runs.configurables
    context = await _executor_gate_context(configurable)
    assert context is not None
    assert (context.user_id, context.conversation_id) == (rig.user_id, rig.conversation_id)
    assert context.stream_id


async def _read_all(conversation_id: str) -> list[StreamedFrame]:
    return await read_frames(conversation_id, "0-0", block_ms=0)


@pytest.mark.service
async def test_a_reload_mid_reply_longer_than_the_streams_retention_sees_all_its_text(
    rig_for: RigFactory,
) -> None:
    rig = await rig_for(gated("unused"))
    frames = RedisStreamFrames()
    opened = Reply(id="a:reply", reply_id="r1", attempt_id="a")
    await frames.publish(rig.conversation_id, EntryFrame(seq=2, at=_now(), entry=opened))
    for index in range(3 * EVENTS_STREAM_MAXLEN):
        delta = ReplyDeltaFrame(
            attempt_id="a", reply_id="r1", index=index, payload=BubbleTextDelta(bubble=0, text="x")
        )
        await frames.publish(rig.conversation_id, delta)
    # What a client reloading now reads: every delta since the reply opened.
    shown = await _read_all(rig.conversation_id)
    settled = ReplySettled(
        id="a:settled",
        reply_id="r1",
        outcome=ReplyOutcome.ANSWERED,
        answers=("m1",),
        through=1,
        quote_target=None,
    )
    await frames.publish(rig.conversation_id, EntryFrame(seq=3, at=_now(), entry=settled))
    after = await _read_all(rig.conversation_id)
    deltas = [item for item in shown if isinstance(item.frame, ReplyDeltaFrame)]
    assert len(deltas) == 3 * EVENTS_STREAM_MAXLEN
    # Once nothing is open, retention applies again.
    assert len(after) < 3 * EVENTS_STREAM_MAXLEN


async def _parked_on_a_ledger_approval(
    rig: Rig,
    model: GatedModel,
    *,
    expires_at: datetime | None = None,
    owner_run_type: BackgroundOwner | None = None,
    owner_id: str | None = None,
) -> str:
    """Start t1 asking for a ledger approval, then end t1 waiting on it."""
    approval_id = await _asking_on_a_ledger_approval(
        rig, model, expires_at=expires_at, owner_run_type=owner_run_type, owner_id=owner_id
    )
    await record_work_finished(
        rig.conversation_id,
        rig.user_id,
        "t1",
        WorkOutcome.DONE,
        WorkReport("Approve the send?"),
        continued_by_decision=owner_run_type is None,
    )
    await rig.settle()
    return approval_id


async def _asking_on_a_ledger_approval(
    rig: Rig,
    model: GatedModel,
    *,
    expires_at: datetime | None = None,
    owner_run_type: BackgroundOwner | None = None,
    owner_id: str | None = None,
) -> str:
    """Start t1 in a chat turn, register its gated call and log it as the gate does; t1 is still running."""
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "send the invoice")
    await rig.settle()
    approval_id = await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=rig.conversation_id,
            user_id=rig.user_id,
            fingerprint=f"fp-{uuid4().hex}",
            tool_name="GMAIL_SEND_EMAIL",
            args={"to": "acme@example.com"},
            summary="Send the invoice",
            owner_agent="executor",
            owner_run_type=owner_run_type,
            owner_id=owner_id,
            task_id="t1",
        ),
        new_approval_id(),
    )
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id=f"approval:{approval_id}",
            task_id="t1",
            approval_id=approval_id,
            description=described("Send the invoice"),
            expires_at=expires_at,
            gated_tool_name="GMAIL_SEND_EMAIL",
            args_preview={"to": "acme@example.com"},
        ),
    )
    return approval_id


def _approval_card(conversation_id: str, entries: Sequence[LoggedEntry]) -> ApprovalRequestEntry:
    [work] = [
        item
        for item in project_screen(conversation_id, entries, FILE_LINKS)
        if isinstance(item, WorkItem) and item.task_id == "t1"
    ]
    [card] = work.approvals
    return card


@pytest.mark.service
async def test_an_approval_tapped_twice_resumes_its_work_once(rig_for: RigFactory) -> None:
    model = gated("I need your approval to send it", "unused")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(rig, model)
    spawned = _Spawned(rig)

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        tapped = await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="approve", via="card"
        )
        again = await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="deny", via="chat"
        )

    assert (tapped.committed, tapped.outcome) == (True, ApprovalOutcome.APPROVED)
    assert (again.committed, again.outcome) == (False, ApprovalOutcome.APPROVED)
    assert len(spawned.task_ids) == 1
    assert [(d.approval_id, d.outcome) for d in await rig.of(ApprovalDecided)] == [
        (approval_id, ApprovalOutcome.APPROVED)
    ]
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None and row.outcome is ApprovalOutcome.APPROVED
    assert (
        _approval_card(rig.conversation_id, await rig.entries()).data.outcome
        is ApprovalOutcome.APPROVED
    )


@pytest.mark.service
@pytest.mark.parametrize(("feedback", "runs"), [(None, 0), ("call it run7 instead", 1)])
async def test_a_plain_no_ends_the_parked_work_and_starts_no_run_to_say_it_again(
    rig_for: RigFactory,
    feedback: str | None,
    runs: int,
) -> None:
    """Regression for run 6 bug 25: after "no" a started run re-reported it and invited a yes."""
    model = gated("I need your approval to send it", "unused")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(rig, model)
    spawned = _Spawned(rig)

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        decided = await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="deny", feedback=feedback, via="chat"
        )
    await rig.settle()

    assert (decided.committed, decided.outcome) == (True, ApprovalOutcome.DENIED)
    assert len(spawned.task_ids) == runs
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert "t1" not in [work.task_id for work in state.work]


@pytest.mark.service
async def test_a_new_request_while_an_approval_waits_is_not_answered_with_the_old_ask(
    rig_for: RigFactory,
) -> None:
    """Regression for conversation 1737e031: a new todo request got the parked work's approval ask back."""
    model = gated("I need your approval to send it", "On it: adding groceries")
    rig = await rig_for(model)
    await _parked_on_a_ledger_approval(rig, model)

    await rig.send("m2", "add a todo called groceries")
    await rig.settle()

    assert not any("Approve the send?" in text for text in humans(model.prompts[-1]))
    assert "add a todo called groceries" in humans(model.prompts[-1])
    assert (await rig.answered())[-1] == (ReplyOutcome.ANSWERED, ("m2",))


@pytest.mark.service
async def test_an_approval_decided_before_its_run_ends_is_never_asked_again(
    rig_for: RigFactory,
) -> None:
    """Regression for conversation 741603c7: a fast Approve was followed by "please approve it in the card"."""
    model = gated("I need your approval to send it", "Sent the invoice to Acme")
    rig = await rig_for(model)
    approval_id = await _asking_on_a_ledger_approval(rig, model)
    spawned = _Spawned(rig, finish_with="invoice sent")

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="approve", via="card"
        )
    await record_work_finished(
        rig.conversation_id,
        rig.user_id,
        "t1",
        WorkOutcome.DONE,
        WorkReport("Approve the send?", awaits_decision=True),
        continued_by_decision=True,
    )
    await asyncio.gather(*spawned.finishing)
    await rig.settle()

    narrated = [task for settled in await rig.of(ReplySettled) for task in settled.narrates]
    assert narrated == spawned.task_ids
    assert not any(
        "Approve the send?" in text for prompt in model.prompts for text in humans(prompt)
    )
    assert [r.text for r in await rig.of(Reply)][-1] == "Sent the invoice to Acme"


@pytest.mark.service
async def test_an_expired_approval_shows_expired_from_the_log_and_refuses_a_late_tap(
    rig_for: RigFactory,
) -> None:
    model = gated("I need your approval to send it", "the approval expired")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(
        rig, model, expires_at=datetime.now(UTC) - timedelta(hours=1)
    )
    assert _approval_card(rig.conversation_id, await rig.entries()).data.outcome is None

    await _settled_by_sweeps(rig)
    late = await ledger_decide.decide_ledger(
        approval_id, user_id=rig.user_id, kind="approve", via="card"
    )

    card = _approval_card(rig.conversation_id, await rig.entries())
    assert (card.data.outcome, card.data.decider) == (ApprovalOutcome.EXPIRED, None)
    assert (late.committed, late.outcome) == (False, ApprovalOutcome.EXPIRED)
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None and row.outcome is ApprovalOutcome.EXPIRED


@pytest.mark.service
async def test_an_expired_approval_resumes_its_parked_work_once_with_the_expiry(
    rig_for: RigFactory,
) -> None:
    model = gated("I need your approval to send it", "It expired, so nothing was sent")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(
        rig, model, expires_at=datetime.now(UTC) - timedelta(hours=1)
    )
    spawned = _Spawned(rig, finish_with="Expired.")

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        decided, _ = await _settled_by_sweeps(rig)
        await asyncio.gather(*spawned.finishing)
        await rig.settle()
        await _settled_by_sweeps(rig)

    finished = await rig.of(WorkFinished)
    assert [(d.approval_id, d.outcome) for d in decided] == [(approval_id, "expired")]
    assert len(spawned.task_ids) == 1
    assert [(f.task_id, f.outcome, f.report) for f in finished] == [
        ("t1", WorkOutcome.DONE, "Approve the send?"),
        (spawned.task_ids[0], WorkOutcome.DONE, "Expired."),
    ]
    assert (
        _approval_card(rig.conversation_id, await rig.entries()).data.outcome
        is ApprovalOutcome.EXPIRED
    )
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert state.work == ()
    assert [reply.text for reply in await rig.of(Reply)][-1] == "It expired, so nothing was sent"


@pytest.mark.service
async def test_a_parked_approval_with_no_ledger_entry_resumes_its_work_once_as_withdrawn(
    rig_for: RigFactory, pg_engine: AsyncEngine
) -> None:
    """Regression: the sweep's failed finish shared the parked work's own finish id, so it was dropped and the work later read as lost."""
    model = gated("I need your approval to send it", "It was withdrawn, so nothing was sent")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(rig, model)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM approval_ledger WHERE conversation_id = :c"),
            {"c": rig.conversation_id},
        )
    spawned = _Spawned(rig, finish_with="Withdrawn.")

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        decided, _ = await _settled_by_sweeps(rig)
        await asyncio.gather(*spawned.finishing)
        await rig.settle()
        await _settled_by_sweeps(rig)

    finished = await rig.of(WorkFinished)
    assert [(d.approval_id, d.outcome) for d in decided] == [(approval_id, "withdrawn")]
    assert len(spawned.task_ids) == 1
    assert [(f.task_id, f.outcome, f.report) for f in finished] == [
        ("t1", WorkOutcome.DONE, "Approve the send?"),
        (spawned.task_ids[0], WorkOutcome.DONE, "Withdrawn."),
    ]
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert state.work == ()
    assert [reply.text for reply in await rig.of(Reply)][-1] == (
        "It was withdrawn, so nothing was sent"
    )


@pytest.mark.service
async def test_an_approve_whose_hand_off_failed_is_carried_out_once_by_the_sweep(
    rig_for: RigFactory,
) -> None:
    """Regression for review finding 1: the card showed approved, the retried tap read it back, and the work was never told."""
    model = gated("I need your approval to send it", "unused")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(rig, model)
    spawned = _Spawned(rig)
    blip = AsyncMock(side_effect=RedisConnectionError("blip"))

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        with (
            patch.object(executor_runner, "_start_executor_run", blip),
            pytest.raises(RedisConnectionError),
        ):
            await ledger_decide.decide_ledger(
                approval_id, user_id=rig.user_id, kind="approve", via="card"
            )
        retried = await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="approve", via="card"
        )
        told_before_the_sweep = len(spawned.task_ids)
        await _settled_by_sweeps(rig)
        await _settled_by_sweeps(rig)

    assert (retried.committed, retried.outcome) == (False, ApprovalOutcome.APPROVED)
    assert told_before_the_sweep == 0
    assert len(spawned.task_ids) == 1
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None and row.outcome is ApprovalOutcome.APPROVED
    assert row.delivering_since is None


@pytest.mark.service
async def test_a_decision_whose_ledger_write_failed_is_followed_and_handed_off_by_the_sweep(
    rig_for: RigFactory,
) -> None:
    """Regression for review finding 1: the log took the deny, the ledger row stayed live, and the work never heard."""
    model = gated("I need your approval to send it", "unused")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(rig, model)
    spawned = _Spawned(rig)
    settle = approval_ledger_repository.settle
    failing_once = AsyncMock(side_effect=[ConnectionError("database blip"), settle])

    async def _settle_after_a_blip(*args: Any, **kwargs: Any) -> bool:
        outcome = await failing_once(*args, **kwargs)
        return await outcome(*args, **kwargs) if callable(outcome) else outcome

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        with (
            patch.object(approval_ledger_repository, "settle", _settle_after_a_blip),
            pytest.raises(ConnectionError),
        ):
            await ledger_decide.decide_ledger(
                approval_id, user_id=rig.user_id, kind="deny", feedback="call it run7", via="card"
            )
        stuck = await approval_ledger_repository.get_by_approval_id(approval_id)
        await _settled_by_sweeps(rig)

    assert stuck is not None and stuck.outcome is None
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None
    assert (row.outcome, row.feedback) == (ApprovalOutcome.DENIED, "call it run7")
    assert len(spawned.task_ids) == 1


@pytest.mark.service
async def test_a_tap_after_the_approval_expired_expires_it_and_never_approves(
    rig_for: RigFactory,
) -> None:
    """Regression for review finding 21: before the sweep's grace ran out, a late Approve still ran the call."""
    model = gated("I need your approval to send it", "It expired, so nothing was sent")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(
        rig, model, expires_at=datetime.now(UTC) - timedelta(seconds=1)
    )
    spawned = _Spawned(rig)

    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        late = await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="approve", via="card"
        )

    assert (late.committed, late.outcome) == (False, ApprovalOutcome.EXPIRED)
    [decided] = await rig.of(ApprovalDecided)
    assert (decided.outcome, decided.decider) == (ApprovalOutcome.EXPIRED, None)
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None and row.outcome is ApprovalOutcome.EXPIRED


@pytest.mark.service
async def test_a_workflow_approval_waits_for_the_user_and_resumes_the_workflow_once(
    rig_for: RigFactory,
) -> None:
    model = gated("the workflow needs your approval", "unused")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(
        rig, model, owner_run_type="workflow", owner_id="wf-1"
    )
    queued = AsyncMock()
    assert _approval_card(rig.conversation_id, await rig.entries()).data.outcome is None

    with (
        patch.object(executor_runner, "_spawn_detached_run", _Spawned(rig).spawn),
        patch("app.services.hil.resume.WorkflowQueueService.queue_workflow_execution", new=queued),
    ):
        for _ in range(2):
            await ledger_decide.decide_ledger(
                approval_id, user_id=rig.user_id, kind="approve", via="card"
            )

    [resumed] = queued.await_args_list
    assert resumed.args[:2] == ("wf-1", rig.user_id)
    assert approval_id in str(resumed.args[2][APPROVAL_TICKET_CONTEXT_KEY])
    assert (
        _approval_card(rig.conversation_id, await rig.entries()).data.outcome
        is ApprovalOutcome.APPROVED
    )


@pytest.mark.service
async def test_an_approval_pending_across_a_restart_is_still_asked_and_still_decides(
    rig_for: RigFactory,
) -> None:
    model = gated("I need your approval to send it", "unused")
    rig = await rig_for(model)
    approval_id = await _parked_on_a_ledger_approval(rig, model)

    # A restarted process holds nothing in memory: these reads go to the stored log and ledger.
    reloaded = await conversation_log_repository.read_log(rig.conversation_id, user_id=rig.user_id)
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    spawned = _Spawned(rig)
    with patch.object(executor_runner, "_spawn_detached_run", spawned.spawn):
        decided = await ledger_decide.decide_ledger(
            approval_id, user_id=rig.user_id, kind="approve", via="card"
        )

    card = _approval_card(rig.conversation_id, reloaded or [])
    assert (card.data.outcome, card.data.description.headline, card.data.args_preview) == (
        None,
        "Send the invoice",
        {"to": "acme@example.com"},
    )
    assert state.display is DisplayState.AWAITING_APPROVAL
    assert decided.committed is True
    assert len(spawned.task_ids) == 1


def _call(call_id: str, name: str, subagent_id: str | None = None) -> ToolDataEntry:
    card: ToolDataEntry = {
        "tool_name": "tool_calls_data",
        "data": {"tool_call_id": call_id, "tool_name": name},
    }
    if subagent_id is not None:
        card["subagent_id"] = subagent_id
    return card


def _executor_run(rig: Rig, task_id: str) -> ExecutorRun:
    return ExecutorRun(
        stream_id=f"stream-{task_id}",
        conversation_id=rig.conversation_id,
        user=AuthenticatedUser(user_id=rig.user_id),
        kind=RunKind.LIVE,
        task_id=task_id,
        user_message_id=None,
        workflow_id=None,
        source_category=SourceCategory.UI,
    )


async def _finish_work(rig: Rig, task_id: str, text: str) -> None:
    """End the task's run as the executor does, in a process that holds none of its session."""
    outcome = executor_runner.TerminalOutcome(
        result_text=text, result_type="final", was_cancelled=False
    )
    await executor_runner._log_work_finished(_executor_run(rig, task_id), outcome, cut=None)
    await rig.settle()


async def _reloaded(rig: Rig) -> list[ScreenItem]:
    loaded = await conversation_service.get_conversation(
        rig.conversation_id, AuthenticatedUser(user_id=rig.user_id)
    )
    return list(loaded.items)


def _patched(shown: list[ScreenItem], frame: object) -> list[ScreenItem]:
    if isinstance(frame, ScreenInsertFrame):
        later = [at for at, item in enumerate(shown) if item.seq > frame.item.seq]
        if later:
            return [*shown[: later[0]], frame.item, *shown[later[0] :]]
        return [*shown, frame.item]
    if isinstance(frame, ScreenUpdateFrame):
        return [frame.item if item.id == frame.item.id else item for item in shown]
    return shown


@pytest.mark.service
async def test_work_resumed_in_another_process_keeps_every_card_it_showed_after_reload(
    rig_for: RigFactory,
) -> None:
    """Regression: finished work took its cards from its process's session, so a run resumed elsewhere after an approval lost them."""
    model = gated("on it", "booked")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "book me a flight")
    await rig.settle()
    paused = WorkDeltas(rig.conversation_id, "t1")
    paused({"tool_data": _call("tc-1", "search_flights")})
    paused({"tool_output": {"tool_call_id": "tc-1", "output": "3 flights"}})
    await paused.drain()
    resumed = WorkDeltas(rig.conversation_id, "t1")
    resumed({"tool_data": _call("tc-2", "book_flight")})
    await resumed.drain()
    await _finish_work(rig, "t1", "booked")
    (finished,) = await rig.of(WorkFinished)
    (work,) = [item for item in await _reloaded(rig) if isinstance(item, WorkItem)]
    shown = [(card["data"]["tool_call_id"], card["data"].get("output")) for card in work.tool_data]
    assert shown == [("tc-1", "3 flights"), ("tc-2", None)]
    assert work.tool_data == finished.tool_data


@pytest.mark.service
async def test_a_tool_heavy_turn_shows_the_same_screen_live_and_on_reload(
    rig_for: RigFactory,
) -> None:
    model = gated("looking into it", "here is what I found")
    rig = await rig_for(model)
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "research my trip")
    await rig.settle()
    events: list[dict[str, object]] = [
        {"todo_progress": {"source": "executor", "todos": [{"id": "1", "status": "in_progress"}]}},
        {"tool_data": _call("tc-1", "search_web")},
        {"reasoning": {"content": "comparing "}},
        {"reasoning": {"content": "prices"}},
        {"tool_output": {"tool_call_id": "tc-1", "output": "5 results"}},
        {
            "subagent_start": {
                "subagent_id": "sa-1",
                "subagent_name": "flights",
                "agent_type": "spawned",
                "started_at": "2026-11-14T00:00:00+00:00",
            }
        },
        {"tool_data": _call("tc-2", "search_flights", subagent_id="sa-1")},
        {"tool_output": {"tool_call_id": "tc-2", "output": "2 flights", "subagent_id": "sa-1"}},
        {"subagent_end": {"subagent_id": "sa-1", "duration_ms": 1500}},
    ]
    with patch.object(event_stream, "read_frames", partial(read_frames, block_ms=1)):
        frames = event_stream.follow_screen(rig.ports.log, rig.conversation_id, rig.user_id)
        opened = await anext(frames)
        assert isinstance(opened, ScreenFrame)
        shown = list(opened.items)
        while (frame := await anext(frames)) is not None:
            shown = _patched(shown, frame)
        deltas = WorkDeltas(rig.conversation_id, "t1")
        for event in events:
            deltas(event)
        await deltas.drain()
        while (frame := await anext(frames)) is not None:
            shown = _patched(shown, frame)
        (live,) = [item for item in shown if isinstance(item, WorkItem)]
        assert [card["tool_name"] for card in live.tool_data] == [
            "todo_progress",
            "tool_calls_data",
            "tool_calls_data",
            "subagent_group",
        ]
        assert shown == await _reloaded(rig)
        await _finish_work(rig, "t1", "here is what I found")
        while (frame := await anext(frames)) is not None:
            shown = _patched(shown, frame)
        await frames.aclose()
    (settled,) = [item for item in shown if isinstance(item, WorkItem)]
    assert settled.tool_data == live.tool_data
    assert shown == await _reloaded(rig)


@contextmanager
def _jev_out_of_credit() -> Generator[None]:
    """Refuse every classifier call, as OpenRouter does with no credit left."""
    refused = httpx.Response(402, request=httpx.Request("POST", decisions_url(None)))
    with (
        patch.object(jev_client.jev_http_client, "post", AsyncMock(return_value=refused)),
        patch.object(jev_client, "resolve", AsyncMock(return_value=ProviderConfig(api_key="k"))),
    ):
        yield


async def _ask_on_a_bot(rig: Rig, model: GatedModel) -> str:
    """Start work from a Telegram message and leave one approval of it pending, on the ledger and in the log."""
    _during(model, 0, lambda: rig.start_work("t1"))
    await rig.send("m1", "add a todo called milk", ConversationSource.TELEGRAM)
    await rig.settle()
    approval_id = await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=rig.conversation_id,
            user_id=rig.user_id,
            fingerprint="fp-todo",
            tool_name="create_todo",
            args={"title": "milk"},
            summary="Create todo",
            owner_agent=f"todos_{rig.conversation_id}",
            task_id="t1",
        ),
        new_approval_id(),
    )
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id=f"approval:{approval_id}",
            task_id="t1",
            approval_id=approval_id,
            description=described("Create todo"),
            expires_at=None,
        ),
    )
    return approval_id


async def _ask_again_in_t1(rig: Rig, title: str) -> str:
    """Leave one more approval of t1 pending, as the gate asks it: in the log, then on the ledger."""
    approval_id = new_approval_id()
    await record_approval_requested(
        rig.conversation_id,
        rig.user_id,
        ApprovalRequested(
            id=f"approval:{approval_id}",
            task_id="t1",
            approval_id=approval_id,
            description=described(f"Create todo {title}"),
            expires_at=None,
        ),
    )
    await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=rig.conversation_id,
            user_id=rig.user_id,
            fingerprint=f"fp-todo-{title}",
            tool_name="create_todo",
            args={"title": title},
            summary=f"Create todo {title}",
            owner_agent=f"todos_{rig.conversation_id}",
            task_id="t1",
        ),
        approval_id,
    )
    return approval_id


@pytest.mark.service
async def test_approval_numbers_stay_put_when_one_of_them_is_decided(rig_for: RigFactory) -> None:
    """Regression: after "yes 1" the server renumbered the rest, so "no 2" fell out of range and #2 waited forever."""
    model = gated("on it")
    rig = await rig_for(model, approvals=answer_plain_reply)
    first = await _ask_on_a_bot(rig, model)
    second = await _ask_again_in_t1(rig, "bread")

    with patch.object(executor_runner, "_spawn_detached_run", _Spawned(rig).spawn):
        asked = await conversation_log_repository.read_log(
            rig.conversation_id, user_id=rig.user_id, ids=[f"approval:{first}"]
        )
        assert asked
        said = SaidTurn(
            message=UserMessage(id="m-yes", text="yes 1", surface=ConversationSource.TELEGRAM),
            before=(asked[0].entry,),
        )
        why = Justification(user_words="yes", anchor="follows")
        answered = await answer_open_item(
            rig.user_id,
            rig.conversation_id,
            first,
            ItemAnswer(why=why, sure=True, decision="approve"),
            said,
        )
        assert answered.outcome is AnswerOutcome.TAKEN
        await rig.settle()

    still_open = await open_items(rig.user_id, rig.conversation_id)
    assert [(item.id, item.number) for item in still_open] == [(second, 2)]


@pytest.mark.service
@pytest.mark.parametrize("reply", ["yes", "Yes!"])
async def test_a_plain_yes_on_a_bot_decides_its_approval_and_sends_nothing_of_its_own(
    rig_for: RigFactory, edges: Edges, reply: str
) -> None:
    """Regression: a plain yes got an acknowledgement before the work's result, two messages for one answer."""
    model = gated("on it", "done")
    rig = await rig_for(model, approvals=answer_plain_reply)
    approval_id = await _ask_on_a_bot(rig, model)
    with _jev_out_of_credit():
        await rig.send("m2", reply, ConversationSource.TELEGRAM)
        await rig.settle()

    [decided] = edges.logged.await_args_list
    assert decided.args[2:4] == (approval_id, ApprovalOutcome.APPROVED)
    assert [r.text for r in await rig.of(Reply) if r.text] == ["on it"]


@pytest.mark.service
async def test_a_numbered_no_on_a_bot_declines_that_approval_and_never_approves_it(
    rig_for: RigFactory, edges: Edges
) -> None:
    """Regression: "1 yes 2 no" left the AI to read it, and it approved #2."""
    model = gated("on it", "done")
    rig = await rig_for(model, approvals=answer_plain_reply)
    first = await _ask_on_a_bot(rig, model)
    second = await _ask_again_in_t1(rig, "bread")
    with _jev_out_of_credit():
        await rig.send("m2", "1 yes 2 no", ConversationSource.TELEGRAM)
        await rig.settle()

    decided = [call.args[2:4] for call in edges.logged.await_args_list]
    assert sorted(decided) == sorted(
        [(first, ApprovalOutcome.APPROVED), (second, ApprovalOutcome.DENIED)]
    )


@pytest.mark.service
async def test_a_plain_no_on_a_bot_gets_one_reply_from_the_turn(
    rig_for: RigFactory, edges: Edges
) -> None:
    model = gated("on it", "Okay, I won't add it.")
    rig = await rig_for(model, approvals=answer_plain_reply)
    approval_id = await _ask_on_a_bot(rig, model)
    with _jev_out_of_credit():
        await rig.send("m2", "no", ConversationSource.TELEGRAM)
        await rig.settle()

    [decided] = edges.logged.await_args_list
    assert decided.args[2:4] == (approval_id, ApprovalOutcome.DENIED)
    told = INSTANT_DENY_FACT.format(summary="Create todo")
    assert told in [message.content for message in model._prompts[-1]]
    assert [r.text for r in await rig.of(Reply) if r.text] == ["on it", "Okay, I won't add it."]


@pytest.mark.service
async def test_a_new_request_on_a_bot_runs_with_the_classifier_down_and_the_approval_waits(
    rig_for: RigFactory, edges: Edges
) -> None:
    model = gated("on it", "added bread")
    rig = await rig_for(model, approvals=answer_plain_reply)
    approval_id = await _ask_on_a_bot(rig, model)
    with _jev_out_of_credit():
        await rig.send("m2", "also add a todo called bread", ConversationSource.TELEGRAM)
        await rig.settle()

    edges.logged.assert_not_awaited()
    assert [r.text for r in await rig.of(Reply)] == ["on it", "added bread"]
    state = await rig.ports.log.state(rig.conversation_id, rig.user_id)
    assert state.asking == (approval_id,)
