"""The production turn of a comms attempt: its run config and the system prompt, context and clock around its inputs."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, cast
from uuid import uuid4

from langchain_core.messages import AnyMessage, HumanMessage
from langgraph.constants import CONF

from app.agents.core.background.todo_run_delivery import write_up_note
from app.agents.core.messages import MessageScope, build_turn_context
from app.agents.llm.lane import AgentRole
from app.agents.prompts.comms_prompts import PLATFORM_DELIVERY_NOTE
from app.constants.chat import (
    BOT_CONVERSATION_SOURCES,
    UNRENDERED_SOURCES,
    USER_CHAT_SOURCES,
    ConversationSource,
)
from app.constants.conversation import (
    DECIDED_APPROVAL_LINE,
    DECIDED_APPROVALS_NOTE,
    SETTLED_AS,
    WORKFLOW_RUN_REQUEST,
)
from app.db.repositories.conversations import conversation_repository
from app.helpers.agent_helpers import (
    AgentIdentity,
    AgentLane,
    AgentTurn,
    build_agent_config,
    recent_conversation,
    recent_user_messages,
)
from app.models.agent_config import AgentConfigurable
from app.models.agent_models import AgentRunnableConfig, agent_user_context
from app.models.conversation_log_models import (
    Batch,
    FinishedWork,
    StepClaim,
    UserMessage,
    WorkFinished,
    WorkflowFired,
    WorkflowRun,
)
from app.models.message_models import MessageDict
from app.models.presence_models import PresenceSnapshot
from app.models.trigger_gate_models import QuietHoursBypass
from app.models.user_models import AuthenticatedUser
from app.services.conversation.comms_input import work_cards_note, work_files_note
from app.services.conversation.comms_runner import CommsTurn, step_turn_ref
from app.services.conversation.log_store_base import not_found
from app.services.conversation.reply_analytics import UNPROMPTED, spoken_context
from app.services.conversation.request_booking import Booking, booking_of_turn
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.settled_asks import settled_asks
from app.services.conversation.todo_wake import todo_runs_reported
from app.services.conversation.turns_before import turns_before
from app.services.conversation.workspace import schedule_last_active_touch
from app.services.delivery.chat_channel import proactive_surface, resolve_proactive_target
from app.services.delivery.presence import presence_before
from app.services.hil.their_words import TheirWords, words_for_workflow
from app.services.quiet_hours import message_class
from app.utils.auth_utils import require_owner
from app.utils.user_preferences_utils import onboarding_preferences
from shared.py.analytics.catalog.agents import AgentRunStarted
from shared.py.analytics.context import AnalyticsContext, analytics_context

_COMMS_AGENT = "comms_agent"


@dataclass(frozen=True)
class _TurnInputs:
    user: AuthenticatedUser
    chat: ConversationSource | None
    presence: PresenceSnapshot | None
    todo_id: str | None
    before: list[MessageDict]
    finished: list[FinishedWork]
    grant_id: str | None
    their_words: TheirWords


async def _no_words() -> TheirWords:
    return TheirWords()


async def _no_before() -> list[MessageDict]:
    return []


async def _no_presence() -> PresenceSnapshot | None:
    return None


async def _gather_turn_inputs(
    claim: StepClaim,
    batch: Batch,
    said: list[UserMessage],
    fired: WorkflowRun | None,
) -> _TurnInputs:
    """Read every independent input for build_comms_turn in one round-trip."""
    answered = fired.trigger.answered_in_their_words if fired else None
    last_said = said[-1] if said else None
    # Nested 4-tuples keep asyncio.gather within typeshed's typed arities (no ExceptionGroup wrap).
    (user, chat, presence, todo_id), (before, finished, grant_id, raw_words) = await asyncio.gather(
        asyncio.gather(
            require_owner(claim.user_id),
            _chat_surface(claim, said),
            presence_before(claim.user_id, last_said) if said or fired else _no_presence(),
            conversation_repository.get_todo_id(claim.conversation_id, user_id=claim.user_id),
        ),
        asyncio.gather(
            _no_before()
            if fired
            else turns_before(
                runtime_ports().log, claim.conversation_id, claim.user_id, batch.start
            ),
            _finished_work(claim, batch),
            conversation_repository.connected_app_grant_id(
                claim.conversation_id, user_id=claim.user_id
            ),
            words_for_workflow(fired.workflow.id, claim.user_id) if fired else _no_words(),
        ),
    )
    their_words = raw_words.with_answer(answered) if fired else raw_words
    return _TurnInputs(
        user=user,
        chat=chat,
        presence=presence,
        todo_id=todo_id,
        before=before,
        finished=finished,
        grant_id=grant_id,
        their_words=their_words,
    )


@dataclass(frozen=True)
class _TurnSpec:
    user: AuthenticatedUser
    source: ConversationSource
    mode: Literal["interactive", "background"]
    query: str
    texts: list[str]
    pinned: UserMessage | None
    fired: WorkflowRun | None
    user_preferences: dict[str, object] | None
    writing_style: dict[str, object] | None


async def _booked_and_config(
    claim: StepClaim, batch: Batch, inputs: _TurnInputs, spec: _TurnSpec
) -> tuple[Booking, AgentRunnableConfig]:
    answered = spec.fired.trigger.answered_in_their_words if spec.fired else None
    booked = await booking_of_turn(claim, batch, inputs.finished)
    config = await build_agent_config(
        identity=AgentIdentity(
            conversation_id=claim.conversation_id,
            user=agent_user_context(spec.user),
            agent_name=_COMMS_AGENT,
        ),
        lane=AgentLane(role=AgentRole.COMMS),
        turn=AgentTurn(
            selected_tool=spec.pinned.selected_tool if spec.pinned else None,
            tool_category=spec.pinned.tool_category if spec.pinned else None,
            active_todo_id=inputs.todo_id,
            execution_mode=spec.mode,
            source=spec.source.value,
            user_messages=(
                list(inputs.their_words.typed)
                if spec.fired
                else recent_user_messages(inputs.before, spec.texts)
            ),
            recent_conversation=(
                list(inputs.their_words.chat)
                if spec.fired
                else recent_conversation(inputs.before, spec.texts)
            ),
            answered=answered,
            user_request=spec.query,
            user_preferences=spec.user_preferences,
            writing_style=spec.writing_style,
            workflow_id=spec.fired.workflow.id if spec.fired else None,
            job=booked.job,
            presence=inputs.presence,
        ),
    )
    return booked, config


async def build_comms_turn(claim: StepClaim, batch: Batch) -> CommsTurn:
    """Build the config and turn context of an attempt on batch, the way a live chat turn builds them."""
    said = [logged.entry for logged in batch.waking if isinstance(logged.entry, UserMessage)]
    fired = _workflow_run(batch)
    analytics = _analytics(said, fired)
    inputs = await _gather_turn_inputs(claim, batch, said, fired)
    # Bound here, not by the caller: the sweep that resumes an unanswered turn runs as the worker.
    with analytics_context(analytics):
        texts = [message.text for message in said]
        query = (
            WORKFLOW_RUN_REQUEST.format(title=fired.workflow.title) if fired else "\n\n".join(texts)
        )
        user, mode = (
            (inputs.user.with_timezone(fired.timezone), "background")
            if fired is not None
            else (inputs.user, "interactive")
        )
        # A background or workflow conversation has no surface of its own: its reply is sent on
        # to wherever the user is reached, the same target delivery uses.
        source = inputs.chat or proactive_surface(await resolve_proactive_target(claim.user_id))
        pinned = next((message for message in reversed(said) if message.selected_tool), None)
        if said:
            schedule_last_active_touch(claim.user_id, claim.conversation_id)
        user_preferences, writing_style = onboarding_preferences(user.onboarding)
        spec = _TurnSpec(
            user=user,
            source=source,
            mode=mode,
            query=query,
            texts=texts,
            pinned=pinned,
            fired=fired,
            user_preferences=user_preferences,
            writing_style=writing_style,
        )
        context, (booked, config), decided, delivery = await asyncio.gather(
            build_turn_context(
                query,
                MessageScope(
                    user_id=claim.user_id,
                    user_name=user.name,
                    user_dict=user,
                    conversation_id=claim.conversation_id,
                    source=source,
                    active_todo_id=inputs.todo_id,
                    execution_mode=mode,
                    presence=inputs.presence,
                    opens_thread=batch.start == 1,
                ),
            ),
            _booked_and_config(claim, batch, inputs, spec),
            _decided_note(claim, inputs.finished),
            _delivery_note(claim, batch, source),
        )
        configurable = cast(AgentConfigurable, config[CONF])
        configurable["conversation_step"] = step_turn_ref(claim, batch)
        configurable["reports_automation"] = inputs.chat is None
        configurable["booked_request_id"] = booked.request_id
        # Whoever spoke last, a turn in a conversation an app opened serves that app's asks.
        if inputs.grant_id:
            configurable["connected_app_grant_id"] = inputs.grant_id
        if fired is not None:
            _stamp_workflow_run(configurable, fired)
        else:
            # The attempt's run identity: the HIL gate files approvals under it, and the work
            # it dispatches collects its cards and takes its Stop under it.
            configurable["stream_id"] = str(uuid4())
        return CommsTurn(
            config=config,
            opening=[*context.chain, *(m for m in (context.presence,) if m is not None)],
            closing=[*decided, *delivery, context.clock],
            analytics=analytics,
            run_started=AgentRunStarted(
                agent="comms",
                mode=mode,
                conversation_id=claim.conversation_id,
                trigger_type=fired.trigger.type if fired else None,
                source=source.value,
            ),
            state={
                "query": query,
                "intent": query,
                "memory_user_id": claim.user_id,
                "conversation_id": claim.conversation_id,
                "integration_usernames": {},
                **({"active_todo_id": inputs.todo_id} if inputs.todo_id else {}),
            },
        )


async def _finished_work(claim: StepClaim, batch: Batch) -> list[FinishedWork]:
    """Return the finished work the batch reports, oldest first."""
    seqs = {logged.seq for logged in batch.waking if isinstance(logged.entry, WorkFinished)}
    if not seqs:
        return []
    state = await runtime_ports().log.state(claim.conversation_id, claim.user_id)
    return [work for work in state.finished_work if work.seq in seqs]


async def _decided_note(claim: StepClaim, finished: Sequence[FinishedWork]) -> list[AnyMessage]:
    """Tell a reply how its finished work's requests were settled, so it never asks them again or calls a skipped one done."""
    lines = [
        DECIDED_APPROVAL_LINE.format(summary=row.summary, settled=SETTLED_AS[row.outcome])
        for row in await settled_asks(claim.conversation_id, claim.user_id, finished)
        if row.outcome is not None
    ]
    if not lines:
        return []
    return [HumanMessage(content=DECIDED_APPROVALS_NOTE.format(decisions="\n".join(lines)))]


async def _delivery_note(
    claim: StepClaim, batch: Batch, source: ConversationSource
) -> list[AnyMessage]:
    """Tell a reply that reports finished work how to deliver it.

    A todo's run is written up by its note, a workflow's result is told it is all the user gets, and work
    read in the app is told which of its cards are already on the screen.
    """
    finished = [logged.entry for logged in batch.waking if isinstance(logged.entry, WorkFinished)]
    if not finished:
        return []
    reported = await todo_runs_reported(
        runtime_ports().log, claim.conversation_id, claim.user_id, batch
    )
    if reported:
        return [HumanMessage(content=await write_up_note(run)) for _work, run in reported]
    if await conversation_repository.is_workflow_execution(claim.conversation_id):
        return [HumanMessage(content=PLATFORM_DELIVERY_NOTE)]
    files: list[AnyMessage] = [
        HumanMessage(content=note) for work in finished if (note := work_files_note(work))
    ]
    if source in BOT_CONVERSATION_SOURCES or source in UNRENDERED_SOURCES:
        return files
    cards: list[AnyMessage] = [
        HumanMessage(content=note) for work in finished if (note := work_cards_note(work))
    ]
    return files + cards


def _workflow_run(batch: Batch) -> WorkflowRun | None:
    """Return the workflow run a batch answers; a fire is always batched alone."""
    first = batch.waking[0].entry
    return first.run if isinstance(first, WorkflowFired) else None


def _stamp_workflow_run(configurable: AgentConfigurable, run: WorkflowRun) -> None:
    """Carry the fire onto the run: its record, and how its result is delivered.

    The executor inherits all of it; its tool calls land in the run record keyed by the execution id.
    """
    configurable["stream_id"] = run.execution_id
    configurable["workflow_id"] = run.workflow.id
    configurable["workflow_title"] = run.workflow.title
    configurable["workflow_delivery"] = run.trigger.workflow_delivery
    configurable["workflow_message_class"] = message_class(
        isinstance(run.trigger.quiet_hours, QuietHoursBypass)
    )
    configurable["playbook_fallback"] = run.trigger.playbook_fallback
    configurable["approval_ticket"] = run.trigger.approval_ticket


def _analytics(said: list[UserMessage], fired: WorkflowRun | None) -> AnalyticsContext:
    """Return who caused the attempt: the user who spoke last, the workflow's fire, else the work itself."""
    if said:
        return spoken_context(said[-1])
    if fired is not None:
        return AnalyticsContext(attribution=fired.attribution)
    return UNPROMPTED


async def _chat_surface(claim: StepClaim, said: list[UserMessage]) -> ConversationSource | None:
    """Return the chat surface the reply is read on, which picks its prompt; None when no chat asked for it.

    The newest message's, else the conversation's own.
    """
    if said:
        return said[-1].surface
    stored = await conversation_repository.get_source(claim.conversation_id, user_id=claim.user_id)
    if stored is None:
        raise not_found(claim.conversation_id)
    return stored if stored in USER_CHAT_SOURCES else None
