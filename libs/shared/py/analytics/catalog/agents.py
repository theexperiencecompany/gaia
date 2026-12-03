"""Agent run, tool and background LLM events."""

from enum import StrEnum
from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.properties import Identifier, ModelId

__all__ = [
    "AgentRunCompleted",
    "AgentRunFailed",
    "AgentRunStalled",
    "AgentRunStarted",
    "AiLlmCallCompleted",
    "ToolExecuteFailed",
    "StallSignal",
    "ToolUsed",
    "WaitResumed",
]


class StallSignal(StrEnum):
    """Why a worker run was judged stuck and wound down to its report."""

    #: The same call, arguments and all, again and again.
    IDENTICAL_REPEAT = "identical_repeat"
    #: The same call failing again and again.
    IDENTICAL_FAILURE = "identical_failure"
    #: One tool failing again and again, whatever its arguments.
    SAME_TOOL_FAILURE = "same_tool_failure"
    #: Different arguments returning a result the run already had (paging past the end).
    SAME_RESULT = "same_result"
    #: A short cycle of turns repeating (A, B, A, B, A, B).
    OSCILLATION = "oscillation"
    #: Segments that changed nothing, with no sharper signal behind them.
    NO_NEW_STATE = "no_new_state"


class _AgentRunEvent(ServerEvent):
    """The properties every agent-run lifecycle event carries; trigger_type and source name a comms run's caller."""

    agent: Literal["comms", "executor"]
    mode: Literal["interactive", "background"]
    conversation_id: Identifier
    task_id: Identifier | None = None
    trigger_type: Identifier | None = None
    source: Identifier | None = None


class _AgentRunEndedEvent(_AgentRunEvent):
    """A run's terminal event; executor timings are absent on runs dispatched before the stamp."""

    queued: bool | None = None
    queue_wait_ms: float | None = None
    executor_ttft_ms: float | None = None
    executor_active_ms: float | None = None


class AgentRunStarted(_AgentRunEvent):
    """A comms or executor run (or a resumed executor segment) started."""

    event: ClassVar[str] = "agent:run_started"
    budget_per_user_day: ClassVar[int] = 500


class AgentRunCompleted(_AgentRunEndedEvent):
    """An agent run finished successfully."""

    event: ClassVar[str] = "agent:run_completed"
    budget_per_user_day: ClassVar[int] = 500


class AgentRunStalled(ServerEvent):
    """An executor run stopped making progress and was wound down; the user is shown its report and can continue it."""

    event: ClassVar[str] = "agent:run_stalled"
    budget_per_user_day: ClassVar[int] = 50

    signal: StallSignal
    conversation_id: Identifier
    # Segments the run used, the stuck ones included.
    segments: int
    # Work-list items still open when it stopped.
    open_items: int


class AgentRunFailed(_AgentRunEndedEvent):
    """An agent run ended in an error; reason is the exception type, error type or "cancelled"."""

    event: ClassVar[str] = "agent:run_failed"
    budget_per_user_day: ClassVar[int] = 20

    reason: Identifier


class ToolUsed(ServerEvent):
    """A tool ran; via splits bound calls from proxied execute calls, source marks MCP-app calls."""

    event: ClassVar[str] = "tool:used"
    budget_per_user_day: ClassVar[int] = 5000

    tool_name: Identifier
    via: Literal["bound", "execute"] | None = None
    source: Literal["mcp_app"] | None = None
    # For a tool that acts as a connected account: how many its integration has, and whether this was the primary.
    account_count: int | None = None
    account_is_primary: bool | None = None


class ToolExecuteFailed(ServerEvent):
    """A proxied dispatch failed before the tool ran; against tool:used{via=execute} it is retries per success."""

    event: ClassVar[str] = "tool:execute_failed"
    budget_per_user_day: ClassVar[int] = 200

    tool_name: Identifier
    reason: Identifier


class AiLlmCallCompleted(ServerEvent):
    """One llm_calls ledger row: every priced model call, graph or one-shot, success or error."""

    event: ClassVar[str] = "ai:llm_call_completed"
    budget_per_user_day: ClassVar[int] = 2500

    feature: Identifier
    agent_name: Identifier
    background: bool
    charge_to_budget: bool
    model: ModelId
    model_served: ModelId | None = None
    provider: Identifier | None = None
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    reasoning_tokens: int
    total_tokens: int
    cost_usd: float
    cost_source: Literal["provider", "table"]
    status: Literal["ok", "error"]
    error_family: Identifier | None = None
    finish_reason: Identifier | None = None
    duration_ms: float | None = None
    channel: Identifier | None = None
    generation_id: Identifier | None = None
    conversation_id: Identifier | None = None
    workflow_id: Identifier | None = None
    llm_call_id: Identifier


class WaitResumed(ServerEvent):
    """Something GAIA asked the user to do got done, and the chat, todo or workflow waiting on it was picked back up."""

    event: ClassVar[str] = "agent:wait_resumed"
    budget_per_user_day: ClassVar[int] = 50

    # A WaitCondition value: what the user did.
    condition: Identifier
    # A WaiterKind value: what was picked back up.
    waiter: Identifier
    # Minutes between the latest ask and the user doing it.
    waited_minutes: int
