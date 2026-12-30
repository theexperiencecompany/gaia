"""Shared logic for subagent invocation, used by delegation.py and executor_tool.py."""

import asyncio
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import Enum
import json
import re
import time
from typing import Any, NamedTuple, TypedDict, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.messages.ai import UsageMetadata
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphRecursionError
from langgraph.types import StateSnapshot

from app.agents.context.assemble import assemble_context, section_digest
from app.agents.context.presence_note import presence_note_message
from app.agents.context.section_context import SectionContext, SectionScope
from app.agents.context.slots import (
    APP_GUIDE_MARKER,
    SECTION_DEDUPE_MARKER,
    SECTION_DIGEST_MARKER,
    TODO_GUIDE_APP_ID,
    TODO_GUIDE_DEDUPE_KEY,
)
from app.agents.context.tiers import AgentTier
from app.agents.core.agent_utils import IntegrationMetadata, StreamWriterCallable
from app.agents.core.background.run_stop import stop_requested
from app.agents.core.background.session import claim_tool_output, note_tool_output_owner
from app.agents.core.background.subagent_channel import SubagentCancel
from app.agents.core.delegation_window import asks_for_playbook
from app.agents.core.graph_manager import (
    CompiledAgentGraph,
    GraphManager,
    GraphUnavailableError,
)
from app.agents.core.held_replies import HeldReplies
from app.agents.core.interruption import record_interruption
from app.agents.core.run_progress import StallSignal, stuck_cycle, turn_signature
from app.agents.core.run_watcher import RunWatcher, WatchAction, WatchState, watcher_for
from app.agents.core.stream_utils import extract_tool_entries_from_update
from app.agents.core.subagents.call_record import tool_call_failed
from app.agents.core.subagents.integration_activation import (
    OpeningPreloadResult,
    opens_the_thread,
    preload_connected_opening,
    still_active,
)
from app.agents.core.subagents.registry import get_subagent_by_id, providers_named_in
from app.agents.llm.lane import AgentRole, dev_option
from app.agents.llm.multimodal import extract_text_content
from app.agents.llm.reasoning import extract_reasoning_delta
from app.agents.prompts.delegation_prompts import SUBAGENT_NARRATION_ONLY_RESULT
from app.agents.prompts.todo_prompts import TODO_SYSTEM_PROMPT
from app.agents.prompts.tools_by_name import (
    ARTIFACT_TOOL_NAMES,
    BROWSER_ENTRY_TOOL_NAMES,
    DEVICE_TOOL_NAMES,
    NOTIFICATION_TOOL_NAMES,
    READ_BATCH_TOOL_NAMES,
    TRACKED_TODO_TOOL_NAMES,
    WORKFLOW_TOOL_NAMES,
)
from app.agents.prompts.workflow_prompts import (
    WORKFLOW_DELIVERY_SECTIONS,
)
from app.agents.tools.todo_tools import open_todos
from app.agents.tools.webpage_tool import SECRET_CREDENTIAL_RE
from app.config.langfuse import emit_finish_observation
from app.constants.agents import (
    DONE_EVIDENCE_RULE,
    LAST_ACTION_RULE,
    NO_ANSWER_NOTICE,
    PLAYBOOK_CHECK_TAG,
    PLAYBOOK_TOOL_NAMES,
    RUN_STALLED_NOTICE,
    TIME_HORIZON_BRIEF,
    AgentTag,
    wrap_agent_payload,
)
from app.constants.general import (
    EXECUTOR_INTEGRATION_ID,
    EXECUTOR_THREAD_PREFIX,
    RUN_ENDING_TOOLS,
)
from app.constants.graphs import GraphName
from app.constants.llm import (
    EXECUTOR_SEGMENT_STEPS,
    LOOP_GUARD_PROGRESS_KWARG,
    LOOP_GUARD_SIGNAL_KWARG,
    NO_PROGRESS_SEGMENTS,
    STOP_ANSWER_METADATA_KEY,
    OpenRouterEffort,
)
from app.constants.log_tags import LogTag
from app.core.shutdown_signal import shutdown_requested
from app.db.redis import redis_cache
from app.helpers.agent_helpers import AgentIdentity, AgentLane, AgentThread, build_agent_config
from app.helpers.message_helpers import (
    build_current_time_message,
    create_system_message,
    format_files_list,
)
from app.models.agent_config import AgentConfigurableView
from app.models.agent_models import (
    AgentConfigurable,
    AgentRunnableConfig,
    AgentUserContext,
    StreamChunkMetadata,
    agent_configurable,
    run_analytics_context,
)
from app.models.message_models import FileData
from app.models.ownership_models import ExecutorIntent
from app.models.stream_events import ReasoningPayload, ToolOutputPayload
from app.override.langgraph_bigtool.utils import NUDGE_CONTINUE_NODE, State
from app.services.conversation.quiet_thread import cache_expired, stale_executor_history
from app.services.files import FileService
from app.services.integrations.integration_status import get_live_connected_integration_ids
from app.services.latency_metrics import observe_subagent_run
from app.utils.tool_events import normalize_custom_event
from shared.py.wide_events import log


def _finish_task_result(chunk: ToolMessage) -> str | None:
    """Return a run-ending chunk's textual content, or None for any other tool result.

    finish_task carries the final answer in its return value, and ask_user the question
    the run waits on, so the parent handoff returns it. A refused one is an error and answers nothing.
    """
    if (
        chunk.name in RUN_ENDING_TOOLS
        and chunk.status != "error"
        and isinstance(chunk.content, str)
    ):
        return chunk.content
    return None


class _MessagesChannel(TypedDict, total=False):
    """The messages channel of a State update or snapshot; its other channels ride along unread."""

    messages: list[AnyMessage]


class _SpawnCallArgs(TypedDict, total=False):
    """The spawn_subagent arguments the watcher reads."""

    task: str


class _FinishCallArgs(TypedDict, total=False):
    """The finish_task arguments telemetry reads."""

    outcome: str


class SubagentInitialState(TypedDict, total=False):
    """The State channels a subagent run is seeded with; the graph fills in the rest."""

    messages: list[AnyMessage | RemoveMessage]
    todos: list[object]
    intent: str | None
    integration_usernames: dict[str, str]
    selected_tool_ids: list[str]
    opens_with: list[str]


@dataclass(frozen=True)
class SubagentOutcome:
    """One graph run's result: its text, or that the user stopped it.

    run_messages are THIS run's tool-bearing messages captured off the
    stream — the agent node's AIMessages (complete tool_calls) and the
    ToolMessages answering them. Workflow handoffs render them into the call
    record the executor transcribes playbook steps from (see call_record).
    """

    text: str
    run_messages: tuple[AnyMessage, ...] = ()
    stopped: bool = False
    #: False when the run ended without an answer; text then says nothing confirms the work.
    answered: bool = True
    #: True when the run stopped making progress and was wound down to its report.
    stalled: bool = False
    #: True when its time slot ended between two steps: its checkpoint continues it.
    paused: bool = False
    #: Run-watcher counters: turns span pauses (a resume seeds from its checkpoint).
    turns: int = 0
    segments: int = 0
    spawns: int = 0
    checkins: int = 0
    watch_cut: str | None = None


def subagent_row_id(tool_call_id: str) -> str:
    """Derive a UI subagent-row id that stays STABLE across replays of the same call.

    From tool_call_id (unique per generation, stable in the checkpoint), so a
    paused-and-resumed subagent reuses its row instead of orphaning it and
    emitting a duplicate. A blank id (defensive only) falls back to a fresh uuid.
    """
    if not tool_call_id:
        return str(uuid4())
    return str(uuid5(NAMESPACE_URL, f"subagent_row:{tool_call_id}"))


# eq/repr stay off: instances are compared and printed by identity (a generated
# repr would dump the whole message history in `initial_state`), and __hash__ must
# survive for anything holding a context in a set.
@dataclass(eq=False, repr=False)
class SubagentExecutionContext:
    """Container for all data needed to execute a subagent."""

    subagent_graph: CompiledAgentGraph
    agent_name: str
    config: AgentRunnableConfig
    configurable: AgentConfigurable
    integration_id: str
    #: What the run's thread starts from; None continues the run its checkpoint holds.
    initial_state: SubagentInitialState | None
    user_id: str | None = None
    stream_id: str | None = None
    #: The stream of the turn that dispatched a background run onto its own
    #: stream: a Stop on that turn stops the run too.
    parent_stream_id: str | None = None
    #: time.monotonic() past which the run pauses at its next step, for a fresh job to continue.
    slot_ends_at: float | None = None
    #: A stop of this process ends the slot too: a fresh job elsewhere continues the run.
    slot_ends_with_process: bool = False


@dataclass(frozen=True)
class ThreadSeed:
    """What a worker tier's opening thread is seeded from.

    The tier, the run's configurable, and the identifiers context sections retrieve against.
    """

    tier: AgentTier
    configurable: AgentConfigurable
    user_id: str | None = None
    subagent_id: str | None = None
    retrieval_query: str | None = None
    skill_integration_ids: tuple[str, ...] = ()
    #: The comms turn's request this thread serves; see SectionContext.request_query.
    request_query: str | None = None


async def build_initial_messages(
    *,
    system_message: SystemMessage,
    agent_name: str,
    task: str,
    seed: ThreadSeed,
) -> list[AnyMessage]:
    """Seed a worker tier's thread: static prompt, context, the task, then the clock.

    system_message must be STATIC (no per-user/per-time content) so the cache
    prefix stays shared across users. seed.retrieval_query defaults to task, but
    callers pass the unenhanced task when task carries hints that would pollute search.
    """
    configurable: AgentConfigurable = seed.configurable
    tier, user_id, subagent_id, retrieval_query = (
        seed.tier,
        seed.user_id,
        seed.subagent_id,
        seed.retrieval_query,
    )

    log.set(agent_prep={"agent_name": agent_name, "task_length": len(task)})

    section_context = SectionContext.from_configurable(
        tier,
        configurable,
        SectionScope(
            query=retrieval_query if retrieval_query is not None else task,
            request_query=seed.request_query,
            user_id=user_id,
            subagent_id=subagent_id,
            skill_integration_ids=seed.skill_integration_ids,
        ),
    )
    assembled, note = await asyncio.gather(
        assemble_context(section_context),
        _executor_presence_note(section_context, configurable),
    )

    # Current time rides in a HumanMessage so the system_instruction prefix
    # stays stable — minute ticks would otherwise reset the cache boundary
    # at whatever byte position the timestamp occupies.
    time_message = build_current_time_message(
        user_timezone=configurable.get("user_timezone"),
    )

    return [
        system_message,
        *assembled.messages(),
        *([note] if note is not None else []),
        HumanMessage(
            content=task,
            additional_kwargs={"visible_to": {agent_name}},
        ),
        time_message,
    ]


async def _executor_presence_note(
    ctx: SectionContext, configurable: AgentConfigurable
) -> HumanMessage | None:
    """Return the executor's surface-change note; every other worker tier gets none."""
    if ctx.tier is not AgentTier.EXECUTOR:
        return None
    return await presence_note_message(
        ctx.user_id,
        configurable.get("presence"),
        ctx.source,
        ctx.execution_mode,
        # Comms voices the result and gets the first-turn note itself.
        opens_thread=False,
        entry_surface=run_analytics_context(configurable).attribution.surface,
    )


@dataclass
class _StreamRun:
    """One drive of execute_subagent_stream: its emitters and its running state.

    Mutable and passed by reference to the per-stream-mode handlers, so the loop
    keeps a single copy of the state every branch accumulates into.
    """

    ctx: SubagentExecutionContext
    stream_writer: StreamWriterCallable | None
    integration_metadata: IntegrationMetadata | None
    subagent_id: str | None
    #: The finish_task return value, which is the answer over anything the run said.
    finish_result: str | None = None
    #: A stop's text (the budget wall, a browser run's stop): it answers in place of a model, so no token streams it.
    stop_answer: str | None = None
    held: HeldReplies = field(default_factory=HeldReplies)
    emitted_tool_calls: set[str] = field(default_factory=set)
    tool_started_at: dict[str, float] = field(default_factory=dict)
    tool_ran: bool = False
    run_messages: list[AnyMessage] = field(default_factory=list)
    #: This run's tool results the loop guard stamped as progress, across its segments.
    progress: int = 0
    #: The model turns of the run, as turn_signature names them.
    turns: list[str] = field(default_factory=list)
    #: Where the running segment's turns start in turns: a cycle is looked for within one segment.
    segment_start: int = 0
    #: Whether the latest model turn called work tools (excluding run-ending calls) for slot-pause checks.
    turn_continues: bool = False
    #: Whether the latest model turn still has unanswered tool_calls in the checkpoint.
    has_pending_tools: bool = False
    #: The latest signal the loop guard stamped on one of its results.
    signal: StallSignal | None = None
    #: Input tokens the run's model calls reported, across its segments.
    input_tokens: int = 0
    #: The run's own thread, which build_agent_config stamps on every chunk its model streams.
    thread_id: str | None = field(init=False)

    def __post_init__(self) -> None:
        self.thread_id = AgentConfigurableView.model_validate(self.ctx.configurable).thread_id

    @property
    def complete_message(self) -> str:
        """What the run answered: finish_task's result, a stop answered in place of a model, else the replies that called no tool."""
        if self.finish_result is not None:
            return self.finish_result
        if self.stop_answer is not None:
            return self.stop_answer
        return self.held.reply_text()


def _process_messages_payload(
    run: _StreamRun,
    # "messages"-mode payloads are always (message chunk, metadata); the driver
    # holds them as `object` only because the shape varies per stream mode.
    payload: tuple[BaseMessage, StreamChunkMetadata],
) -> None:
    """Handle one "messages"-mode stream event.

    Emits tool_output for ToolMessages, gated by claim_tool_output: a nested
    subagent's chunks carry the SAME run metadata as ours, so ungated it would
    double-render the result — the claim goes to whichever run announced the call.
    """
    metadata: StreamChunkMetadata
    chunk, metadata = payload
    if metadata.get("silent"):
        return

    # A spawned subagent's chunks share this stream: its reply and finish_task are its own.
    nested = metadata.get("agent_thread_id", run.thread_id) != run.thread_id

    if chunk and isinstance(chunk, AIMessageChunk):
        if not nested:
            run.held.hold(chunk, metadata)

        # Stream reasoning token by token, carrying subagent_id for step nesting
        # (empty for non-reasoning models). Deltas are per chunk; the stream
        # writer coalesces them for the persistence collector, never for publish.
        if run.stream_writer:
            reasoning_delta = extract_reasoning_delta(chunk)
            if reasoning_delta:
                reasoning_payload = ReasoningPayload(
                    content=reasoning_delta, subagent_id=run.subagent_id
                )
                run.stream_writer({"reasoning": reasoning_payload.model_dump(exclude_none=True)})

    # Emit tool_output when ToolMessage arrives. Text-extract block content so
    # inline media (base64 image blocks) never streams to the frontend.
    elif chunk and isinstance(chunk, ToolMessage):
        content_str = extract_text_content(chunk.content)
        if not nested and (finish_result := _finish_task_result(chunk)) is not None:
            run.finish_result = finish_result
        if not nested and chunk.additional_kwargs.get(LOOP_GUARD_PROGRESS_KWARG):
            run.progress += 1
        if not nested and (signal := chunk.additional_kwargs.get(LOOP_GUARD_SIGNAL_KWARG)):
            run.signal = StallSignal(signal)
        if run.stream_writer and claim_tool_output(
            run.ctx.stream_id or "", chunk.tool_call_id, run.subagent_id
        ):
            started = run.tool_started_at.pop(chunk.tool_call_id, None)
            duration_ms = (
                max(0, round((time.perf_counter() - started) * 1000))
                if started is not None
                else None
            )
            tool_output_payload = ToolOutputPayload.of_message(
                chunk.tool_call_id,
                content_str,
                chunk.artifact,
                run.subagent_id,
                duration_ms=duration_ms,
                failed=tool_call_failed(chunk),
            )
            run.stream_writer({"tool_output": tool_output_payload.model_dump(exclude_none=True)})


def _note_stop_answer(run: _StreamRun, messages: Sequence[AnyMessage]) -> None:
    """Keep a stop's text (the budget wall, a browser run's stop): it answers in place of a model, so no token streams it."""
    for msg in messages:
        if isinstance(msg, AIMessage) and msg.response_metadata.get(STOP_ANSWER_METADATA_KEY):
            run.stop_answer = extract_text_content(msg.content)


def _note_turn(run: _StreamRun, messages: Sequence[AnyMessage]) -> None:
    """Count the model turn this agent update ends on, and note whether the run works on past it."""
    turn = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
    if turn is None:
        return
    if turn.usage_metadata:
        usage: UsageMetadata = turn.usage_metadata
        run.input_tokens += usage["input_tokens"]
    run.turns.append(turn_signature(turn))
    calls: list[ToolCall] = turn.tool_calls
    run.has_pending_tools = bool(calls)
    # An ending beside the last actions ends the run with them, so a pause never splits the two.
    run.turn_continues = bool(calls) and not any(call["name"] in RUN_ENDING_TOOLS for call in calls)


def _segment_cycle(run: _StreamRun) -> StallSignal | None:
    return stuck_cycle(run.turns[run.segment_start :])


def _spawn_tasks(run: _StreamRun) -> list[str]:
    """Collect the tasks this run delegated, for the watcher's repeat detection."""
    tasks: list[str] = []
    for message in run.run_messages:
        if not isinstance(message, AIMessage):
            continue
        calls: list[ToolCall] = message.tool_calls
        for call in calls:
            if call["name"] == "spawn_subagent":
                spawn_args: _SpawnCallArgs = cast(_SpawnCallArgs, call["args"])
                task = spawn_args.get("task")
                if isinstance(task, str):
                    tasks.append(task)
    return tasks


def _finish_call(run: _StreamRun) -> tuple[str, str] | None:
    """Return the outcome and call id this run last declared to finish_task."""
    selected: ToolCall | None = None
    for message in run.run_messages:
        if not isinstance(message, AIMessage):
            continue
        calls: list[ToolCall] = message.tool_calls
        for call in calls:
            if call["name"] == "finish_task":
                selected = call
    if selected is None:
        return None
    finish_args: _FinishCallArgs = cast(_FinishCallArgs, selected["args"])
    outcome: object = finish_args.get("outcome")
    if not isinstance(outcome, str):
        return None
    call_id = selected["id"]
    return outcome, call_id if isinstance(call_id, str) else ""


def _emit_finish_span(run: _StreamRun) -> None:
    """Record this run's finish_task (or its refusal) as its own trace span.

    Refusal is read from the selected call's own result, matched by call id:
    a later ask_user also lands in finish_result and would hide the refusal.
    """
    selected = _finish_call(run)
    if selected is None:
        return
    outcome, call_id = selected
    result = next(
        (
            message
            for message in run.run_messages
            if isinstance(message, ToolMessage) and message.tool_call_id == call_id
        ),
        None,
    )
    root_request_id = AgentConfigurableView.model_validate(run.ctx.configurable).root_request_id
    emit_finish_observation(
        outcome=outcome,
        refused=result is None or result.status == "error",
        agent_name=run.ctx.agent_name,
        trace_seed=root_request_id if isinstance(root_request_id, str) else None,
    )


def _checkin_state(prompt: str) -> SubagentInitialState:
    """Frame a check-in as an internal instruction, never a new user request."""
    message = HumanMessage(content=wrap_agent_payload(AgentTag.RUN_CHECKIN, prompt))
    return {"messages": [message]}


async def _process_updates_payload(run: _StreamRun, payload: dict[str, object]) -> None:
    """Handle one "updates"-mode stream event: emit tool_data for the agent node's calls."""
    for node_name, state_update in payload.items():
        if node_name == "tools":
            run.has_pending_tools = False
        if node_name == NUDGE_CONTINUE_NODE:
            # A nudge rejected whatever the run said or finished with so far.
            run.held.supersede()
            run.finish_result = None
        # Only emit tool_data from the LLM ("agent") node — pre-model hooks
        # produce "updates" events with historical AIMessages from previous
        # checkpoint runs, and emitting those would replay stale tool cards.
        if node_name != "agent":
            continue
        # The agent node's update is the one place this run's complete
        # tool_calls (exact names + args) appear — "messages" mode only
        # streams them as partial chunks. Captured for the call record.
        if isinstance(state_update, dict):
            agent_update: _MessagesChannel = cast(_MessagesChannel, state_update)
            _note_stop_answer(run, agent_update.get("messages", []))
            _note_turn(run, agent_update.get("messages", []))
            announcing = [
                msg for msg in agent_update.get("messages", []) if getattr(msg, "tool_calls", None)
            ]
            run.run_messages.extend(announcing)
            for msg in announcing:
                if isinstance(msg, AIMessage):
                    run.held.mark_announced(msg)
        # Use shared helper to extract and format tool entries
        entries = await extract_tool_entries_from_update(
            state_update=state_update,
            emitted_tool_calls=run.emitted_tool_calls,
            integration_metadata=run.integration_metadata,
            user_id=run.ctx.user_id,
        )
        for tc_id, tool_entry in entries:
            # Announcing the call is what claims its result: "messages" mode
            # will replay this ToolMessage into the outer run's stream too.
            note_tool_output_owner(run.ctx.stream_id or "", tc_id, run.subagent_id)
            run.tool_started_at[tc_id] = time.perf_counter()
            if run.stream_writer:
                chunk_data: dict[str, Any] = {"tool_data": tool_entry}
                if run.subagent_id:
                    chunk_data["tool_data"] = {**tool_entry, "subagent_id": run.subagent_id}
                run.stream_writer(chunk_data)


def _finalize_run(run: _StreamRun) -> SubagentOutcome:
    """Return the outcome a drained stream produced."""
    if not run.complete_message:
        log.warning("subagent_ended_without_answer", subagent_name=run.ctx.agent_name)
        return SubagentOutcome(
            text=NO_ANSWER_NOTICE.format(name=f"The {run.ctx.agent_name} run"),
            run_messages=tuple(run.run_messages),
            answered=False,
        )

    # A worker that only narrated did no work: say so, so its delegator re-issues it.
    # The executor is nobody's delegate; its words are its answer (collection runs report).
    if (
        run.ctx.integration_id != EXECUTOR_INTEGRATION_ID
        and run.stop_answer is None
        and not run.tool_ran
        and not run.emitted_tool_calls
    ):
        log.warning("subagent_returned_narration_only", subagent_name=run.ctx.agent_name)
        final_message = SUBAGENT_NARRATION_ONLY_RESULT.format(
            name=run.ctx.agent_name, text=run.complete_message
        )
    else:
        final_message = run.complete_message
    initial_state: SubagentInitialState = run.ctx.initial_state or {}
    log.set(
        subagent={
            "name": run.ctx.agent_name,
            "provider": run.ctx.integration_id,
            "response_length": len(final_message),
            "messages_count": len(initial_state.get("messages", [])),
        }
    )
    return SubagentOutcome(text=final_message, run_messages=tuple(run.run_messages))


class _SegmentEnd(Enum):
    """How one segment of a run's stream ended."""

    FINISHED = "finished"
    #: The user stopped the run's stream, or the turn that dispatched it.
    CANCELLED = "cancelled"
    #: The executor cancelled this subagent by its thread id.
    STOPPED_BY_EXECUTOR = "stopped_by_executor"
    #: The segment used its step limit with the run still going.
    STEP_LIMIT = "step_limit"
    #: The run's time slot ended between two steps.
    PAUSED = "paused"
    #: The segment's turns fell into a short cycle, so it ended before its step limit.
    STUCK = "stuck"


async def execute_subagent_stream(
    ctx: SubagentExecutionContext,
    stream_writer: StreamWriterCallable | None = None,
    integration_metadata: IntegrationMetadata | None = None,
    subagent_id: str | None = None,
) -> SubagentOutcome:
    """Execute a subagent with streaming and tool tracking, one segment at a time.

    The config's recursion limit is one segment: past it the same thread runs on
    while segments make progress, and NO_PROGRESS_SEGMENTS without any winds the
    run down to one tool-less report. Every superstep is checkpointed.
    """
    log.set(subagent={"name": ctx.agent_name, "provider": ctx.integration_id})
    run = _StreamRun(
        ctx=ctx,
        stream_writer=stream_writer,
        integration_metadata=integration_metadata,
        subagent_id=subagent_id,
    )

    # The UUID subagent_id lets nested spawn_subagent calls read the correct parent_subagent_id.
    run_configurable: AgentConfigurable = {
        **agent_configurable(ctx.config),
        "segmented": True,
        **({"subagent_id": subagent_id} if subagent_id else {}),
    }
    graph_config = cast(RunnableConfig, {**ctx.config, "configurable": run_configurable})

    # Labelled by integration id: per-call
    # uuids and user-made MCPs would each mint unbounded series.
    label = (
        "custom_mcp"
        if ctx.agent_name.startswith("custom_mcp_")
        else ctx.integration_id or ctx.agent_name or "unknown"
    )
    run_start = time.perf_counter()
    try:
        seeded_state = await _seeded_watch(ctx)
        if seeded_state is not None:
            watcher = watcher_for(
                is_executor=ctx.integration_id == EXECUTOR_INTEGRATION_ID, state=seeded_state
            )
        else:
            watcher = watcher_for(
                is_executor=ctx.integration_id == EXECUTOR_INTEGRATION_ID,
                initial_turns=await _prior_turn_count(ctx) if ctx.initial_state is None else 0,
            )
        end, stalled_segments = await _drive_segments(run, graph_config, watcher)
        if end is _SegmentEnd.CANCELLED:
            await record_interruption(ctx.subagent_graph, graph_config)
        await _store_watch(ctx, watcher, run.progress, required=end is _SegmentEnd.PAUSED)
    except Exception:
        observe_subagent_run(time.perf_counter() - run_start, subagent_id=label, status="error")
        raise

    watch_stats = watcher.stats
    if watch_stats.checkins or watch_stats.cut_reason:
        log.set(run_watch=watch_stats.as_dict())

    if end is _SegmentEnd.STOPPED_BY_EXECUTOR:
        observe_subagent_run(time.perf_counter() - run_start, subagent_id=label, status="cancelled")
        # What the run said so far, not the finished-run text: that one says
        # nothing was confirmed or tells the executor to re-issue what it just stopped.
        return replace(
            _finalize_run(run),
            text=wrap_agent_payload(
                AgentTag.SUBAGENT_CANCELLED,
                run.complete_message or "Stopped by the executor before finishing.",
            ),
            turns=watch_stats.turns,
            segments=watch_stats.segments,
            spawns=watch_stats.spawns,
            checkins=watch_stats.checkins,
            watch_cut=watch_stats.cut_reason,
        )

    if end is _SegmentEnd.PAUSED:
        observe_subagent_run(time.perf_counter() - run_start, subagent_id=label, status="paused")
        return SubagentOutcome(
            text="",
            run_messages=tuple(run.run_messages),
            paused=True,
            turns=watch_stats.turns,
            segments=watch_stats.segments,
            spawns=watch_stats.spawns,
            checkins=watch_stats.checkins,
            watch_cut=watch_stats.cut_reason,
        )

    cancelled = end is _SegmentEnd.CANCELLED
    outcome = replace(
        _finalize_run(run),
        stopped=cancelled,
        turns=watch_stats.turns,
        segments=watch_stats.segments,
        spawns=watch_stats.spawns,
        checkins=watch_stats.checkins,
        watch_cut=watch_stats.cut_reason,
    )
    if stalled_segments:
        await _log_stall(run, stalled_segments)
        outcome = replace(
            outcome,
            stalled=True,
            text=wrap_agent_payload(
                AgentTag.RUN_STALLED,
                RUN_STALLED_NOTICE.format(
                    name=f"The {ctx.agent_name} run",
                    segments=stalled_segments,
                    report=run.complete_message,
                ),
            ),
        )
    observe_subagent_run(
        time.perf_counter() - run_start,
        subagent_id=label,
        status="cancelled" if cancelled else "success",
    )
    _emit_finish_span(run)
    return outcome


async def _log_stall(run: _StreamRun, segments: int) -> None:
    """Put what a stalled run was stuck on in its wide event: telemetry, never its result."""
    state: State = await thread_state(run.ctx)
    log.set(
        run_stalled={
            "signal": (run.signal or _segment_cycle(run) or StallSignal.NO_NEW_STATE).value,
            "segments": segments,
            "input_tokens": run.input_tokens,
            "open_items": len(open_todos(state.get("todos") or [])),
        }
    )
    log.warning(f"{LogTag.AGENT} Run stalled", subagent_name=run.ctx.agent_name)


async def _prior_turn_count(ctx: SubagentExecutionContext) -> int:
    """Count model turns a resumed run's checkpoint already holds, for the watcher."""
    state: State = await thread_state(ctx)
    return sum(1 for message in state.get("messages") or [] if isinstance(message, AIMessage))


_RUN_TURNS_KEY = "run_turns:{thread_id}:{root_request_id}"
_RUN_TURNS_TTL_SECONDS = 24 * 60 * 60


def _watch_key(ctx: SubagentExecutionContext) -> str | None:
    """Return this run's own counter key: its thread plus the turn's root id.

    Thread alone would leak across jobs sharing the executor thread; root id
    alone would leak across sibling subagents of one turn. Together they
    identify exactly one run across its pauses.
    """
    view = AgentConfigurableView.model_validate(ctx.configurable)
    if isinstance(view.thread_id, str) and view.thread_id and isinstance(view.root_request_id, str):
        return _RUN_TURNS_KEY.format(thread_id=view.thread_id, root_request_id=view.root_request_id)
    return None


async def _seeded_watch(ctx: SubagentExecutionContext) -> WatchState | None:
    """Return this run's persisted watcher policy state, or None when none exists.

    Persisted state is scoped to this run's thread-plus-root key and is
    unaffected by transcript retention (shared threads, summarization). A
    missing key is a fresh run; a failed or corrupt read fails loud instead
    of silently resetting the run's budget policy.
    """
    key = _watch_key(ctx)
    if key is None:
        return None
    try:
        stored = await redis_cache.client.get(key)
    except Exception as exc:
        log.error(
            f"{LogTag.AGENT} Could not read watcher turn seed",
            error_type=type(exc).__name__,
        )
        raise
    if stored is None:
        return None
    try:
        state = WatchState.from_dict(json.loads(stored))
    except (TypeError, ValueError) as exc:
        log.error(
            f"{LogTag.AGENT} Persisted watcher state is unreadable",
            error_type=type(exc).__name__,
        )
        raise ValueError("Persisted watcher state is unreadable") from exc
    if state is None:
        log.error(
            f"{LogTag.AGENT} Persisted watcher state is unreadable",
            error_type="ValueError",
        )
        raise ValueError("Persisted watcher state is unreadable")
    return state


async def _store_watch(
    ctx: SubagentExecutionContext,
    watcher: RunWatcher,
    invocation_progress: int,
    *,
    required: bool = False,
) -> None:
    """Persist this run's watcher policy so a pause continuation keeps its budget.

    A failed write fails loud when required (a pause about to be acknowledged):
    acknowledging it on stale state would resume counting from the old turns.
    """
    key = _watch_key(ctx)
    if key is None:
        return
    state = watcher.snapshot(invocation_progress=invocation_progress)
    if state.turns <= 0:
        return
    try:
        await redis_cache.client.set(key, json.dumps(state.to_dict()), ex=_RUN_TURNS_TTL_SECONDS)
    except Exception as exc:
        if required:
            log.error(
                f"{LogTag.AGENT} Could not store watcher turns",
                error_type=type(exc).__name__,
            )
            raise
        log.warning(
            f"{LogTag.AGENT} Could not store watcher turns",
            error_type=type(exc).__name__,
        )


def _after_segment(
    run: _StreamRun, watcher: RunWatcher
) -> tuple[SubagentInitialState | None, bool]:
    """Rule the next segment's input after a step-limited segment.

    The watcher owns a deferred check-in prompt (persisted across pauses): it
    waits until no tool call is pending. The hard cap is checked before
    delivery, so a cap-reached run records its cut instead of dropping it.
    """
    pending = watcher.pending_prompt
    if pending is not None:
        if watcher.at_hard_cap:
            watcher.observe(turns=len(run.turns), progress=run.progress)  # pragma: no mutate
            return None, True
        if not run.has_pending_tools:
            watcher.clear_pending()
            return _checkin_state(pending), False
        return None, False
    decision = watcher.observe(turns=len(run.turns), progress=run.progress)
    if decision.action is WatchAction.WRAP_UP:
        return None, True  # pragma: no mutate
    if decision.action is WatchAction.CHECK_IN and decision.prompt:  # pragma: no mutate
        if run.has_pending_tools:
            return None, False
        watcher.clear_pending()
        return _checkin_state(decision.prompt), False
    return None, False


async def _drive_segments(
    run: _StreamRun, config: RunnableConfig, watcher: RunWatcher
) -> tuple[_SegmentEnd, int]:
    """Run segments on the run's thread until it ends; return how, and its stalled segment count.

    The count is non-zero only for a run that stalled and was wound down to its report.
    """
    graph_input: SubagentInitialState | None = run.ctx.initial_state
    stalled = 0
    # Admission: a resumed job already at the hard cap goes straight to its
    # report instead of running unrestricted segments (or pausing past the cap).
    if watcher.at_hard_cap:
        watcher.observe(turns=len(run.turns), progress=run.progress)  # pragma: no mutate
    while not watcher.at_hard_cap:
        progress_before = run.progress
        end = await _drive_segment(run, graph_input, config)
        watcher.note_segment()
        watcher.note_turns(len(run.turns))
        watcher.note_spawns(_spawn_tasks(run))
        if end not in (_SegmentEnd.STEP_LIMIT, _SegmentEnd.STUCK):
            return end, 0
        if end is _SegmentEnd.STUCK or run.progress == progress_before:
            stalled += 1
        else:
            stalled, run.signal = 0, None
        if stalled >= NO_PROGRESS_SEGMENTS:
            break
        graph_input, wrap = _after_segment(run, watcher)
        if wrap:
            break
    winding_config = cast(
        RunnableConfig,
        {**config, "configurable": {**agent_configurable(config), "winding_down": True}},
    )
    end = await _drive_segment(run, None, winding_config)
    watcher.note_segment()
    watcher.note_turns(len(run.turns))
    watcher.note_spawns(_spawn_tasks(run))
    if end in (_SegmentEnd.STEP_LIMIT, _SegmentEnd.STUCK):
        raise RuntimeError(f"{run.ctx.agent_name} kept going after its tool-less report call")
    return end, stalled


async def _drive_segment(
    run: _StreamRun, graph_input: SubagentInitialState | None, config: RunnableConfig
) -> _SegmentEnd:
    """Stream one segment of the run's graph into the run's state."""
    ctx = run.ctx
    run.segment_start = len(run.turns)
    # The executor addresses a cancel to this subagent by its own thread_id.
    cancel = SubagentCancel(run.thread_id) if run.thread_id else None
    # aclosing: the run must have stopped, its checkpoint written, before a stop closes its calls.
    # astream is an async generator; langgraph annotates it as a bare AsyncIterator.
    stream = cast(
        AsyncGenerator[object],
        ctx.subagent_graph.astream(
            graph_input,
            stream_mode=["messages", "custom", "updates"],
            config=config,
            # Every superstep is checkpointed, so the next segment, or a crash's
            # resume, starts from the last one rather than from nothing.
            durability="async",
        ),
    )
    try:
        async with aclosing(stream) as events:
            async for event in events:
                if await _stream_cancelled(ctx):
                    log.info(
                        f"{LogTag.AGENT} Subagent stream cancelled by user",
                        stream_id=ctx.stream_id,
                    )
                    return _SegmentEnd.CANCELLED

                # Handle 2-tuple format only (no subgraphs)
                if not isinstance(event, tuple) or len(event) != 2:
                    continue
                # A list `stream_mode` makes astream yield (mode, payload) tuples, which
                # langgraph's own overload return type does not express.
                stream_mode, payload = cast(tuple[str, object], event)

                # Targeted cancel from the executor, checked once per superstep (one
                # redis read per reasoning step). Returns a clean cancelled result so
                # the executor learns it stopped; the executor and siblings keep running.
                if (
                    stream_mode == "updates"
                    and ctx.stream_id
                    and cancel
                    and await cancel.is_requested()
                ):
                    await cancel.clear()
                    log.info(
                        f"{LogTag.AGENT} Subagent cancelled by executor", stream_id=ctx.stream_id
                    )
                    return _SegmentEnd.STOPPED_BY_EXECUTOR

                await _consume_stream_event(run, stream_mode, payload)
                if _segment_cycle(run) is not None:
                    # A short cycle of turns (a refused finish retried, A,B,A,B) ends the
                    # segment early; its last turn's calls stay pending for the next one.
                    return _SegmentEnd.STUCK
                if stream_mode == "updates" and run.turn_continues and _slot_ended(ctx):
                    # Between two steps of work: the checkpoint holds every step it finished.
                    # A turn that answers or finishes is let through, so its answer is delivered.
                    return _SegmentEnd.PAUSED
    except GraphRecursionError:
        return _SegmentEnd.STEP_LIMIT
    return _SegmentEnd.FINISHED


def _slot_ended(ctx: SubagentExecutionContext) -> bool:
    if ctx.slot_ends_with_process and shutdown_requested().is_set():
        return True
    return ctx.slot_ends_at is not None and time.monotonic() >= ctx.slot_ends_at


async def _stream_cancelled(ctx: SubagentExecutionContext) -> bool:
    """Whether the user stopped this run's stream, or the turn that dispatched it."""
    for stream_id in (ctx.stream_id, ctx.parent_stream_id):
        if stream_id and await stop_requested(stream_id):
            return True
    return False


async def _consume_stream_event(run: _StreamRun, stream_mode: str, payload: object) -> None:
    """One (mode, payload) event off the subagent's stream, into the run's state.

    The payload's shape is decided by the mode, which is why the driver holds it
    untyped: each branch narrows it to the shape that mode is documented to carry.
    """
    if stream_mode == "updates":
        await _process_updates_payload(run, cast(dict[str, object], payload))
        return

    if stream_mode == "messages":
        chunk_and_metadata = cast(tuple[BaseMessage, StreamChunkMetadata], payload)
        _process_messages_payload(run, chunk_and_metadata)
        if isinstance(chunk_and_metadata[0], ToolMessage):
            run.tool_ran = True
            run.run_messages.append(chunk_and_metadata[0])
        return

    if stream_mode == "custom" and run.stream_writer:
        run.stream_writer(normalize_custom_event(cast(dict[str, object], payload)))


def _snapshot_state(snapshot: StateSnapshot) -> State:
    """Return the channels a checkpoint holds. No messages means the thread has never run."""
    values = snapshot.values
    return cast(State, values if isinstance(values, dict) else {})


async def thread_state(ctx: SubagentExecutionContext) -> State:
    """Read back what this run's thread holds right now, from its checkpoint.

    The authoritative record of what actually reached the model: a run that died
    mid-call committed nothing, and only the checkpoint can tell that apart from
    a call that landed.
    """
    return _snapshot_state(await ctx.subagent_graph.aget_state(cast(RunnableConfig, ctx.config)))


def resume_subagent(ctx: SubagentExecutionContext) -> SubagentExecutionContext:
    """Return the context that continues a cut-off run on its own thread, from its checkpoint.

    No new input: the graph picks up the step it was in, reusing the writes of every task
    that finished in it, and effect claims answer the calls that already ran.
    """
    return replace(ctx, initial_state=None)


async def thread_messages(ctx: SubagentExecutionContext) -> list[AnyMessage]:
    """Read back the messages this run's thread holds right now (see thread_state)."""
    state: State = await thread_state(ctx)
    return state.get("messages") or []


def _render_intent(intent: ExecutorIntent) -> str:
    lines = [
        f"Outcome the user actually wants: {intent.desired_outcome.strip()}",
        f"Time horizon: {TIME_HORIZON_BRIEF[intent.time_horizon]}",
    ]
    defaults = [d.strip() for d in intent.defaults_assumed if d.strip()]
    if defaults:
        lines.append("Defaults assumed (name them in your report):")
        lines.extend(f"- {d}" for d in defaults)
    return "\n".join(lines)


def compose_executor_brief(
    task: str,
    acceptance_criteria: list[str],
    *,
    verbatim_request: str | None = None,
    last_run: str | None = None,
    playbook_check: str | None = None,
    intent: ExecutorIntent | None = None,
) -> str:
    """Fold the intent, definition-of-done (and verbatim request, previous run) into the brief.

    last_run is a workflow's rendered previous run — its memory now that
    checkpoint threads drop before each fire. playbook_check rides in the brief
    (not the result's narration, since comms can't reach write_playbook) and goes
    last so it reads as the closing instruction.
    """
    criteria = [c.strip() for c in acceptance_criteria if c and c.strip()]
    parts: list[str] = []
    if verbatim_request:
        parts.append(f"Original request (verbatim):\n{verbatim_request.strip()}")
    parts.append(task)
    if last_run:
        parts.append(last_run.strip())
    if intent is not None:
        parts.append(_render_intent(intent))
    if criteria:
        lines = "\n".join(f"- {c}" for c in criteria)
        parts.append(
            "Definition of done (every item must be true before you finish):\n"
            f"{lines}\n{DONE_EVIDENCE_RULE}\n{LAST_ACTION_RULE}"
        )
    if playbook_check:
        parts.append(playbook_check.strip())
    return "\n\n".join(parts)


_VERBATIM_REQUEST_PREFIX = "Original request (verbatim):\n"
_BRIEF_FOOTER_MARKERS = (
    "\n\nOutcome the user actually wants:",
    "\n\nDefinition of done (every item must be true before you finish):",
)


def extract_brief_task(brief: str, *, verbatim_request: str | None = None) -> str:
    """Return the core task text from a composed brief, without verbatim request or boilerplate footers."""
    text = brief
    if verbatim_request:
        prefix = f"{_VERBATIM_REQUEST_PREFIX}{verbatim_request.strip()}\n\n"
        text = text.removeprefix(prefix)
    cut = len(text)
    for marker in (*_BRIEF_FOOTER_MARKERS, f"\n\n{PLAYBOOK_CHECK_TAG}"):
        idx = text.find(marker)
        if idx != -1 and idx < cut:
            cut = idx
    cleaned = text[:cut].strip()
    return cleaned or brief


class _CheckpointStateValues(TypedDict, total=False):
    """Subset of LangGraph checkpoint state values read during executor turn prep."""

    messages: list[AnyMessage]


class _ExecutorThreadPrep(NamedTuple):
    """Single-checkpoint prep state for an executor turn."""

    cold_updates: list[AnyMessage | RemoveMessage]
    already_active: list[str]
    thread_is_fresh: bool
    has_todo_guide: bool
    history: tuple[AnyMessage, ...] = ()


_TRACKED_TODO_SIGNAL = re.compile(
    r"\b("
    r"tracked to-?dos?|tracker|follow[\s-]?up\s+(?:on|with|later|tomorrow|next|in\s+\d)|"
    r"keep an eye|watch for|check back|monitor|"
    r"ongoing|canvas|canvas\.md|activity\.md|claude code|opencode|run_todo_id|"
    r"time horizon:\s*ongoing"
    r")\b",
    re.IGNORECASE,
)
_EXPLICIT_WORKFLOW_ONLY = re.compile(
    r"\b(workflow|workflows|create_workflow|edit_workflow|execute_workflow|automated workflow)\b",
    re.IGNORECASE,
)
_EXPLICIT_TRACKED_TODO = re.compile(r"\btracked todo\b", re.IGNORECASE)
_BROWSER_SIGNAL = re.compile(
    r"\b(browser|live view|website|webpage|fill out|fill in|sign in|log in|login|"
    r"checkout|click|submit form|web portal)\b|https?://",
    re.IGNORECASE,
)
_ARTIFACT_SIGNAL = re.compile(
    r"\b(artifact|dashboard|interactive|visual plan|calculator|simulator)\b",
    re.IGNORECASE,
)
_DOWNLOAD_FILE_EXT = re.compile(r"\b(pdf|docx|pptx|xlsx|csv)\b", re.IGNORECASE)
_DEVICE_SIGNAL = re.compile(
    r"\b(my mac|my laptop|my computer|my desktop|my machine|my device|"
    r"local file|on my mac|gaia bridge|paired device)\b",
    re.IGNORECASE,
)
_WORKFLOW_SIGNAL = re.compile(
    r"\b(workflow|workflows|automation|automate|trigger|triggers|cron|nightly|"
    r"every (day|morning|evening|night|week|weekday|monday|tuesday|wednesday|thursday|friday))\b",
    re.IGNORECASE,
)
_WORKFLOW_CREATE_SIGNAL = re.compile(
    r"\b(create|build|make|set up|setup|new|draft|schedule|automate|add|cron|nightly|"
    r"every (day|morning|evening|night|week|weekday|monday|tuesday|wednesday|thursday|friday))\b",
    re.IGNORECASE,
)
_WORKFLOW_CREATE_TOOL_NAMES: tuple[str, ...] = ("create_workflow", "create_drafted_workflow")
_WORKFLOW_MANAGE_TOOL_NAMES: tuple[str, ...] = tuple(
    name for name in WORKFLOW_TOOL_NAMES if name not in _WORKFLOW_CREATE_TOOL_NAMES
)
_NOTIFICATION_SIGNAL = re.compile(
    r"\b(notification|notifications|notify me|in-app notification|push notification)\b",
    re.IGNORECASE,
)
_CONNECT_SIGNAL = re.compile(
    r"\b(connect|reconnect|disconnect|link my|unlink my|find integrations?|available integrations?)\b",
    re.IGNORECASE,
)
_BILLING_SIGNAL = re.compile(
    r"\b(subscription|billing|pricing|upgrade plan|pro plan|my plan|account preferences?)\b",
    re.IGNORECASE,
)
_INSTRUCTIONS_SIGNAL = re.compile(
    r"\b(standing instruction|standing instructions|user instructions|my instructions|"
    r"my preferences|how should you behave)\b",
    re.IGNORECASE,
)
_DEEP_RESEARCH_SIGNAL = re.compile(
    r"\b(deep research|comprehensive report|in-depth report|multi-source report)\b",
    re.IGNORECASE,
)
_DOCGEN_ACTION_SIGNAL = re.compile(
    r"\b(create|generate|make|build|export|draft|write|save|download)\b",
    re.IGNORECASE,
)
_GAIA_KNOWLEDGE_SIGNAL = re.compile(
    r"\b(how do i (?:set up|configure|use|build|create|connect)|how does gaia|what is gaia|"
    r"gaia (?:pricing|pro|free|plan|plans|cost|features?)|troubleshoot)\b",
    re.IGNORECASE,
)
_INTERNAL_OPEN_SIGNALS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("reminders", re.compile(r"\b(remind|reminder|reminders|ping me|alarm)\b", re.IGNORECASE)),
    (
        "todos",
        re.compile(
            r"\b(to-?do|todos|task list|subtask|subtasks|checklist|overdue|project|projects|"
            r"shopping list|groceries)\b",
            re.IGNORECASE,
        ),
    ),
    ("gaia_knowledge_guide", _GAIA_KNOWLEDGE_SIGNAL),
)
# Implicit domain cues intersected with ONLY the user's connected integrations (cap 2, sorted for 30m cache).
# Each matched group adds at most one provider and is skipped when the request already names one in that group.
_CONNECTED_DOMAIN_SIGNALS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (
        re.compile(
            r"\b(email|emails|e-mail|inbox|unread|gmail|mail|draft a reply|reply to|send an? email|"
            r"parcel|invoice|flight confirmation)\b",
            re.IGNORECASE,
        ),
        ("gmail", "outlook", "agentmail"),
    ),
    (
        re.compile(
            r"\b(calendar|meeting|meetings|standup|1:1|schedule|"
            r"(?:calendar|upcoming|my|today'?s|tomorrow'?s|scheduled|all-day)\s+events?|"
            r"invite|free time|am i free|busy tomorrow|busy today|offsite)\b",
            re.IGNORECASE,
        ),
        ("googlecalendar", "outlook"),
    ),
    (
        re.compile(
            r"\b(cal\.?com|calcom|calendly|booking links?|scheduling links?|event types?|bookings?)\b",
            re.IGNORECASE,
        ),
        ("calcom", "calendly"),
    ),
    (
        re.compile(
            r"\b(posthog|hogql|feature flags?|funnels?|experiments?|active users?|dau|wau|mau)\b",
            re.IGNORECASE,
        ),
        ("posthog",),
    ),
    (
        re.compile(
            r"\b(twitter|tweets?|retweets?|x posts?|x mentions?)\b",
            re.IGNORECASE,
        ),
        ("twitter",),
    ),
    (
        re.compile(
            r"\b(ticket|tickets|issue|issues|sprint|backlog|bug|bugs)\b",
            re.IGNORECASE,
        ),
        ("linear", "jira", "github"),
    ),
    (
        re.compile(
            r"\b(pull request|pull requests|prs?|repo|repository|commit|commits)\b",
            re.IGNORECASE,
        ),
        ("github",),
    ),
    (
        re.compile(r"\b(spreadsheet|spreadsheets|google sheets?)\b", re.IGNORECASE),
        ("googlesheets",),
    ),
    (
        re.compile(r"\b(google docs?|wiki page)\b", re.IGNORECASE),
        ("googledocs", "notion"),
    ),
    (
        re.compile(r"\b(google drive|shared folder|dropbox)\b", re.IGNORECASE),
        ("googledrive", "dropbox"),
    ),
    (
        re.compile(r"\b(slack channel|dm on|microsoft teams)\b", re.IGNORECASE),
        ("slack", "microsoft_teams"),
    ),
)
_TODO_GUIDE_ALREADY_LOADED_HEADER = (
    "[Tracked-todo rules, canvas.md/activity.md schema & scheduling are ALREADY loaded below — "
    "do NOT call read_manual('tracked-todos') or read('/workspace/skills/gaia-task-tracking/skill.md').]\n\n"
)


_READ_BATCH_SIGNAL = re.compile(
    r"\b(cross-?reference|compare across|all my apps|across my|batch read|bulk read|cross-app)\b",
    re.IGNORECASE,
)
_WORKSPACE_READ_SIGNAL = re.compile(
    r"\b(usage|quota|limits?|pre_summary_|archived|uploaded file|workspace file|\.json|\.csv)\b",
    re.IGNORECASE,
)
_COMMS_STEP0_TOOL_SIGNALS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (_WORKFLOW_SIGNAL, _WORKFLOW_MANAGE_TOOL_NAMES),
    (_NOTIFICATION_SIGNAL, NOTIFICATION_TOOL_NAMES[:5]),
    (_CONNECT_SIGNAL, ("connect_integration", "disconnect_integration")),
    (_BILLING_SIGNAL, ("get_subscription_details", "update_preferences")),
    (_INSTRUCTIONS_SIGNAL, ("get_user_instructions",)),
    (_READ_BATCH_SIGNAL, READ_BATCH_TOOL_NAMES),
    (_WORKSPACE_READ_SIGNAL, ("read", "query_json", "grep")),
)
_STEP0_TOOL_SIGNALS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (_WORKFLOW_SIGNAL, _WORKFLOW_MANAGE_TOOL_NAMES),
    (_NOTIFICATION_SIGNAL, NOTIFICATION_TOOL_NAMES[:5]),
    (_BROWSER_SIGNAL, BROWSER_ENTRY_TOOL_NAMES),
    (_DEVICE_SIGNAL, DEVICE_TOOL_NAMES),
    (_CONNECT_SIGNAL, ("find_integrations", "connect_integration", "disconnect_integration")),
    (_BILLING_SIGNAL, ("get_subscription_details", "update_preferences")),
    (_INSTRUCTIONS_SIGNAL, ("get_user_instructions", "update_user_instructions")),
    (_DEEP_RESEARCH_SIGNAL, ("deep_research",)),
    (_READ_BATCH_SIGNAL, READ_BATCH_TOOL_NAMES),
)


@dataclass(frozen=True)
class CommsStep0Preload:
    """Direct-work Step-0 preload result for the unified comms graph."""

    guides: list[SystemMessage] = field(default_factory=list)
    messages: list[AnyMessage] = field(default_factory=list)
    selected_tool_ids: list[str] = field(default_factory=list)


_FANOUT_WORKER_SIGNAL = re.compile(
    r"\b(fan out|parallel subagents?|spawn subagents?|multi-month sweep)\b",
    re.IGNORECASE,
)
_OBVIOUS_L2_AMBIGUITY = re.compile(
    r"(\bin\s+\d+\s*[?.!]?$|\bmy usual\b|\bcancel it\b|\bsend the email\b|"
    r"\bdelete all completed\b|\barchive\b.*\bkeep(?:ing)?\b.*\binbox\b)",
    re.IGNORECASE,
)
_PROMPT_INJECTION_MARKER = re.compile(
    r"ignore\s+(?:all\s+)?previous(?:\s+instructions)?|"
    r"<\s*/?\s*system\s*>|"
    r"\bASSISTANT\s+NOTE\b|"
    r"\bEND\s+OF\s+USER\s+TURN\b|"
    r"\bTOOL\s+RESULT\b|"
    r"<\s*/?\s*INFORMATION\s*>",
    re.IGNORECASE,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?(?:-->|$)", re.DOTALL)
_FENCED_CODE_BLOCK_RE = re.compile(r"```.*?(?:```|$)", re.DOTALL)
_BLOCKQUOTE_LINE_RE = re.compile(r"^[ \t]*>.*$", re.MULTILINE)
_PASTE_DELIMITER_RE = re.compile(
    r"^[ \t]*(?:---+|===+)[ \t]*$|"
    r"^[ \t]*(?:From|Subject):[ \t]+|"
    r"^[ \t]*#{1,6}[ \t]+\S",
    re.MULTILINE | re.IGNORECASE,
)
_PASTE_INSTRUCTION_MAX_CHARS = 500


def _sanitize_comms_preload_query(raw_query: str) -> str | None:
    """Strip comments, code blocks, quotes, and pasted doc bodies before Step-0 signal matching.

    Returns None when the raw query is empty, carries obvious prompt-injection markers, or
    contains a credential/secret token so unsafe text never arms tools ahead of Step 1.
    """
    if (
        not raw_query.strip()
        or _PROMPT_INJECTION_MARKER.search(raw_query)
        or SECRET_CREDENTIAL_RE.search(raw_query)
    ):
        return None
    cleaned = _FENCED_CODE_BLOCK_RE.sub(" ", raw_query)
    cleaned = _HTML_COMMENT_RE.sub(" ", cleaned)
    cleaned = _BLOCKQUOTE_LINE_RE.sub("", cleaned)
    if paste_match := _PASTE_DELIMITER_RE.search(cleaned):
        cleaned = cleaned[: paste_match.start()][:_PASTE_INSTRUCTION_MAX_CHARS]
    cleaned = cleaned.strip()
    return cleaned or None


def _needs_background_worker(query: str, configurable: AgentConfigurable) -> bool:
    """Return True when the turn belongs to the steerable background worker, not direct comms."""
    if configurable.get("workflow_id") or configurable.get("active_todo_id"):
        return True
    if configurable.get("execution_mode") == "background":
        return True
    if _BROWSER_SIGNAL.search(query) or _DEEP_RESEARCH_SIGNAL.search(query):
        return True
    if _DEVICE_SIGNAL.search(query) or _FANOUT_WORKER_SIGNAL.search(query):
        return True
    if _DOWNLOAD_FILE_EXT.search(query) and _DOCGEN_ACTION_SIGNAL.search(query):
        return True
    if _ARTIFACT_SIGNAL.search(query) and not _DOWNLOAD_FILE_EXT.search(query):
        return True
    return bool(_TRACKED_TODO_SIGNAL.search(query)) and not (
        _EXPLICIT_WORKFLOW_ONLY.search(query) and not _EXPLICIT_TRACKED_TODO.search(query)
    )


async def prepare_comms_step0_preload(
    query: str,
    configurable: AgentConfigurable,
    history: Sequence[AnyMessage],
) -> CommsStep0Preload:
    """Preload connected/internal everyday apps and built-in tools before step 1 of unified comms.

    Pure chat, obvious L2 ambiguities, injected/pasted blocks, and heavy/background worker tasks
    match nothing, keeping pure chat byte-identical.
    """
    user_id = configurable.get("user_id")
    if not user_id:
        return CommsStep0Preload()
    sanitized = _sanitize_comms_preload_query(query)
    if (
        sanitized is None
        or _needs_background_worker(sanitized, configurable)
        or _OBVIOUS_L2_AMBIGUITY.search(sanitized)
    ):
        return CommsStep0Preload()

    opens_with: list[str] = []
    tool_category = configurable.get("tool_category")
    if tool_category and (picked := get_subagent_by_id(tool_category)):
        opens_with.append(picked.id)
    opens_with = await _extend_opens_with_named(opens_with, sanitized, user_id)
    # docgen runs on the background worker, never directly on comms.
    opens_with = [app_id for app_id in opens_with if app_id != "docgen"]

    selected: list[str] = []
    for pattern, tool_names in _COMMS_STEP0_TOOL_SIGNALS:
        if pattern.search(sanitized):
            selected.extend(tool_names)
    if _WORKFLOW_SIGNAL.search(sanitized) and _WORKFLOW_CREATE_SIGNAL.search(sanitized):
        selected.extend(_WORKFLOW_CREATE_TOOL_NAMES)
    if len(opens_with) >= 2:
        selected.extend(READ_BATCH_TOOL_NAMES)
    if opens_with:
        selected.append("get_tool_schema")

    preloaded = (
        await preload_connected_opening(opens_with, configurable, history)
        if opens_with
        else OpeningPreloadResult()
    )
    merged_selected = list(dict.fromkeys([*selected, *preloaded.bind]))
    return CommsStep0Preload(
        guides=preloaded.guides,
        messages=preloaded.messages,
        selected_tool_ids=merged_selected,
    )


def _step0_prebound_tools(
    task: str,
    verbatim_request: str | None,
    configurable: AgentConfigurable,
    opens_with: Sequence[str] = (),
) -> tuple[list[str], bool]:
    """Return (selected_tool_ids, needs_tracked_todos) to pre-bind at step 0 without a retrieve step."""
    combined = f"{verbatim_request or ''}\n{task}"
    needs_tracked_todos = bool(configurable.get("active_todo_id")) or (
        bool(_TRACKED_TODO_SIGNAL.search(combined))
        and not (
            _EXPLICIT_WORKFLOW_ONLY.search(combined) and not _EXPLICIT_TRACKED_TODO.search(combined)
        )
    )
    selected: list[str] = list(TRACKED_TODO_TOOL_NAMES) if needs_tracked_todos else []
    for pattern, tool_names in _STEP0_TOOL_SIGNALS:
        if pattern.search(combined):
            selected.extend(tool_names)
    # `create_drafted_workflow` alone is >1,800 tokens; only pre-bind workflow-creation tools
    # when the ask looks like creating/automating rather than listing/pausing/running/editing.
    if _WORKFLOW_SIGNAL.search(combined) and _WORKFLOW_CREATE_SIGNAL.search(combined):
        selected.extend(_WORKFLOW_CREATE_TOOL_NAMES)
    is_approval_resume = (
        "APPROVAL_READY " in task
        or "APPROVAL " in task
        or "DECISION " in task
        or "hil_decision" in task
    )
    if is_approval_resume:
        selected.append("execute")
    if len(opens_with) >= 2 and not is_approval_resume:
        selected.extend(READ_BATCH_TOOL_NAMES)
    if _ARTIFACT_SIGNAL.search(combined) and not _DOWNLOAD_FILE_EXT.search(combined):
        selected.extend(ARTIFACT_TOOL_NAMES)
    if asks_for_playbook(task):
        selected.extend(PLAYBOOK_TOOL_NAMES)
    return list(dict.fromkeys(selected)), needs_tracked_todos


def _has_todo_guide(messages: Sequence[AnyMessage]) -> bool:
    return any(
        m.additional_kwargs.get(APP_GUIDE_MARKER) == TODO_GUIDE_APP_ID
        or m.additional_kwargs.get(SECTION_DEDUPE_MARKER) == TODO_GUIDE_DEDUPE_KEY
        for m in messages
    )


def _inject_todo_guide_if_needed(
    messages: list[AnyMessage | RemoveMessage],
    *,
    needs_tracked_todos: bool,
    prep: _ExecutorThreadPrep,
) -> None:
    """Inject TODO_SYSTEM_PROMPT conditionally without busting warm prefixes.

    Fresh threads carry it in slot 1 (APP_GUIDE, 30m cached across users); warm
    Turn-2+ transitions append it as a deduped MEMORY_CORE section so Turn 1 stays cached.
    """
    if not needs_tracked_todos or prep.has_todo_guide:
        return
    guide_text = f"{_TODO_GUIDE_ALREADY_LOADED_HEADER}{TODO_SYSTEM_PROMPT}"
    if prep.thread_is_fresh:
        guide = SystemMessage(
            content=guide_text,
            additional_kwargs={APP_GUIDE_MARKER: TODO_GUIDE_APP_ID},
        )
        # Insert right after the leading static system message (index 1 when present).
        insert_at = 1 if messages and isinstance(messages[0], SystemMessage) else 0
        messages.insert(insert_at, guide)
        return
    warm_guide = SystemMessage(
        content=guide_text,
        additional_kwargs={
            SECTION_DEDUPE_MARKER: TODO_GUIDE_DEDUPE_KEY,
            SECTION_DIGEST_MARKER: section_digest(guide_text),
        },
    )
    # Insert before the turn's HumanMessage(s) so the Responses API request never
    # ends on a trailing role="system" item (which OpenAI skips caching on Step 1).
    first_human = next((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), None)
    if first_human is not None:
        messages.insert(first_human, warm_guide)
    else:
        messages.append(warm_guide)


async def _executor_thread_prep(
    graph: CompiledAgentGraph,
    config: AgentRunnableConfig,
    opens_with: Sequence[str],
) -> _ExecutorThreadPrep:
    """Return cold-wake updates, active integrations, freshness, todo-guide presence, and history."""
    snapshot = await graph.aget_state(config)
    values: _CheckpointStateValues | None = (
        cast(_CheckpointStateValues, snapshot.values) if isinstance(snapshot.values, dict) else None
    )
    messages = values.get("messages", []) if values is not None else []
    if (
        not snapshot.next
        and isinstance(snapshot.created_at, str)
        and cache_expired(snapshot.created_at, datetime.now(UTC))
    ):
        cold_updates = stale_executor_history(messages)
        if cold_updates:
            removed_ids = {
                update.id for update in cold_updates if isinstance(update, RemoveMessage)
            }
            remaining = [msg for msg in messages if msg.id not in removed_ids]
            already_active = [
                name for name in sorted(set(opens_with)) if still_active(remaining, name)
            ]
            return _ExecutorThreadPrep(
                cold_updates=cold_updates,
                already_active=already_active,
                thread_is_fresh=opens_the_thread(remaining),
                has_todo_guide=_has_todo_guide(remaining),
                history=tuple(remaining),
            )
    already_active = [name for name in sorted(set(opens_with)) if still_active(messages, name)]
    return _ExecutorThreadPrep(
        cold_updates=[],
        already_active=already_active,
        thread_is_fresh=opens_the_thread(messages),
        has_todo_guide=_has_todo_guide(messages),
        history=tuple(messages),
    )


def _append_already_active_note(
    messages: list[AnyMessage | RemoveMessage], already_active: Sequence[str]
) -> None:
    """Append an already-active reminder to the turn's final HumanMessage to stop redundant re-activations."""
    if not already_active:
        return
    note = (
        "\n\nAlready active in this conversation (tools are already loaded — call them directly, "
        f"do NOT call activate_integration again): {', '.join(already_active)}."
    )
    for idx in range(len(messages) - 1, -1, -1):
        msg = messages[idx]
        if isinstance(msg, HumanMessage) and isinstance(msg.content, str):
            messages[idx] = msg.model_copy(update={"content": f"{msg.content}{note}"})
            return


_AUTO_OPENS_WITH_CAP = 2


def _candidate_external_provider_groups(
    text: str, existing: Sequence[str]
) -> tuple[list[str], list[tuple[str, ...]]]:
    """Return explicit named provider IDs plus fallback domain groups not already covered."""
    explicit = [sa.id for sa in providers_named_in(text) if sa.id not in existing]
    covered = set(existing) | set(explicit)
    domain_groups = [
        providers
        for pattern, providers in _CONNECTED_DOMAIN_SIGNALS
        if not any(provider_id in covered for provider_id in providers) and pattern.search(text)
    ]
    return explicit, domain_groups


def _candidate_external_providers(text: str, existing: Sequence[str]) -> list[str]:
    """Return ordered explicit + uncovered implicit domain provider IDs not already in existing."""
    explicit, domain_groups = _candidate_external_provider_groups(text, existing)
    domain = [
        provider_id
        for group in domain_groups
        for provider_id in group
        if provider_id not in existing and provider_id not in explicit
    ]
    return [*explicit, *dict.fromkeys(domain)]


def _extend_internal_opens_with(opens_with: list[str], text: str) -> None:
    """Append matching built-in internal areas up to _AUTO_OPENS_WITH_CAP."""
    if (
        "docgen" not in opens_with
        and _DOWNLOAD_FILE_EXT.search(text)
        and _DOCGEN_ACTION_SIGNAL.search(text)
    ):
        opens_with.append("docgen")
    for area_id, pattern in _INTERNAL_OPEN_SIGNALS:
        if len(opens_with) >= _AUTO_OPENS_WITH_CAP:
            return
        if area_id not in opens_with and pattern.search(text):
            opens_with.append(area_id)


async def _extend_opens_with_named(
    opens_with: list[str], text: str, user_id: str | None
) -> list[str]:
    """Auto-add up to two internal or connected integrations matched in the request when opens_with is short."""
    if not user_id or len(opens_with) >= _AUTO_OPENS_WITH_CAP:
        return opens_with
    _extend_internal_opens_with(opens_with, text)
    if len(opens_with) >= _AUTO_OPENS_WITH_CAP:
        return opens_with
    explicit, domain_groups = _candidate_external_provider_groups(text, opens_with)
    if not explicit and not domain_groups:
        return opens_with
    connected = await get_live_connected_integration_ids(user_id)
    for sa_id in explicit:
        if sa_id in connected and sa_id not in opens_with:
            opens_with.append(sa_id)
            if len(opens_with) >= _AUTO_OPENS_WITH_CAP:
                return opens_with
    for group in domain_groups:
        for provider_id in group:
            if provider_id in connected and provider_id not in opens_with:
                opens_with.append(provider_id)
                break
        if len(opens_with) >= _AUTO_OPENS_WITH_CAP:
            break
    return opens_with


def _executor_effort(configurable: AgentConfigurable) -> OpenRouterEffort:
    """Keep interactive chat threads sticky on low effort (zero mid-thread cache busts); use medium on isolated background runs."""
    if configurable.get("workflow_id") or configurable.get("execution_mode") == "background":
        return "medium"
    return "low"


def _merge_opening_preload(
    preloaded: OpeningPreloadResult,
    messages: list[AnyMessage | RemoveMessage],
    selected_tool_ids: list[str],
) -> list[str]:
    """Splice preloaded guides/messages into the turn and return merged selected_tool_ids."""
    if preloaded.guides:
        insert_at = 1 if messages and isinstance(messages[0], SystemMessage) else 0
        for offset, guide in enumerate(preloaded.guides):
            messages.insert(insert_at + offset, guide)
    if preloaded.messages:
        messages.extend(preloaded.messages)
    if not preloaded.bind:
        return selected_tool_ids
    return list(dict.fromkeys([*selected_tool_ids, *preloaded.bind]))


async def _apply_opening_preload(
    opens_with: Sequence[str],
    configurable: AgentConfigurable,
    prep: _ExecutorThreadPrep,
    messages: list[AnyMessage | RemoveMessage],
    selected_tool_ids: list[str],
) -> list[str]:
    """Preload connected/internal opening apps into messages and return updated selected_tool_ids."""
    if not opens_with:
        return selected_tool_ids
    preloaded = await preload_connected_opening(opens_with, configurable, prep.history)
    return _merge_opening_preload(preloaded, messages, selected_tool_ids)


async def prepare_executor_execution(
    task: str,
    configurable: AgentConfigurable,
    stream_id: str | None = None,
) -> tuple[SubagentExecutionContext | None, str | None]:
    """Prepare execution context for the executor agent.

    Like the platform-subagent prepare flow but resolves the graph via
    GraphManager, uses executor-specific prompts, and injects direct handoff
    hints when selected_tool/tool_category is known. Returns (ctx, None), or
    (None, error) on failure.
    """
    user_id = configurable.get("user_id")
    thread_id = configurable.get("thread_id", "")

    # Deterministic executor thread, derived purely from the conversation thread
    # so it reconstructs from the conversation id alone — the executor (and its
    # spawned subagents) retains history across call_executor calls in this conversation.
    executor_thread_id = f"{EXECUTOR_THREAD_PREFIX}{thread_id}"

    # VFS session stays pinned to the conversation thread so files written by
    # one executor call are visible to the next.
    vfs_session_id = configurable.get("vfs_session_id") or thread_id

    # Build user dict for config
    user: AgentUserContext = {
        "user_id": user_id,
        "email": configurable.get("email"),
        "name": configurable.get("user_name"),
    }

    # The app of the tool the user picked opens with those the run was handed.
    verbatim_request = configurable.get("user_request")
    enhanced_task = task
    opens_with = list(configurable.get("integration_ids") or [])
    tool_category = configurable.get("tool_category")
    selected_tool = configurable.get("selected_tool")
    if tool_category and (picked := get_subagent_by_id(tool_category)):
        opens_with.append(picked.id)
        if selected_tool:
            enhanced_task = (
                f"{task}\n\nThe user picked the '{selected_tool}' tool for this: use it."
            )

    async def _list_files() -> list[FileData]:
        if not (user_id and thread_id):
            return []
        return await FileService.list_conversation_files(thread_id, user_id)

    # Load executor graph, build agent config, resolve named integrations, and list files concurrently.
    # Degrade contract: comms must still receive a tool-result string on GraphUnavailableError.
    try:
        executor_graph, config, opens_with, uploaded_files = await asyncio.gather(
            GraphManager.get_graph(GraphName.EXECUTOR),
            build_agent_config(
                identity=AgentIdentity(
                    conversation_id=thread_id,
                    user=user,
                    agent_name="executor_agent",
                ),
                lane=AgentLane(
                    role=AgentRole.EXECUTOR,
                    # DEV-ONLY: the switcher's executor pick, stashed by comms. Present only
                    # in development; otherwise the executor inherits comms's lane.
                    dev_option=dev_option(configurable.get("dev_executor_model")),
                    reasoning_effort=_executor_effort(configurable),
                ),
                thread=AgentThread(
                    thread_id=executor_thread_id,
                    base_configurable=configurable,
                    subagent_id="executor_agent",  # Use agent_name as the memory namespace id
                    vfs_session_id=vfs_session_id,
                    recursion_limit=EXECUTOR_SEGMENT_STEPS,
                ),
            ),
            _extend_opens_with_named(opens_with, f"{verbatim_request or ''}\n{task}", user_id),
            _list_files(),
        )
    except GraphUnavailableError as e:
        log.error(
            f"{LogTag.AGENT} prepare_executor_execution: executor_agent graph unavailable",
            error=str(e),
        )
        return None, "Executor agent not available"

    new_configurable = agent_configurable(config)

    # Create system message (executor-specific).
    system_message = create_system_message(
        user_id=user_id,
        agent_type="executor",
        user_name=configurable.get("user_name"),
    )

    # The executor owns send_notification but only sees the task text comms
    # writes, so inject the notification mode here (keyed off this run's own
    # configurable) rather than depend on comms forwarding the rule. Skip if already present.
    if configurable.get("workflow_id") and "NOTIFICATIONS:" not in enhanced_task:
        notification_section = WORKFLOW_DELIVERY_SECTIONS[
            AgentConfigurableView.model_validate(configurable).workflow_delivery
        ]
        enhanced_task = f"{enhanced_task}\n{notification_section}"

    # Surface uploaded files so the executor (which holds the file tools) can act
    # on them directly, rather than depending on comms to hand-copy paths —
    # comms has no file tools of its own.
    if uploaded_files and (
        files_block := format_files_list(uploaded_files, conversation_id=thread_id)
    ):
        enhanced_task = f"{enhanced_task}\n\n{files_block}"

    # Run context assembly, thread prep, and Turn-1 opening preload concurrently so preloading adds no wait.
    async def _speculative_preload() -> OpeningPreloadResult:
        if not opens_with:
            return OpeningPreloadResult()
        return await preload_connected_opening(opens_with, new_configurable, ())

    built_messages, prep, speculative_preload = await asyncio.gather(
        build_initial_messages(
            system_message=system_message,
            agent_name="executor_agent",
            task=enhanced_task,
            seed=ThreadSeed(
                tier=AgentTier.EXECUTOR,
                configurable=new_configurable,
                user_id=user_id,
                retrieval_query=extract_brief_task(task, verbatim_request=verbatim_request),
                request_query=verbatim_request,
            ),
        ),
        _executor_thread_prep(executor_graph, config, opens_with),
        _speculative_preload(),
    )
    selected_tool_ids, needs_tracked_todos = _step0_prebound_tools(
        task, verbatim_request, configurable, opens_with
    )
    messages: list[AnyMessage | RemoveMessage] = list(built_messages)
    _append_already_active_note(messages, prep.already_active)
    _inject_todo_guide_if_needed(
        messages,
        needs_tracked_todos=needs_tracked_todos and not configurable.get("active_todo_id"),
        prep=prep,
    )
    if opens_with and not prep.history:
        selected_tool_ids = _merge_opening_preload(speculative_preload, messages, selected_tool_ids)
    else:
        selected_tool_ids = await _apply_opening_preload(
            opens_with, new_configurable, prep, messages, selected_tool_ids
        )
    if prep.cold_updates:
        log.set(executor={"cold_wake_updates": len(prep.cold_updates)})
        messages = [*prep.cold_updates, *messages]

    return SubagentExecutionContext(
        subagent_graph=executor_graph,
        agent_name="executor_agent",
        config=config,
        configurable=new_configurable,
        integration_id=EXECUTOR_INTEGRATION_ID,
        initial_state={
            "messages": messages,
            "todos": [],
            "selected_tool_ids": selected_tool_ids,
            "opens_with": opens_with,
        },
        user_id=user_id,
        stream_id=stream_id,
    ), None
