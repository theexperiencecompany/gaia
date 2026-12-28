"""LLM accounting middleware: the budget wall, step index, call latency and the HWM signal.

What a step cost is the recorder's (tests/unit/services/test_llm_metering*.py).
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
import time
from typing import Any, ClassVar, cast
from unittest.mock import AsyncMock, patch

from langchain.agents.middleware.types import AgentState, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.runtime import Runtime
from prometheus_client import REGISTRY
import pytest

from app.agents.llm.lane import ModelLane
from app.agents.middleware import accounting
from app.agents.middleware.accounting import (
    LLMAccountingMiddleware,
    _latest_ai_message,
)
from app.config.rate_limits import get_daily_cost_budget_usd
from app.config.settings import settings
from app.constants import fixed_messages
from app.constants.llm import (
    AGENT_RECURSION_LIMIT,
    BUDGET_WRAPUP_REMAINING_FRACTION,
    DEFAULT_MAX_TOKENS,
    NO_PROGRESS_WRAPUP_NOTICE,
    OPENING_STEP_METADATA_KEY,
    PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION,
    PRO_MONTHLY_COST_BUDGET_USD,
    RECURSION_HWM_FRACTION,
    STOP_ANSWER_METADATA_KEY,
    UNKNOWN_MODEL_NAME,
    LLMProviderName,
)
from app.constants.log_tags import LogTag
from app.models.payment_models import PlanType
from app.services import cost_budget
from app.services.cost_budget import (
    BUDGET_WRAPUP_NOTICE,
    BudgetCheck,
    is_budget_wrapup_threshold,
)
from app.services.limit_hits import LimitHitOrigin
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import LimitWindow
from shared.py.wide_events import log
from tests.helpers import unchecked

#: A stored lane, whole: to_configurable writes every key, so a fixture must too.
_LANE: dict[str, object] = {
    "provider": "gemini",
    "model": "gemini-3-pro",
    "reasoning": None,
    "provider_pin": None,
    "max_input_tokens": DEFAULT_MAX_TOKENS,
}

#: A real ObjectId-format id: a budget stop records the refusal against it.
USER_ID = "6812f0b3c9a14e2b7d5a91cd"

CONFIG: dict[str, Any] = {
    "configurable": {
        "thread_id": "conv-1",
        "lane": _LANE,
        "user_id": USER_ID,
    }
}


def _ai(
    input_tokens: int = 100,
    output_tokens: int = 20,
    cached: int = 0,
    reasoning: int = 0,
    **kwargs: Any,
) -> AIMessage:
    return AIMessage(
        content="response",
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "input_token_details": {"cache_read": cached},
            "output_token_details": {"reasoning": reasoning},
        },
        **kwargs,
    )


def _state(message: AIMessage) -> AgentState[Any]:
    return {"messages": [HumanMessage(content="ask"), message]}


def _accounting_env(config: dict[str, Any] = CONFIG) -> AbstractContextManager[object]:
    return patch.object(accounting, "current_run_config", lambda: config)


_WITHIN_BUDGET = BudgetCheck(None, None, None)


async def _answering_handler(_request: Any) -> Any:
    return ModelResponse(result=[_ai()])


@contextmanager
def _timed_env(clock: list[float]) -> Generator[None]:
    """Run under the lane config, within budget, on a pinned clock."""
    with (
        _accounting_env(_CHILD_CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=_WITHIN_BUDGET)),
        patch.object(time, "monotonic", side_effect=clock),
    ):
        yield


async def _call(
    mw: LLMAccountingMiddleware,
    message: AIMessage,
    config: dict[str, Any] = CONFIG,
) -> dict[str, Any]:
    """Drive one before/after model pair and return the emitted model context."""
    config_patch = _accounting_env(config)
    with config_patch:
        await mw.abefore_model({"messages": []}, Runtime())
        await mw.aafter_model(_state(message), Runtime())
    return dict(log.get().get("model") or {})


@pytest.fixture(autouse=True)
def _fresh_wide_event() -> None:
    log.reset()


# --- _latest_ai_message ------------------------------------------------------- #


def test_latest_ai_message_picks_the_most_recent_one() -> None:
    messages: list[AnyMessage] = [
        AIMessage(content="first"),
        HumanMessage(content="h"),
        AIMessage(content="last"),
    ]
    picked = _latest_ai_message(messages)
    assert picked is not None and picked.content == "last"


def test_latest_ai_message_is_none_without_any_ai_message() -> None:
    assert _latest_ai_message([HumanMessage(content="h")]) is None


def test_latest_ai_message_tolerates_empty_and_none_histories() -> None:
    assert _latest_ai_message([]) is None
    assert _latest_ai_message(cast(Any, None)) is None


# --- the ledger row's identity ------------------------------------------------- #
# The graph lane meters most of GAIA's spend; each field below has no other source once the log line expires.


_CHILD_CONFIG: dict[str, Any] = {
    "configurable": {
        # The wrapped child-agent thread — deliberately NOT the conversation id,
        # which is the whole reason both are carried.
        "thread_id": "executor_conv-1",
        "conversation_id": "conv-1",
        "workflow_id": "wf-1",
        "root_request_id": "req-1",
        "lane": _LANE,
        "user_id": USER_ID,
    }
}


async def test_the_dev_unlimited_flag_lets_the_model_call_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real budget check runs here: under the flag it once returned None, and every model call raised AttributeError."""
    monkeypatch.setattr(settings, "DEV_UNLIMITED_RATE_LIMITS", True)
    config_patch = _accounting_env(_CHILD_CONFIG)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    reply = ModelResponse(result=[_ai()])

    async def _handler(_request: Any) -> Any:
        return reply

    with config_patch:
        response = await mw.awrap_model_call(_model_request(), _handler)

    assert response is reply


async def test_a_raised_model_call_leaves_no_stamp_behind() -> None:
    """Unconsumed stamps would grow per failure and let the next call report the failed call's latency."""
    config_patch = _accounting_env(_CHILD_CONFIG)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")

    async def _handler(_request: Any) -> Any:
        raise RuntimeError("provider down")

    with (
        config_patch,
        patch.object(
            accounting,
            "get_budget_stop_reason",
            AsyncMock(return_value=_WITHIN_BUDGET),
        ),
    ):
        await mw.abefore_model({"messages": []}, Runtime())
        with pytest.raises(RuntimeError):
            await mw.awrap_model_call(_model_request(), _handler)

    assert mw._invoke_ms == {}
    assert mw._start_ts == {}


async def test_metered_call_observes_llm_call_histogram() -> None:
    mw = LLMAccountingMiddleware(agent_name="comms_agent")

    before = (
        REGISTRY.get_sample_value(
            "llm_call_seconds_count", {"model": "gemini-3-pro", "agent": "comms_agent"}
        )
        or 0.0
    )
    with _timed_env([100.0, 100.4994]):
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.aafter_model(_state(_ai()), Runtime())

    assert (
        REGISTRY.get_sample_value(
            "llm_call_seconds_count", {"model": "gemini-3-pro", "agent": "comms_agent"}
        )
        == before + 1
    )


async def test_metered_call_records_the_exact_provider_seconds() -> None:
    """The sample is provider wall time in seconds, pinned so a wrong unit cannot hide behind a count."""
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    labels = {"model": "gemini-3-pro", "agent": "comms_agent"}
    before = REGISTRY.get_sample_value("llm_call_seconds_sum", labels) or 0.0

    with _timed_env([100.0, 100.4994]):
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.aafter_model(_state(_ai()), Runtime())

    # 499 ms of provider time -> 0.499 s.
    assert REGISTRY.get_sample_value("llm_call_seconds_sum", labels) == before + 499 / 1000.0


# --- the emitted model context ------------------------------------------------ #


async def test_a_turn_with_no_model_response_emits_nothing() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        assert (
            await mw.aafter_model(
                cast(AgentState[Any], {"messages": [HumanMessage(content="h")]}), Runtime()
            )
            is None
        )
    assert "model" not in log.get()


async def test_state_exposed_as_an_object_is_read_through_its_attribute() -> None:
    class ObjectState:
        messages: ClassVar[list[AIMessage]] = [_ai()]

    mw = LLMAccountingMiddleware(agent_name="a")
    config_patch = _accounting_env()
    with config_patch:
        await mw.aafter_model(cast(AgentState[Any], ObjectState()), cast(Any, None))

    assert log.get()["model"]["step_index"] == 1


# --- handoff latency ---------------------------------------------------------- #


async def test_handoff_latency_is_the_gap_between_the_two_hooks_in_ms() -> None:
    clock = iter([10.0, 10.25])  # 250ms apart
    mw = LLMAccountingMiddleware(agent_name="a")
    config_patch = _accounting_env()
    with (
        config_patch,
        patch.object(time, "monotonic", lambda: next(clock)),
    ):
        await mw.abefore_model({"messages": []}, Runtime())
        await mw.aafter_model(_state(_ai()), Runtime())

    assert log.get()["model"]["handoff_latency_ms"] == 250.0


async def test_handoff_latency_is_zero_when_the_pre_hook_never_ran() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    config_patch = _accounting_env()
    with config_patch:
        await mw.aafter_model(_state(_ai()), Runtime())
    assert log.get()["model"]["handoff_latency_ms"] == 0.0


async def test_the_start_timestamp_is_consumed_by_the_call_it_belongs_to() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    await _call(mw, _ai())
    assert "conv-1" not in mw._start_ts  # key dropped, not left to accumulate


# --- step index --------------------------------------------------------------- #


async def test_step_index_increments_once_per_model_call() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    for expected in (1, 2, 3):
        model = await _call(mw, _ai())
        assert model["step_index"] == expected


async def test_step_index_is_tracked_separately_per_thread() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    other = {"configurable": {"thread_id": "conv-2", "model_name": "m"}}
    await _call(mw, _ai())
    await _call(mw, _ai())
    model = await _call(mw, _ai(), config=other)

    assert model["step_index"] == 1
    assert mw._step_counts == {"conv-1": 2, "conv-2": 1}


def test_thread_id_falls_back_to_the_stream_id() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    assert mw._thread_id({"configurable": {"stream_id": "stream-9"}}) == "stream-9"


def test_thread_id_prefers_the_thread_over_the_stream() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    assert mw._thread_id({"configurable": {"thread_id": "t", "stream_id": "s"}}) == "t"


def test_thread_id_is_unknown_without_any_identifier() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    assert mw._thread_id({}) == "unknown"
    assert mw._thread_id(unchecked({"configurable": None})) == "unknown"


# --- budget wall / wrap-up notice --------------------------------------------- #


def _stop_reply(text: str) -> AIMessage:
    """Build the reply the budget wall writes in place of a model call."""
    return AIMessage(content=text, response_metadata={STOP_ANSWER_METADATA_KEY: True})


#: The fixed line a free user's reply ends on when today's allowance bound.
FREE_DAILY_STOP = fixed_messages.REPLY_STOPPED_DAY + fixed_messages.PRO_LIFTS_IT


def _model_request(messages: list[Any] | None = None) -> ModelRequest:
    return ModelRequest(model=cast(Any, None), messages=messages or [HumanMessage(content="hi")])


def _recording_handler() -> tuple[list[ModelRequest], Any]:
    captured: list[ModelRequest] = []

    async def handler(request: ModelRequest) -> ModelResponse:
        captured.append(request)
        return ModelResponse(result=[AIMessage(content="ok")])

    return captured, handler


def _has_wrapup_notice(request: ModelRequest) -> bool:
    return any(
        isinstance(m, HumanMessage) and m.content == BUDGET_WRAPUP_NOTICE for m in request.messages
    )


async def test_budget_wrapup_notice_injected_once_when_spend_crosses_threshold() -> None:
    budget = get_daily_cost_budget_usd(PlanType.FREE)
    spent = budget * (1 - BUDGET_WRAPUP_REMAINING_FRACTION)  # exactly at the threshold
    check = BudgetCheck(None, spent, PlanType.FREE)
    mw = LLMAccountingMiddleware(agent_name="a")
    captured, handler = _recording_handler()

    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
    ):
        await mw.awrap_model_call(_model_request(), handler)
        await mw.awrap_model_call(_model_request(), handler)

    assert len(captured) == 2
    assert _has_wrapup_notice(captured[0])
    assert not _has_wrapup_notice(captured[1])  # already emitted for this thread

    notices = [w for w in log.get().get("warnings", []) if w.get("msg") == "budget_wrapup_notice"]
    assert notices == [
        {
            "msg": "budget_wrapup_notice",
            "event_name": "budget_wrapup_notice",
            "agent_name": "a",
            "user_id": USER_ID,
            "thread_id": "conv-1",
            "spent": spent,
            "budget": budget,
        }
    ]


async def test_budget_wrapup_notice_not_injected_below_threshold() -> None:
    budget = get_daily_cost_budget_usd(PlanType.FREE)
    spent = budget * (1 - BUDGET_WRAPUP_REMAINING_FRACTION) - 0.0001  # just under
    check = BudgetCheck(None, spent, PlanType.FREE)
    mw = LLMAccountingMiddleware(agent_name="a")
    captured, handler = _recording_handler()

    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
    ):
        await mw.awrap_model_call(_model_request(), handler)

    assert len(captured) == 1
    assert not _has_wrapup_notice(captured[0])
    assert "warnings" not in log.get() or not any(
        w.get("msg") == "budget_wrapup_notice" for w in log.get()["warnings"]
    )


async def test_hard_wall_stop_short_circuits_and_skips_the_wrapup_notice() -> None:
    # Spend is already past the hard wall (far above the wrap-up threshold too) —
    # the stop text must win and the handler must never run.
    check = BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 999.0, PlanType.FREE)
    mw = LLMAccountingMiddleware(agent_name="a")
    handler = AsyncMock()

    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
    ):
        response = await mw.awrap_model_call(_model_request(), handler)

    handler.assert_not_called()
    assert response.result == [_stop_reply(FREE_DAILY_STOP)]
    assert not any(w.get("msg") == "budget_wrapup_notice" for w in log.get().get("warnings", []))


async def test_a_turn_the_budget_wall_stopped_calls_no_model_and_counts_no_step() -> None:
    """Counted as a step, 2,492 stopped turns a month read as free calls to an "unknown" model."""
    check = BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 999.0, PlanType.FREE)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    model_call = AsyncMock()
    with (
        _accounting_env(_CHILD_CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
    ):
        await mw.abefore_model({"messages": []}, Runtime())
        response = await mw.awrap_model_call(_model_request(), model_call)
        await mw.aafter_model(_state(cast(AIMessage, response.result[0])), Runtime())

    model_call.assert_not_awaited()
    assert "model" not in log.get()
    assert mw._start_ts == {}


async def test_the_wall_is_checked_against_the_callers_user_plan_and_request_tree() -> None:
    # Every argument comes off the run's configurable. Reading the wrong bag
    # checks a budget that belongs to nobody, and the wall silently stops
    # binding for the user who is actually spending.
    seen: list[tuple[Any, ...]] = []

    async def spy(*args: Any) -> BudgetCheck:
        seen.append(args)
        return BudgetCheck(None, None, None)

    config = {
        "configurable": {
            "thread_id": "conv-1",
            "user_id": USER_ID,
            "plan_type": "pro",
            "root_request_id": "req-9",
        }
    }
    mw = LLMAccountingMiddleware(agent_name="a")
    _captured, handler = _recording_handler()
    with (
        patch.object(accounting, "current_run_config", lambda: config),
        patch.object(accounting, "get_budget_stop_reason", spy),
    ):
        await mw.awrap_model_call(_model_request(), handler)

    assert seen == [(USER_ID, PlanType.PRO, "req-9")]


async def test_a_budget_check_failure_fails_open_and_still_runs_the_model() -> None:
    # Redis being down must not take the turn down with it — the model call goes
    # through unchanged and the failure is logged rather than swallowed.
    mw = LLMAccountingMiddleware(agent_name="a")
    captured, handler = _recording_handler()
    broken = AsyncMock(side_effect=RuntimeError("redis down"))

    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", broken),
    ):
        response = await mw.awrap_model_call(_model_request(), handler)

    assert len(captured) == 1
    assert not _has_wrapup_notice(captured[0])
    assert response.result == [AIMessage(content="ok")]
    assert any(
        w["msg"] == f"{LogTag.AGENT} Budget check failed (failing open)"
        for w in log.get().get("warnings", [])
    )


async def test_a_winding_down_run_is_sent_with_no_tools_and_told_why() -> None:
    mw = LLMAccountingMiddleware(agent_name="spawned_subagent")
    captured, handler = _recording_handler()
    request = ModelRequest(
        model=cast(Any, None), messages=[HumanMessage(content="hi")], tools=[{"name": "look_up"}]
    )
    winding = {"configurable": {**CONFIG["configurable"], "winding_down": True}}
    with (
        patch.object(accounting, "current_run_config", lambda: winding),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=_WITHIN_BUDGET)),
    ):
        await mw.awrap_model_call(request, handler)

    [sent] = captured
    assert (sent.tools, sent.messages[-1].content) == ([], NO_PROGRESS_WRAPUP_NOTICE)


#: A chat run's config: its conversation is its thread.
CHAT_CONFIG: dict[str, Any] = {
    "configurable": {**CONFIG["configurable"], "conversation_id": "conv-1"}
}


async def _run_stopped_call(check: BudgetCheck, config: dict[str, Any] = CHAT_CONFIG) -> list[Any]:
    """Drive one stopped call; return the streamed frames."""
    frames: list[Any] = []
    mw = LLMAccountingMiddleware(agent_name="a")
    with (
        patch.object(accounting, "current_run_config", lambda: config),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
        patch.object(accounting, "current_stream_writer", lambda: frames.append),
    ):
        await mw.awrap_model_call(_model_request(), AsyncMock())
    return frames


async def test_the_budget_stop_streams_a_rate_limit_card_a_free_user_can_act_on() -> None:
    # Without the card the frontend renders the bare stop sentence, with no
    # reset time and no way to upgrade — the stop reads as a broken chat.
    reset_at = datetime(2030, 1, 2, tzinfo=UTC)
    frames = await _run_stopped_call(
        BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 999.0, PlanType.FREE, reset_at=reset_at)
    )

    assert len(frames) == 1
    tool_data = frames[0]["tool_data"]
    assert tool_data["tool_name"] == "rate_limit_data"
    assert tool_data["data"] == {
        "feature": "daily_usage",
        "plan_required": "pro",
        "reset_time": reset_at.isoformat(),
        "current_plan": "free",
        "message": FREE_DAILY_STOP,
    }


@pytest.mark.regression
async def test_a_task_size_stop_card_names_the_task_size_wall_with_no_reset() -> None:
    """Regression: the per-run ceiling arrived on Telegram as "your chat messages limit" with a daily reset."""
    frames = await _run_stopped_call(
        BudgetCheck(cost_budget.BudgetWall.TASK_SIZE, 0.01, PlanType.PRO)
    )

    assert frames[0]["tool_data"]["data"] == {
        "feature": "task_size",
        "plan_required": None,
        "reset_time": None,
        "current_plan": "pro",
        "message": fixed_messages.REPLY_STOPPED_REQUEST,
    }


async def test_a_monthly_stop_card_names_the_monthly_wall_and_the_day_it_resets() -> None:
    """The month's allowance lifts on the billing day, not tomorrow: the card carries that day."""
    reset_at = datetime(2030, 1, 15, tzinfo=UTC)
    frames = await _run_stopped_call(
        BudgetCheck(cost_budget.BudgetWall.MONTHLY_USAGE, 0.0, PlanType.PRO, 30.0, reset_at)
    )

    assert frames[0]["tool_data"]["data"] == {
        "feature": "monthly_usage",
        "plan_required": None,
        "reset_time": reset_at.isoformat(),
        "current_plan": "pro",
        "message": "I stopped partway because you've used this month's allowance. "
        "It resets on January 15.",
    }


async def test_the_budget_stop_card_offers_a_paid_user_no_upgrade() -> None:
    frames = await _run_stopped_call(
        BudgetCheck(
            cost_budget.BudgetWall.DAILY_USAGE,
            999.0,
            PlanType.PRO,
            reset_at=datetime(2030, 1, 2, tzinfo=UTC),
        )
    )

    data = frames[0]["tool_data"]["data"]
    assert data["plan_required"] is None
    assert data["current_plan"] == "pro"


async def test_a_missing_stream_writer_never_breaks_the_stop() -> None:
    # Workflows, bots and voice run with no stream to write to; the stop text
    # still has to come back.
    mw = LLMAccountingMiddleware(agent_name="a")
    check = BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 999.0, PlanType.FREE)
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
    ):
        response = await mw.awrap_model_call(_model_request(), AsyncMock())

    assert response.result == [_stop_reply(FREE_DAILY_STOP)]


@pytest.mark.parametrize(
    ("check", "line"),
    [
        (
            BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 999.0, PlanType.PRO),
            "I stopped partway because you've used today's allowance.",
        ),
        (
            BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 999.0, PlanType.FREE),
            "I stopped partway because you've used today's allowance. "
            "Pro gives you a lot more room.",
        ),
        (
            BudgetCheck(cost_budget.BudgetWall.TASK_SIZE, 0.01, PlanType.FREE),
            "That was too big to finish in one go, so I stopped partway. "
            "Try a smaller piece of it.",
        ),
    ],
    ids=["pro-daily", "free-daily", "task-size"],
)
async def test_a_stopped_reply_ends_on_the_fixed_line_for_its_limit(
    check: BudgetCheck, line: str
) -> None:
    """Founder: a limit is a fixed event, so its line is fixed text, never a model call."""
    mw = LLMAccountingMiddleware(agent_name="a")
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
    ):
        response = await mw.awrap_model_call(_model_request(), AsyncMock())

    assert response.result == [_stop_reply(line)]


@pytest.mark.parametrize("flag", [STOP_ANSWER_METADATA_KEY, OPENING_STEP_METADATA_KEY])
async def test_a_reply_code_wrote_is_no_step_to_count(flag: str) -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    written = AIMessage(content="", response_metadata={flag: True})
    with _accounting_env():
        await mw.abefore_model(_state(_ai()), Runtime())
        assert await mw.aafter_model(_state(written), Runtime()) is None
        assert "model" not in log.get()

        # The step's own start time went with it, so the next step is timed from its own.
        assert not any(mw._start_ts.values())
        await mw.aafter_model(_state(_ai()), Runtime())
        assert log.get()["model"]["step_index"] == 1


def test_a_plan_with_no_configured_budget_never_reaches_the_wrapup_threshold() -> None:
    # A budget of 0 makes `spent >= 0` true from the first request, telling every run to wrap up before it began.
    # Lives here, not beside is_budget_wrapup_threshold, because mutation_matrix.py mutates cost_budget.py against
    # the alphabetically first referencing test file, and middleware/ sorts before services/.
    with patch("app.services.cost_budget.get_daily_cost_budget_usd", return_value=0.0):
        assert is_budget_wrapup_threshold(0.0, PlanType.FREE) is False
        assert is_budget_wrapup_threshold(5.0, PlanType.FREE) is False


# --- recursion high-water mark ------------------------------------------------ #


def _hwm_cap(recursion_limit: int) -> int:
    return max(1, int(recursion_limit * RECURSION_HWM_FRACTION))


def _hwm_events() -> list[dict[str, Any]]:
    return [w for w in log.get().get("warnings", []) if w.get("msg").startswith("recursion_high")]


async def test_no_high_water_mark_below_the_cap() -> None:
    limit = 10
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=limit)
    for _ in range(_hwm_cap(limit) - 1):
        await _call(mw, _ai())
    assert _hwm_events() == []


async def test_high_water_mark_fires_on_reaching_the_cap() -> None:
    limit = 10
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=limit)
    for _ in range(_hwm_cap(limit)):
        await _call(mw, _ai())

    events = _hwm_events()
    assert len(events) == 1
    assert events[0]["step_index"] == _hwm_cap(limit)
    assert events[0]["recursion_limit"] == limit
    assert events[0]["hwm_cap"] == _hwm_cap(limit)
    assert events[0]["agent_name"] == "a"
    assert events[0]["thread_id"] == "conv-1"
    assert events[0]["user_id"] == USER_ID


async def test_high_water_mark_is_emitted_only_once_per_thread() -> None:
    limit = 10
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=limit)
    for _ in range(_hwm_cap(limit) + 4):
        await _call(mw, _ai())
    assert len(_hwm_events()) == 1


async def test_a_tiny_recursion_limit_still_yields_a_usable_cap() -> None:
    # int(1 * 0.8) is 0; the floor keeps the signal from firing on step zero.
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=1)
    assert _hwm_events() == []
    await _call(mw, _ai())
    assert len(_hwm_events()) == 1
    assert _hwm_events()[0]["hwm_cap"] == 1


def test_the_default_recursion_limit_is_the_shipped_constant() -> None:
    assert LLMAccountingMiddleware(agent_name="a").recursion_limit == AGENT_RECURSION_LIMIT


# --- synchronous fallbacks ---------------------------------------------------- #


def test_sync_pre_hook_records_the_start_timestamp() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        assert mw.before_model({"messages": []}, Runtime()) is None
    # The stamp itself must be a clock reading: a None pushed here still puts a
    # key in the map, so a membership check alone would pass while every
    # handoff latency computed from it becomes a crash or a zero.
    [stamp] = mw._start_ts["conv-1"]
    assert isinstance(stamp, float)


def test_sync_post_hook_consumes_the_threads_start_stamp() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        mw.before_model({"messages": []}, Runtime())
        assert "conv-1" in mw._start_ts
        mw.after_model({"messages": []}, Runtime())
    # Consumed for THIS thread: a pop against the wrong key leaves the stamp to
    # be attributed to the next call on this conversation.
    assert "conv-1" not in mw._start_ts


def test_sync_post_hook_advances_the_step_and_emits_the_high_water_mark() -> None:
    limit = 5  # cap = 4
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=limit)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        for _ in range(_hwm_cap(limit)):
            assert mw.after_model({"messages": []}, Runtime()) is None

    assert mw._step_counts["conv-1"] == _hwm_cap(limit)
    events = _hwm_events()
    assert len(events) == 1
    assert events[0]["step_index"] == _hwm_cap(limit)
    assert events[0]["recursion_limit"] == limit


def test_sync_post_hook_stays_silent_below_the_cap() -> None:
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=10)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        mw.after_model({"messages": []}, Runtime())
    assert _hwm_events() == []


def test_a_tiny_recursion_limit_still_yields_a_usable_cap_on_the_sync_path() -> None:
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=1)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        mw.after_model({"messages": []}, Runtime())

    events = _hwm_events()
    assert len(events) == 1
    assert events[0]["hwm_cap"] == 1


def test_sync_high_water_mark_is_emitted_only_once_per_thread() -> None:
    limit = 5
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=limit)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        for _ in range(_hwm_cap(limit) + 4):
            mw.after_model({"messages": []}, Runtime())
    assert len(_hwm_events()) == 1


def test_sync_and_async_paths_share_one_step_counter() -> None:
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=10)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        mw.after_model({"messages": []}, Runtime())
        mw.after_model({"messages": []}, Runtime())
    assert mw._step_counts["conv-1"] == 2


# --- the llm_call event itself ------------------------------------------------ #


# --- the lane the call is priced against -------------------------------------- #


_SERVING_LANE = ModelLane(
    provider=LLMProviderName.OPENROUTER,
    model="deepseek/deepseek-v4-flash-0731",
    reasoning=None,
    provider_pin=None,
)


@pytest.mark.parametrize(
    ("metadata", "lane", "served"),
    [
        (
            {"gaia_fell_back": True, "gaia_fallback_model": "gemini-3.1-flash-lite"},
            _SERVING_LANE,
            "gemini-3.1-flash-lite",
        ),
        (
            {"gaia_fell_back": False, "gaia_fallback_model": "gemini-3.1-flash-lite"},
            _SERVING_LANE,
            "deepseek/deepseek-v4-flash-0731",
        ),
        ({"gaia_fell_back": True}, _SERVING_LANE, "deepseek/deepseek-v4-flash-0731"),
        ({}, None, UNKNOWN_MODEL_NAME),
    ],
    ids=["fallback-served", "fallback-named-but-not-taken", "fell-back-unnamed", "no-lane"],
)
def test_the_serving_model_is_the_fallback_only_when_one_answered(
    metadata: dict[str, object], lane: ModelLane | None, served: str
) -> None:
    assert (
        accounting._serving_model(AIMessage(content="x", response_metadata=metadata), lane)
        == served
    )


@pytest.mark.parametrize(
    ("fraction", "job", "expected"),
    [
        (PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION, "chat", [f"notify_monthly_heads_up_once:{USER_ID}"]),
        (PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION - 0.01, "chat", []),
        # The user's own next call sends it; the hidden review never does.
        (PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION, "day_review", []),
    ],
)
async def test_a_pro_call_in_the_monthly_heads_up_band_sends_the_heads_up(
    fraction: float, job: str, expected: list[str]
) -> None:
    check = BudgetCheck(None, 0.0, PlanType.PRO, PRO_MONTHLY_COST_BUDGET_USD * fraction)
    run = {"configurable": {**CONFIG["configurable"], "job": job}}
    spawned: list[str] = []

    def _spawn(coro: Any) -> None:
        spawned.append(f"{coro.__qualname__}:{coro.cr_frame.f_locals['user_id']}")
        coro.close()

    _, handler = _recording_handler()
    with (
        patch.object(accounting, "current_run_config", lambda: run),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
        patch.object(accounting, "spawn_background_task", _spawn),
    ):
        await LLMAccountingMiddleware(agent_name="a").awrap_model_call(_model_request(), handler)

    assert spawned == expected


async def test_a_run_with_no_user_sends_no_heads_up() -> None:
    check = BudgetCheck(None, 0.0, PlanType.PRO, PRO_MONTHLY_COST_BUDGET_USD * 0.9)
    spawned: list[Any] = []
    _, handler = _recording_handler()
    with (
        patch.object(accounting, "current_run_config", lambda: {"configurable": {}}),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
        patch.object(accounting, "spawn_background_task", spawned.append),
    ):
        await LLMAccountingMiddleware(agent_name="a").awrap_model_call(_model_request(), handler)

    assert spawned == []


_WALLS: list[tuple[cost_budget.BudgetWall, LimitWindow]] = [
    (cost_budget.BudgetWall.DAILY_USAGE, "day"),
    (cost_budget.BudgetWall.MONTHLY_USAGE, "month"),
    (cost_budget.BudgetWall.TASK_SIZE, "request"),
]


@pytest.mark.parametrize(("wall", "window"), _WALLS)
async def test_a_budget_stop_records_one_refusal_naming_its_wall(
    wall: cost_budget.BudgetWall, window: LimitWindow
) -> None:
    check = BudgetCheck(wall, 999.0, PlanType.PRO, reset_at=datetime(2030, 1, 15, tzinfo=UTC))
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
        patch.object(accounting, "capture_limit_hit") as hit,
        patch.object(accounting, "current_limit_origin", return_value=LimitHitOrigin.BACKGROUND),
    ):
        await LLMAccountingMiddleware(agent_name="a").awrap_model_call(
            _model_request(), AsyncMock()
        )

    hit.assert_called_once_with(
        UserId(USER_ID),
        "chat_messages",
        PlanType.PRO,
        origin=LimitHitOrigin.BACKGROUND,
        window=window,
    )


async def test_a_call_no_wall_stopped_records_no_refusal() -> None:
    check = BudgetCheck(None, 0.0, PlanType.PRO, 0.0)
    _, handler = _recording_handler()
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
        patch.object(accounting, "capture_limit_hit") as hit,
    ):
        await LLMAccountingMiddleware(agent_name="a").awrap_model_call(_model_request(), handler)

    hit.assert_not_called()
