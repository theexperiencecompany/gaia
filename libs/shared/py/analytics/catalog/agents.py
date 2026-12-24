"""Agent run, tool and background LLM events."""

from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.properties import Identifier, ModelId

__all__ = [
    "AgentRunCompleted",
    "AgentRunFailed",
    "AgentRunStarted",
    "AiLlmCallCompleted",
    "QuestionAnswered",
    "QuestionAsked",
    "ToolExecuteFailed",
    "ToolUsed",
    "WaitResumed",
]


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
    # Run-watcher counters (executor only): turns span pauses of one job.
    turns: int | None = None
    segments: int | None = None
    spawns: int | None = None
    checkins: int | None = None
    watch_cut: Identifier | None = None


class AgentRunStarted(_AgentRunEvent):
    """A comms or executor run (or a resumed executor segment) started."""

    event: ClassVar[str] = "agent:run_started"
    budget_per_user_day: ClassVar[int] = 500


class AgentRunCompleted(_AgentRunEndedEvent):
    """An agent run finished successfully."""

    event: ClassVar[str] = "agent:run_completed"
    budget_per_user_day: ClassVar[int] = 500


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
    # An LlmJob and an LlmStep value: the work the call was for, and what it did inside it.
    job: Identifier | None = None
    step: Identifier | None = None
    agent_name: Identifier
    background: bool
    charge_to_budget: bool
    model: ModelId
    model_served: ModelId | None = None
    provider: Identifier | None = None
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cache_write_tokens: int = 0
    reasoning_tokens: int
    total_tokens: int
    cost_usd: float
    cost_source: Literal["provider", "table", "estimated", "unpriced"]
    status: Literal["ok", "error"]
    error_family: Identifier | None = None
    finish_reason: Identifier | None = None
    duration_ms: float | None = None
    channel: Identifier | None = None
    generation_id: Identifier | None = None
    conversation_id: Identifier | None = None
    task_id: Identifier | None = None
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


class QuestionAsked(ServerEvent):
    """A run ended waiting on the user's answer to one question (ask_user)."""

    event: ClassVar[str] = "agent:question_asked"
    budget_per_user_day: ClassVar[int] = 50

    # A WaiterKind value: what the answer continues.
    waiter: Identifier


class QuestionAnswered(ServerEvent):
    """A run's open question was closed: the user's reply or the awaited event continued it, a new run replaced it, or its task ended."""

    event: ClassVar[str] = "agent:question_answered"
    budget_per_user_day: ClassVar[int] = 50

    via: Literal["reply", "event", "new_run", "task_over"]
    # A WaiterKind value: what the answer continued.
    waiter: Identifier
    # Minutes between the ask and its answer.
    waited_minutes: int
