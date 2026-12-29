"""Dev-only direct agent invocation.

Runs the executor agent directly, skipping the comms front door, so tests and
coding agents can exercise it in isolation instead of always driving the full
comms → executor chain. Reuses the production preparation path
(prepare_executor_execution) so a direct run can never drift from what
call_executor does. Integrations are reached the way production reaches them:
the task asks the executor to activate one. Mounted only in development behind
the auth bypass — see create_app. Under GAIA_SIM_MODE the graphs already resolve to the
scripted LLM stub, so directive-bearing tasks run deterministically.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from typing import cast
from uuid import uuid4

from langchain_core.messages import AIMessage, AnyMessage, ToolCall, ToolMessage

from app.agents.core.subagents.call_record import tool_call_failed
from app.agents.core.subagents.subagent_runner import (
    SubagentOutcome,
    execute_subagent_stream,
    prepare_executor_execution,
)
from app.agents.llm.lane import AgentRole, dev_option_for
from app.agents.tools.core.shown_args import shown_tool_args
from app.constants.log_tags import LogTag
from app.helpers.agent_helpers import AgentIdentity, AgentLane, AgentTurn, build_agent_config
from app.models.agent_models import AgentConfigurable, AgentRunnableConfig, AgentUserContext
from app.schemas.dev_schemas import DevAgentRunResponse, DevRunUsage, DevToolCall
from app.services.dev_service import ensure_dev_conversation, require_dev_user
from app.utils.errors import create_error
from app.utils.user_preferences_utils import onboarding_preferences
from shared.py.wide_events import log

_MAX_ARGS_PREVIEW_CHARS = 200


@dataclass(frozen=True)
class _ModelUsageSnapshot:
    """Running model-accounting totals captured from the request wide event."""

    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0


def _non_negative_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value))
    return 0


def _non_negative_float(value: object) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, int | float):
        return max(0.0, float(value))
    return 0.0


def _snapshot_model_usage() -> _ModelUsageSnapshot:
    """Read the current request's accumulated model usage from the wide event."""
    model = log.get().get("model")
    if not isinstance(model, Mapping):
        return _ModelUsageSnapshot()
    return _ModelUsageSnapshot(
        input_tokens=_non_negative_int(model.get("input_tokens")),
        cached_tokens=_non_negative_int(model.get("cached_tokens")),
        output_tokens=_non_negative_int(model.get("output_tokens")),
        reasoning_tokens=_non_negative_int(model.get("reasoning_tokens")),
        cost_usd=_non_negative_float(model.get("cost_usd")),
    )


def _extract_run_usage(before: _ModelUsageSnapshot, outcome: SubagentOutcome) -> DevRunUsage | None:
    """Compute token usage, cost, and model-call count spent by this direct run."""
    after = _snapshot_model_usage()
    input_tokens = max(0, after.input_tokens - before.input_tokens)
    cached_tokens = max(0, after.cached_tokens - before.cached_tokens)
    output_tokens = max(0, after.output_tokens - before.output_tokens)
    reasoning_tokens = max(0, after.reasoning_tokens - before.reasoning_tokens)
    cost_usd = round(max(0.0, after.cost_usd - before.cost_usd), 6)
    has_spend = bool(input_tokens or output_tokens or cost_usd > 0.0)
    llm_calls = outcome.turns if outcome.turns > 0 else (1 if has_spend else 0)
    if llm_calls == 0 and not has_spend:
        return None
    return DevRunUsage(
        input_tokens=input_tokens,
        cached_tokens=cached_tokens,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning_tokens,
        cost_usd=cost_usd,
        llm_calls=llm_calls,
    )


def _format_args_preview(args: Mapping[str, object]) -> str:
    if not args:
        return ""
    rendered = json.dumps(args, separators=(",", ":"), ensure_ascii=False, default=str)
    if len(rendered) <= _MAX_ARGS_PREVIEW_CHARS:
        return rendered
    return rendered[:_MAX_ARGS_PREVIEW_CHARS] + "..."


def _extract_tool_calls(messages: Sequence[AnyMessage]) -> list[DevToolCall]:
    """Build a concise tool-call trace from the run's streamed AI and Tool messages."""
    results_by_id: dict[str, ToolMessage] = {
        message.tool_call_id: message
        for message in messages
        if isinstance(message, ToolMessage) and message.tool_call_id
    }
    tool_calls: list[DevToolCall] = []
    call: ToolCall
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            name = str(call.get("name") or "")
            if not name:
                continue
            shown = shown_tool_args(name, call.get("args") or {})
            call_id = call.get("id")
            result = results_by_id.get(call_id) if isinstance(call_id, str) else None
            tool_calls.append(
                DevToolCall(
                    name=name,
                    args_preview=_format_args_preview(shown),
                    failed=tool_call_failed(result) if result is not None else False,
                )
            )
    return tool_calls


async def _dev_base_configurable(
    email: str, conversation_id: str | None, agent_name: str, model: str | None = None
) -> tuple[AgentConfigurable, str, str]:
    """Resolve the dev user and build the parent configurable a direct run needs.

    Returns configurable, user_id, and conversation_id, minting the id when
    absent so multi-turn behavior is testable. model is a DEV_MODEL_OPTIONS
    key; unset means DEV_DEFAULT_MODEL, matching the env pin real chat uses.
    """
    user_doc = await require_dev_user(email)
    user_id = user_doc.id
    cid = conversation_id or str(uuid4())
    user: AgentUserContext = {
        "user_id": user_id,
        "email": user_doc.email,
        "name": user_doc.name,
    }
    user_preferences, writing_style = onboarding_preferences(user_doc.onboarding)
    config: AgentRunnableConfig = await build_agent_config(
        identity=AgentIdentity(
            conversation_id=cid,
            user=user,
            agent_name=agent_name,
        ),
        # A direct dev run is top-level, so it resolves its own lane. Before
        # this it resolved none at all, which is why the dev harness quietly
        # ran a different model than real chat.
        lane=AgentLane(
            role=AgentRole.EXECUTOR,
            dev_option=dev_option_for(model, use_defaults=model is None),
        ),
        # A real chat run always has one, and the approval gate refuses every gated call without it.
        turn=AgentTurn(
            user_preferences=user_preferences,
            writing_style=writing_style,
            stream_id=str(uuid4()),
        ),
    )
    return cast(AgentConfigurable, config["configurable"]), user_id, cid


async def run_executor_direct(
    email: str, task: str, conversation_id: str | None = None, model: str | None = None
) -> DevAgentRunResponse:
    """Run the executor agent directly with a task, returning its final message."""
    configurable, user_id, cid = await _dev_base_configurable(
        email, conversation_id, "executor_agent", model
    )
    await ensure_dev_conversation(user_id, cid)
    ctx, error = await prepare_executor_execution(task=task, configurable=configurable)
    if ctx is None:
        raise create_error(
            message="Executor agent unavailable",
            why=error or "prepare_executor_execution returned no context",
            status_code=503,
        )
    before_usage = _snapshot_model_usage()
    outcome = await execute_subagent_stream(ctx)
    usage = _extract_run_usage(before_usage, outcome)
    tool_calls = _extract_tool_calls(outcome.run_messages)
    log.info(
        f"{LogTag.DEV} ran executor directly",
        email=email,
        user_id=user_id,
        conversation_id=cid,
        response_length=len(outcome.text),
        tool_calls_count=len(tool_calls),
        llm_calls=usage.llm_calls if usage is not None else 0,
    )
    run_configurable: AgentConfigurable = ctx.configurable
    return DevAgentRunResponse(
        user_id=user_id,
        conversation_id=cid,
        thread_id=run_configurable.get("thread_id", ""),
        agent=ctx.agent_name,
        message=outcome.text,
        converged=not outcome.stalled,
        usage=usage,
        tool_calls=tool_calls,
    )
