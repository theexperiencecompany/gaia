"""The production turn of a comms attempt: its run config and the system prompt, context and clock around its inputs."""

from collections.abc import Sequence
from typing import cast
from uuid import uuid4

from langchain_core.messages import AnyMessage, HumanMessage
from langgraph.constants import CONF

from app.agents.core.messages import MessageScope, build_turn_context
from app.agents.llm.lane import AgentRole
from app.constants.chat import (
    BOT_CONVERSATION_SOURCES,
    UNRENDERED_SOURCES,
    USER_CHAT_SOURCES,
    ConversationSource,
)
from app.constants.conversation import (
    DECIDED_APPROVAL_LINE,
    DECIDED_APPROVALS_NOTE,
)
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.tasks import task_repository
from app.helpers.agent_helpers import (
    AgentIdentity,
    AgentLane,
    AgentTurn,
    build_agent_config,
    recent_conversation,
    recent_user_messages,
)
from app.models.agent_config import AgentConfigurable
from app.models.agent_models import agent_user_context
from app.models.conversation_log_models import (
    Batch,
    FinishedWork,
    StepClaim,
    TodoRun,
    UserMessage,
    WorkFinished,
)
from app.services.conversation.comms_input import work_cards_note, work_files_note
from app.services.conversation.comms_runner import CommsTurn, step_turn_ref
from app.services.conversation.log_store_base import not_found
from app.services.conversation.reply_analytics import UNPROMPTED, spoken_context
from app.services.conversation.request_booking import booking_of_turn
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.todo_wake import todo_runs_reported
from app.services.conversation.turns_before import turns_before
from app.services.conversation.workspace import schedule_last_active_touch
from app.services.delivery.chat_channel import proactive_surface, resolve_proactive_target
from app.services.delivery.presence import presence_before
from app.services.tasks.engine.delivering import write_up_note
from app.utils.auth_utils import require_owner
from app.utils.user_preferences_utils import onboarding_preferences
from shared.py.analytics.catalog.agents import AgentRunStarted
from shared.py.analytics.context import AnalyticsContext, analytics_context

_COMMS_AGENT = "comms_agent"


async def build_comms_turn(claim: StepClaim, batch: Batch) -> CommsTurn:
    """Build the config and turn context of an attempt on batch, the way a live chat turn builds them."""
    user = await require_owner(claim.user_id)
    said = [logged.entry for logged in batch.waking if isinstance(logged.entry, UserMessage)]
    analytics = _analytics(said)
    # Bound here, not by the caller: the sweep that resumes an unanswered turn runs as the worker.
    with analytics_context(analytics):
        texts = [message.text for message in said]
        query = "\n\n".join(texts)
        chat = await _chat_surface(claim, said)
        # A task's conversation has no surface of its own: its reply is sent on to wherever the
        # user is reached, the same target delivery uses.
        source = chat or proactive_surface(await resolve_proactive_target(claim.user_id))
        pinned = next((message for message in reversed(said) if message.selected_tool), None)
        # Work that finished with no one asking switched no surface, so it gets no presence note.
        presence = await presence_before(claim.user_id, said[-1]) if said else None
        if said:
            schedule_last_active_touch(claim.user_id, claim.conversation_id)
        todo_id = await conversation_repository.get_task_id(
            claim.conversation_id, user_id=claim.user_id
        )
        context = await build_turn_context(
            query,
            MessageScope(
                user_id=claim.user_id,
                user_name=user.name,
                user_dict=user,
                conversation_id=claim.conversation_id,
                source=source,
                active_task_id=todo_id,
                execution_mode="interactive",
                presence=presence,
                opens_thread=batch.start == 1,
            ),
        )
        user_preferences, writing_style = onboarding_preferences(user.onboarding)
        # What the HIL judge reads the batch in: the user's earlier turns ("draft it" before
        # "send it") and the replies they were shown.
        before = await turns_before(
            runtime_ports().log, claim.conversation_id, claim.user_id, batch.start
        )
        finished = await _finished_work(claim, batch)
        booked = await booking_of_turn(claim, batch, finished)
        config = await build_agent_config(
            identity=AgentIdentity(
                conversation_id=claim.conversation_id,
                user=agent_user_context(user),
                agent_name=_COMMS_AGENT,
            ),
            lane=AgentLane(role=AgentRole.COMMS),
            turn=AgentTurn(
                selected_tool=pinned.selected_tool if pinned else None,
                tool_category=pinned.tool_category if pinned else None,
                active_task_id=todo_id,
                execution_mode="interactive",
                source=source.value,
                user_messages=recent_user_messages(before, texts),
                recent_conversation=recent_conversation(before, texts),
                user_request=query,
                user_preferences=user_preferences,
                writing_style=writing_style,
                job=booked.job,
                presence=presence,
            ),
        )
        configurable = cast(AgentConfigurable, config[CONF])
        configurable["conversation_step"] = step_turn_ref(claim, batch)
        configurable["reports_automation"] = chat is None
        configurable["booked_request_id"] = booked.request_id
        # Whoever spoke last, a turn in a conversation an app opened serves that app's asks.
        if grant_id := await conversation_repository.connected_app_grant_id(
            claim.conversation_id, user_id=claim.user_id
        ):
            configurable["connected_app_grant_id"] = grant_id
        # The attempt's run identity: the HIL gate files approvals under it, and the work
        # it dispatches collects its cards and takes its Stop under it.
        configurable["stream_id"] = str(uuid4())
        return CommsTurn(
            config=config,
            opening=[*context.chain, *(m for m in (context.presence,) if m is not None)],
            closing=[
                *await _decided_note(finished),
                *await _delivery_note(claim, batch, source),
                context.clock,
            ],
            analytics=analytics,
            run_started=AgentRunStarted(
                agent="comms",
                mode="interactive",
                conversation_id=claim.conversation_id,
                source=source.value,
            ),
            state={
                "query": query,
                "intent": query,
                "memory_user_id": claim.user_id,
                "conversation_id": claim.conversation_id,
                "integration_usernames": {},
                **({"active_task_id": todo_id} if todo_id else {}),
            },
        )


async def _finished_work(claim: StepClaim, batch: Batch) -> list[FinishedWork]:
    """Return the finished work the batch reports, oldest first."""
    seqs = {logged.seq for logged in batch.waking if isinstance(logged.entry, WorkFinished)}
    if not seqs:
        return []
    state = await runtime_ports().log.state(claim.conversation_id, claim.user_id)
    return [work for work in state.finished_work if work.seq in seqs]


async def _decided_note(finished: Sequence[FinishedWork]) -> list[AnyMessage]:
    """Tell a reply which of its finished work's requests the user already answered, so it never asks them again."""
    decided = [approval_id for work in finished for approval_id in work.decided_approvals]
    rows = [await approval_ledger_repository.get_by_approval_id(approval) for approval in decided]
    lines = [
        DECIDED_APPROVAL_LINE.format(summary=row.summary, outcome=row.outcome)
        for row in rows
        if row is not None and row.outcome is not None
    ]
    if not lines:
        return []
    return [HumanMessage(content=DECIDED_APPROVALS_NOTE.format(decisions="\n".join(lines)))]


async def _delivery_note(
    claim: StepClaim, batch: Batch, source: ConversationSource
) -> list[AnyMessage]:
    """Tell a reply that reports finished work how to deliver it.

    A task's run is written up by its note, and work read in the app is told which of its cards
    are already on the screen.
    """
    finished = [logged.entry for logged in batch.waking if isinstance(logged.entry, WorkFinished)]
    if not finished:
        return []
    reported = await todo_runs_reported(
        runtime_ports().log, claim.conversation_id, claim.user_id, batch
    )
    if reported:
        return [
            HumanMessage(content=await _write_up_note(claim.user_id, run))
            for _work, run in reported
        ]
    files: list[AnyMessage] = [
        HumanMessage(content=note) for work in finished if (note := work_files_note(work))
    ]
    if source in BOT_CONVERSATION_SOURCES or source in UNRENDERED_SOURCES:
        return files
    cards: list[AnyMessage] = [
        HumanMessage(content=note) for work in finished if (note := work_cards_note(work))
    ]
    return files + cards


async def _write_up_note(user_id: str, run: TodoRun) -> str:
    """Return how the report of a task's run is written."""
    task = await task_repository.get(run.todo_id, user_id=user_id)
    if task is None:
        raise LookupError(f"task {run.todo_id} was deleted while its run was being reported")
    return await write_up_note(run, task)


def _analytics(said: list[UserMessage]) -> AnalyticsContext:
    """Return who caused the attempt: the user who spoke last, else the work itself."""
    if said:
        return spoken_context(said[-1])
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
