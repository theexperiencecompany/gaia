"""LLM accounting middleware: usage extraction, cost, step index, HWM signal.

The middleware is the only place token spend is measured, so an arithmetic or
fallback mistake here is invisible until a bill arrives. Cost calculation is
stubbed (it is a pricing-table lookup, an external boundary); everything else
runs for real.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
import time
from typing import Any, ClassVar, cast
from unittest.mock import AsyncMock, patch

from langchain.agents.middleware.types import AgentState, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from prometheus_client import REGISTRY
import pytest

from app.agents.llm.lane import ModelLane
from app.agents.middleware import accounting
from app.agents.middleware.accounting import (
    LLMAccountingMiddleware,
    _latest_ai_message,
)
from app.config.model_pricing import calculate_token_cost
from app.config.rate_limits import get_daily_cost_budget_usd
from app.config.settings import settings
from app.constants.llm import (
    AGENT_RECURSION_LIMIT,
    BUDGET_WRAPUP_REMAINING_FRACTION,
    DEFAULT_MAX_TOKENS,
    LEDGER_WRAPUP_NOTICE,
    NO_PROGRESS_WRAPUP_NOTICE,
    PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION,
    PRO_MONTHLY_COST_BUDGET_USD,
    PROVIDER_NAME_METADATA_KEY,
    RECURSION_HWM_FRACTION,
    STOP_ANSWER_METADATA_KEY,
    UNKNOWN_MODEL_NAME,
    LLMProviderName,
)
from app.constants.log_tags import LogTag
from app.constants.notifications import LinkPurpose
from app.db.repositories.llm_calls import llm_calls_repository
from app.models.notification.notification_models import notification_id
from app.models.payment_models import PlanType
from app.models.tell_models import BudgetStopped, TellLink, WrittenTell
from app.services import cost_budget, llm_metering
from app.services.conversation import tell as tell_module
from app.services.cost_budget import (
    BUDGET_WRAPUP_NOTICE,
    BudgetCheck,
    is_budget_wrapup_threshold,
)
from app.services.limit_upsell import LimitHitOrigin
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import LimitWindow
from shared.py.wide_events import log
from tests.helpers import emitted_log_records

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


def _fixed_cost(
    *, model_name: str, input_tokens: int, output_tokens: int, cached_tokens: int
) -> dict[str, float]:
    """Stand-in for the pricing-table lookup: $0.001 per token, cached at half."""
    return {"total_cost": (input_tokens + output_tokens + cached_tokens / 2) / 1000}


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


def _accounting_env(config: dict[str, Any] = CONFIG):
    # Pricing + the budget write moved behind record_llm_call (llm_metering);
    # patch them there so these tests exercise the middleware against a fixed
    # price and no real Redis/Postgres.
    return (
        patch.object(accounting, "current_run_config", lambda: config),
        patch.object(llm_metering, "calculate_token_cost", _fixed_cost),
        patch.object(llm_metering, "record_model_call_usage", AsyncMock()),
    )


_WITHIN_BUDGET = BudgetCheck(None, None, None)


async def _answering_handler(_request: Any) -> Any:
    return ModelResponse(result=[_ai()])


@contextmanager
def _metered_env(clock: list[float]) -> Iterator[AsyncMock]:
    """Run under the ledger config, within budget, on a pinned clock; yield the record_llm_call spy."""
    config_patch, cost_patch, usage_patch = _accounting_env(_LEDGER_CONFIG)
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(accounting, "record_llm_call", AsyncMock(return_value=0.5)) as record,
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=_WITHIN_BUDGET)),
        patch.object(time, "monotonic", side_effect=clock),
    ):
        yield record


async def _call(
    mw: LLMAccountingMiddleware,
    message: AIMessage,
    config: dict[str, Any] = CONFIG,
) -> dict[str, Any]:
    """Drive one before/after model pair and return the emitted model context."""
    config_patch, cost_patch, usage_patch = _accounting_env(config)
    with config_patch, cost_patch, usage_patch:
        await mw.abefore_model({"messages": []}, None)
        await mw.aafter_model(_state(message), None)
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


_LEDGER_CONFIG: dict[str, Any] = {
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


async def _ledger_context(message: AIMessage, config: dict[str, Any] = _LEDGER_CONFIG) -> Any:
    """Drive one metered call and return the context handed to the ledger."""
    config_patch, cost_patch, usage_patch = _accounting_env(config)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(accounting, "record_llm_call", AsyncMock(return_value=0.5)) as record,
    ):
        await mw.abefore_model({"messages": []}, None)
        await mw.aafter_model(_state(message), None)
    return record.await_args.kwargs["context"]


async def test_the_metered_call_states_which_lane_and_whose_budget_it_is() -> None:
    context = await _ledger_context(_ai())

    assert context.agent_name == "comms_agent"
    # Graph work is the user's own turn: it is charged, and it is not background.
    # Flipping either books real spend into the wrong half of every COGS report.
    assert context.background is False
    assert context.charge_to_budget is True


async def test_the_metered_call_carries_both_the_conversation_and_its_lane_thread() -> None:
    """Recording only the wrapper or only the conversation loses the other id."""
    context = await _ledger_context(_ai())

    assert context.conversation_id == "conv-1"
    assert context.thread_id == "executor_conv-1"


async def test_a_run_with_no_conversation_id_states_its_absence() -> None:
    """The ledger derives one from the thread rather than inventing the string "None"."""
    context = await _ledger_context(_ai(), CONFIG)

    assert context.conversation_id is None
    assert context.thread_id == "conv-1"


async def test_the_metered_call_names_the_workflow_that_triggered_it() -> None:
    context = await _ledger_context(_ai())
    assert context.workflow_id == "wf-1"
    # No interactive source on this bag, so the workflow IS the channel.
    assert context.channel == "workflow"

    outside_a_workflow = await _ledger_context(_ai(), CONFIG)
    assert outside_a_workflow.workflow_id is None


async def test_the_surface_the_turn_came_from_reaches_the_ledger() -> None:
    """conversation_source was already on the configurable and simply unread."""
    config = {"configurable": {**_LEDGER_CONFIG["configurable"], "conversation_source": "slack"}}

    assert (await _ledger_context(_ai(), config)).channel == "slack"


async def test_a_graph_call_is_never_recorded_as_background_system_work() -> None:
    """Mislabeling it background would relabel most chat spend as system work nobody asked for."""
    bare = {
        "configurable": {
            "user_id": USER_ID,
            "lane": _LANE,
        }
    }

    assert (await _ledger_context(_ai(), bare)).channel is None


async def test_why_the_provider_stopped_reaches_the_ledger() -> None:
    """A run of length is a truncation bug that otherwise surfaces only as answers stopping mid-sentence."""
    message = _ai(response_metadata={"finish_reason": "length"})

    assert (await _ledger_context(message)).finish_reason == "length"


async def test_the_metered_call_records_what_the_provider_actually_served() -> None:
    """On a fallback or provider substitution, only the reply says what actually served — not the configured lane."""
    message = _ai(
        response_metadata={
            "model_name": "served/model",
            PROVIDER_NAME_METADATA_KEY: "StreamLake",
        }
    )

    context = await _ledger_context(message)

    assert context.model_served == "served/model"
    assert context.provider == "StreamLake"


async def test_a_reply_that_names_no_upstream_records_none_rather_than_a_guess() -> None:
    context = await _ledger_context(_ai())
    assert context.provider is None


async def test_the_metered_call_carries_the_generation_id_for_spot_audits() -> None:
    context = await _ledger_context(_ai(response_metadata={"id": "gen-abc123"}))
    assert context.generation_id == "gen-abc123"


async def test_the_provider_calls_wall_time_reaches_the_ledger_in_milliseconds() -> None:
    """Latency is measured in awrap_model_call and consumed by aafter_model; the clock is pinned, not slept, to prove the unit and precision."""
    mw = LLMAccountingMiddleware(agent_name="comms_agent")

    # 50.1234 ms of provider time. Deliberately not a round number: a value
    # that survives rounding to whole milliseconds is what distinguishes the real
    # measurement from one scaled, offset or rounded differently.
    with _metered_env([100.0, 100.4994]) as record:
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.aafter_model(_state(_ai()), None)

    assert record.await_args.kwargs["context"].duration_ms == 499


async def test_one_model_call_emits_exactly_one_llm_call_line_with_its_wall_time() -> None:
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    config_patch, cost_patch, usage_patch = _accounting_env(_LEDGER_CONFIG)

    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(llm_calls_repository, "create", AsyncMock()),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=_WITHIN_BUDGET)),
        patch.object(time, "monotonic", side_effect=[100.0, 100.4994]),
        emitted_log_records() as records,
    ):
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.aafter_model(_state(_ai()), None)

    (line,) = [record for record in records if record["message"] == "llm_call"]
    assert line["extra"]["duration_ms"] == 499


async def test_the_dev_unlimited_flag_lets_the_model_call_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real budget check runs here: under the flag it once returned None, and every model call raised AttributeError."""
    monkeypatch.setattr(settings, "DEV_UNLIMITED_RATE_LIMITS", True)
    config_patch, cost_patch, usage_patch = _accounting_env(_LEDGER_CONFIG)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    reply = ModelResponse(result=[_ai()])

    async def _handler(_request: Any) -> Any:
        return reply

    with config_patch, cost_patch, usage_patch:
        response = await mw.awrap_model_call(_model_request(), _handler)

    assert response is reply


async def test_a_call_the_budget_wall_stopped_reports_no_latency() -> None:
    """A zero here would read as an instant reply, not "never called"."""
    context = await _ledger_context(_ai())
    assert context.duration_ms is None


async def test_the_latency_is_consumed_by_the_call_it_measured() -> None:
    """The measurement is popped, not read, or a multi-step run reattributes one call's wall time to the next."""
    mw = LLMAccountingMiddleware(agent_name="comms_agent")

    with _metered_env([100.0, 100.4994]) as record:
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.aafter_model(_state(_ai()), None)
        await mw.aafter_model(_state(_ai()), None)

    assert record.await_args_list[0].kwargs["context"].duration_ms == 499
    assert record.await_args_list[1].kwargs["context"].duration_ms is None


async def test_overlapping_stamps_do_not_clobber() -> None:
    """Two in-flight stamps on one thread unwind LIFO, each aafter_model getting its own."""
    mw = LLMAccountingMiddleware(agent_name="comms_agent")

    with _metered_env([100.0, 100.4994, 200.0, 200.4994]) as record:
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.aafter_model(_state(_ai()), None)
        await mw.aafter_model(_state(_ai()), None)

    assert record.await_args_list[0].kwargs["context"].duration_ms == 499
    assert record.await_args_list[1].kwargs["context"].duration_ms == 499
    assert "executor_conv-1" not in mw._invoke_ms
    assert "executor_conv-1" not in mw._start_ts


async def test_a_raised_model_call_leaves_no_stamp_behind() -> None:
    """Unconsumed stamps would grow per failure and let the next call report the failed call's latency."""
    config_patch, cost_patch, usage_patch = _accounting_env(_LEDGER_CONFIG)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")

    async def _handler(_request: Any) -> Any:
        raise RuntimeError("provider down")

    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(
            accounting,
            "get_budget_stop_reason",
            AsyncMock(return_value=_WITHIN_BUDGET),
        ),
    ):
        await mw.abefore_model({"messages": []}, None)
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
    with _metered_env([100.0, 100.4994]):
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.aafter_model(_state(_ai()), None)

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

    with _metered_env([100.0, 100.4994]):
        await mw.awrap_model_call(_model_request(), _answering_handler)
        await mw.aafter_model(_state(_ai()), None)

    # 499 ms of provider time -> 0.499 s.
    assert REGISTRY.get_sample_value("llm_call_seconds_sum", labels) == before + 499 / 1000.0


async def test_the_metered_call_carries_the_request_tree_it_belongs_to() -> None:
    """root_request_id joins a comms turn to the executor calls it spawned."""
    config_patch, cost_patch, usage_patch = _accounting_env(_LEDGER_CONFIG)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(accounting, "record_llm_call", AsyncMock(return_value=0.5)) as record,
    ):
        await mw.aafter_model(_state(_ai()), None)

    assert record.await_args.kwargs["root_request_id"] == "req-1"


# --- the emitted model context ------------------------------------------------ #


async def test_a_call_in_a_chat_step_is_stamped_with_the_seq_that_caused_it() -> None:
    step = {"epoch": 1, "batch_start": 3, "cause_through": 17, "answers": [], "asked": True}
    config = {"configurable": {**_LEDGER_CONFIG["configurable"], "conversation_step": step}}
    config_patch, cost_patch, usage_patch = _accounting_env(config)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(accounting, "record_llm_call", AsyncMock(return_value=0.5)) as record,
    ):
        await mw.aafter_model(_state(_ai()), None)

    assert record.await_args.kwargs["context"].cause_seq == 17


async def test_a_call_outside_a_chat_step_has_no_cause_seq() -> None:
    config_patch, cost_patch, usage_patch = _accounting_env(_LEDGER_CONFIG)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(accounting, "record_llm_call", AsyncMock(return_value=0.5)) as record,
    ):
        await mw.aafter_model(_state(_ai()), None)

    assert record.await_args.kwargs["context"].cause_seq is None


async def test_model_context_carries_the_usage_and_identity_of_the_call() -> None:
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    model = await _call(mw, _ai(input_tokens=100, output_tokens=20, cached=40))

    assert model["name"] == "gemini-3-pro"
    assert model["provider"] == "gemini"
    assert model["agent_name"] == "comms_agent"
    assert model["input_tokens"] == 100
    assert model["output_tokens"] == 20
    assert model["cached_tokens"] == 40
    assert model["tokens_used"] == 120
    assert model["step_index"] == 1


async def test_cache_hit_rate_is_cached_over_input_tokens() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    model = await _call(mw, _ai(input_tokens=200, output_tokens=10, cached=50))
    assert model["cache_hit_rate"] == 0.25


async def test_cache_hit_rate_is_zero_when_nothing_was_sent() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    model = await _call(mw, _ai(input_tokens=0, output_tokens=0))
    assert model["cache_hit_rate"] == 0.0


async def test_successive_calls_add_up_within_one_wide_event_scope() -> None:
    # Read-merges previous totals before re-setting, so numbers accumulate here.
    # In a real compiled graph this never happens (each superstep gets its own
    # copy_context() frame) — see stream.py::_log_usage_summary; chat totals come from UsageMetadataCallback instead.
    mw = LLMAccountingMiddleware(agent_name="a")
    for step in (1, 2, 3):
        model = await _call(mw, _ai(input_tokens=100, output_tokens=20, cached=40, reasoning=5))
        assert model["input_tokens"] == 100 * step
        assert model["output_tokens"] == 20 * step
        assert model["cached_tokens"] == 40 * step
        # Reasoning tokens are billed as output; a total that fails to accumulate
        # under-reports what thinking cost across the run.
        assert model["reasoning_tokens"] == 5 * step
        assert model["tokens_used"] == 120 * step
        assert model["cost_usd"] == pytest.approx(0.14 * step)
        assert model["cache_hit_rate"] == 0.4


async def test_accumulation_survives_a_partially_populated_prior_context() -> None:
    log.set(model={"input_tokens": None, "cost_usd": None})
    mw = LLMAccountingMiddleware(agent_name="a")
    model = await _call(mw, _ai(input_tokens=50, output_tokens=10))

    assert model["input_tokens"] == 50
    assert model["cost_usd"] == pytest.approx(0.06)


async def test_reasoning_tokens_are_reported_and_accumulate_across_steps() -> None:
    # Reasoning is a subset of output spend the provider bills for but does not
    # show the user; if it does not survive into the wide event, thinking-heavy
    # models look free in the rollups.
    mw = LLMAccountingMiddleware(agent_name="a")
    first = await _call(mw, _ai(output_tokens=40, reasoning=30))
    assert first["reasoning_tokens"] == 30

    second = await _call(mw, _ai(output_tokens=15, reasoning=11))
    assert second["reasoning_tokens"] == 41


async def test_cost_is_taken_from_the_pricing_table_and_charged_as_credits() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    model = await _call(mw, _ai(input_tokens=100, output_tokens=20, cached=40))
    # _fixed_cost: (100 + 20 + 40/2) / 1000
    assert model["cost_usd"] == pytest.approx(0.14)
    assert model["credits_charged"] == pytest.approx(0.14)


async def test_cached_tokens_are_passed_to_the_pricing_call_not_discarded() -> None:
    seen: dict[str, Any] = {}

    def spy(**kwargs: Any) -> dict[str, float]:
        seen.update(kwargs)
        return {"total_cost": 1.0}

    mw = LLMAccountingMiddleware(agent_name="a")
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(llm_metering, "calculate_token_cost", spy),
        patch.object(llm_metering, "record_model_call_usage", AsyncMock()),
    ):
        await mw.aafter_model(_state(_ai(input_tokens=100, output_tokens=20, cached=40)), None)

    assert seen == {
        "model_name": "gemini-3-pro",
        "input_tokens": 100,
        "output_tokens": 20,
        "cached_tokens": 40,
    }


async def test_a_pricing_failure_is_logged_and_charged_as_zero() -> None:
    def broken(**_kwargs: Any) -> dict[str, float]:
        raise RuntimeError("pricing table unavailable")

    mw = LLMAccountingMiddleware(agent_name="a")
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(llm_metering, "calculate_token_cost", broken),
        patch.object(llm_metering, "record_model_call_usage", AsyncMock()),
    ):
        await mw.aafter_model(_state(_ai()), None)

    model = log.get()["model"]
    assert model["cost_usd"] == 0.0
    # The usage itself must still be recorded — only the price is unknown.
    assert model["input_tokens"] == 100
    assert any("Token cost calc failed" in e["msg"] for e in log.get()["errors"])


async def test_a_turn_with_no_model_response_emits_nothing() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        assert (
            await mw.aafter_model(
                cast(AgentState[Any], {"messages": [HumanMessage(content="h")]}), None
            )
            is None
        )
    assert "model" not in log.get()


async def test_state_exposed_as_an_object_is_read_through_its_attribute() -> None:
    class ObjectState:
        messages: ClassVar[list[AIMessage]] = [_ai(input_tokens=7, output_tokens=3)]

    mw = LLMAccountingMiddleware(agent_name="a")
    config_patch, cost_patch, usage_patch = _accounting_env()
    with config_patch, cost_patch, usage_patch:
        await mw.aafter_model(cast(AgentState[Any], ObjectState()), cast(Any, None))

    assert log.get()["model"]["input_tokens"] == 7


async def test_unknown_model_and_provider_when_the_config_is_bare() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    model = await _call(mw, _ai(), config={"configurable": {}})
    assert model["name"] == "unknown"
    assert model["provider"] == "unknown"


async def test_a_run_with_no_lane_reports_an_unknown_model_rather_than_guessing() -> None:
    """A bag written before lanes existed (in-flight queue item, stored HIL resume_item) has no lane."""
    mw = LLMAccountingMiddleware(agent_name="a")
    model = await _call(mw, _ai(), config={"configurable": {"user_id": "u1"}})
    assert model["name"] == "unknown"
    assert model["provider"] == "unknown"


# --- handoff latency ---------------------------------------------------------- #


async def test_handoff_latency_is_the_gap_between_the_two_hooks_in_ms() -> None:
    clock = iter([10.0, 10.25])  # 250ms apart
    mw = LLMAccountingMiddleware(agent_name="a")
    config_patch, cost_patch, usage_patch = _accounting_env()
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(time, "monotonic", lambda: next(clock)),
    ):
        await mw.abefore_model({"messages": []}, None)
        await mw.aafter_model(_state(_ai()), None)

    assert log.get()["model"]["handoff_latency_ms"] == 250.0


async def test_handoff_latency_is_zero_when_the_pre_hook_never_ran() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    config_patch, cost_patch, usage_patch = _accounting_env()
    with config_patch, cost_patch, usage_patch:
        await mw.aafter_model(_state(_ai()), None)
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
    assert mw._thread_id({"configurable": None}) == "unknown"


# --- budget wall / wrap-up notice --------------------------------------------- #


def _stop_reply(text: str) -> AIMessage:
    """Build the reply the budget wall writes in place of a model call."""
    return AIMessage(content=text, response_metadata={STOP_ANSWER_METADATA_KEY: True})


#: What GAIA wrote for a stop in these tests; the real writer is a model call.
WRITTEN_STOP = "I hit today's limit partway through, so this is what I have."


@pytest.fixture(autouse=True)
def stop_writer() -> Iterator[AsyncMock]:
    """Stand in for the model that writes a stop's message, recording the facts it was given."""
    writer = AsyncMock(return_value=WrittenTell(title="Limit reached", message=WRITTEN_STOP))
    with patch.object(accounting, "write_tell", writer):
        yield writer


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
    assert response.result == [_stop_reply(WRITTEN_STOP)]
    assert not any(w.get("msg") == "budget_wrapup_notice" for w in log.get().get("warnings", []))


@pytest.mark.regression
async def test_a_turn_the_budget_wall_stopped_writes_no_ledger_row() -> None:
    """No model answered, so a row would be the always-zero success that read as 2,492 free "unknown" calls a month."""
    check = BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 999.0, PlanType.FREE)
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    config_patch, cost_patch, usage_patch = _accounting_env(_LEDGER_CONFIG)
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
        patch.object(llm_calls_repository, "create", AsyncMock()) as ledger,
    ):
        await mw.abefore_model({"messages": []}, None)
        response = await mw.awrap_model_call(_model_request(), AsyncMock())
        await mw.aafter_model(_state(cast(AIMessage, response.result[0])), None)
        await asyncio.gather(
            *(t for t in asyncio.all_tasks() if t.get_name().startswith("llm_calls_ledger"))
        )

    ledger.assert_not_awaited()
    assert "model" not in log.get()
    assert mw._start_ts == {}


@pytest.mark.regression
async def test_a_fallback_reply_is_priced_as_the_model_that_served_it() -> None:
    """A Gemini fallback on a DeepSeek lane was priced at DeepSeek's card, the model that had just failed."""
    served = "gemini-3.1-flash-lite"
    reply = _ai(
        input_tokens=10_000,
        output_tokens=2_000,
        response_metadata={"gaia_fell_back": True, "gaia_fallback_model": served},
    )
    lane_config = {
        "configurable": {
            **_LEDGER_CONFIG["configurable"],
            "lane": {**_LANE, "provider": "openrouter", "model": "deepseek/deepseek-v4-flash-0731"},
        }
    }
    mw = LLMAccountingMiddleware(agent_name="executor_agent")
    with (
        patch.object(accounting, "current_run_config", lambda: lane_config),
        patch.object(llm_metering, "record_model_call_usage", AsyncMock()),
        patch.object(llm_calls_repository, "create", AsyncMock()) as ledger,
        patch.object(llm_metering, "capture_llm_call"),
    ):
        await mw.abefore_model({"messages": []}, None)
        await mw.aafter_model(_state(reply), None)
        await asyncio.gather(
            *(t for t in asyncio.all_tasks() if t.get_name().startswith("llm_calls_ledger"))
        )

    row = ledger.await_args.args[0]
    expected = calculate_token_cost(
        model_name=served, input_tokens=10_000, output_tokens=2_000, cached_tokens=0
    )["total_cost"]
    assert (row.model_requested, row.cost_source) == (served, "table")
    assert row.cost_usd == pytest.approx(expected)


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


class _RecordingLedger:
    """A spend ledger that remembers what each call booked, at its cap once it holds winds_down_at."""

    def __init__(self, winds_down_at: float = 0.8) -> None:
        self.booked: list[float] = []
        self.winds_down_at = winds_down_at

    async def book(self, cost_usd: float) -> None:
        self.booked.append(cost_usd)

    def winding_down(self) -> bool:
        return sum(self.booked) >= self.winds_down_at


async def test_a_ledger_run_at_its_cap_is_sent_with_no_tools_so_it_must_answer() -> None:
    """A scout learn told to wrap up kept calling tools, hit the stop and never wrote its report."""
    ledger = _RecordingLedger(winds_down_at=0.08)
    ledger.booked.append(0.085)
    mw = LLMAccountingMiddleware(agent_name="brief_scout", ledger=ledger)
    captured, handler = _recording_handler()
    request = ModelRequest(
        model=cast(Any, None),
        messages=[HumanMessage(content="hi")],
        tools=[{"name": "list_issues"}],
    )
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        response = await mw.awrap_model_call(request, handler)

    [sent] = captured
    assert (sent.tools, sent.messages[-1].content) == ([], LEDGER_WRAPUP_NOTICE)
    assert response.result == [AIMessage(content="ok")]


async def test_a_ledger_run_with_headroom_is_sent_as_asked() -> None:
    ledger = _RecordingLedger(winds_down_at=0.08)
    ledger.booked.append(0.05)
    mw = LLMAccountingMiddleware(agent_name="brief_scout", ledger=ledger)
    captured, handler = _recording_handler()
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        await mw.awrap_model_call(_model_request(), handler)

    [sent] = captured
    assert [m.content for m in sent.messages] == ["hi"]


async def test_a_winding_down_run_is_sent_with_no_tools_and_told_why() -> None:
    ledger = _RecordingLedger(winds_down_at=0.08)
    mw = LLMAccountingMiddleware(agent_name="spawned_subagent", ledger=ledger)
    captured, handler = _recording_handler()
    request = ModelRequest(
        model=cast(Any, None), messages=[HumanMessage(content="hi")], tools=[{"name": "look_up"}]
    )
    winding = {"configurable": {**CONFIG["configurable"], "winding_down": True}}
    with patch.object(accounting, "current_run_config", lambda: winding):
        await mw.awrap_model_call(request, handler)

    [sent] = captured
    assert (sent.tools, sent.messages[-1].content) == ([], NO_PROGRESS_WRAPUP_NOTICE)


async def test_a_ledger_run_books_its_spend_there_and_never_into_the_users_allowance() -> None:
    """Scouts charged the user's day window and starved the free brief writer that ran after them."""
    ledger = _RecordingLedger()
    mw = LLMAccountingMiddleware(agent_name="brief_scout", ledger=ledger)
    config_patch, cost_patch, _ = _accounting_env(_LEDGER_CONFIG)
    with (
        config_patch,
        cost_patch,
        patch.object(llm_metering, "record_model_call_usage", AsyncMock()) as usage,
    ):
        await mw.abefore_model({"messages": []}, None)
        await mw.aafter_model(_state(_ai(input_tokens=100, output_tokens=20)), None)

    assert ledger.booked == [pytest.approx(0.12)]
    assert usage.await_args.kwargs["charge_to_budget"] is False


async def test_a_ledger_run_is_recorded_as_background_cost() -> None:
    config_patch, cost_patch, usage_patch = _accounting_env(_LEDGER_CONFIG)
    mw = LLMAccountingMiddleware(agent_name="brief_scout", ledger=_RecordingLedger())
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(accounting, "record_llm_call", AsyncMock(return_value=0.5)) as record,
    ):
        await mw.abefore_model({"messages": []}, None)
        await mw.aafter_model(_state(_ai()), None)

    context = record.await_args.kwargs["context"]
    assert (context.background, context.charge_to_budget) == (True, False)


async def test_a_ledger_run_is_not_stopped_by_the_users_budget_wall() -> None:
    wall = AsyncMock(return_value=BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 9.0, None))
    mw = LLMAccountingMiddleware(agent_name="brief_scout", ledger=_RecordingLedger())
    captured, handler = _recording_handler()
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", wall),
    ):
        response = await mw.awrap_model_call(_model_request(), handler)

    assert response.result == [AIMessage(content="ok")]
    assert len(captured) == 1
    wall.assert_not_awaited()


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
        "message": WRITTEN_STOP,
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
        "message": WRITTEN_STOP,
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
        "message": WRITTEN_STOP,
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

    assert response.result == [_stop_reply(WRITTEN_STOP)]


@pytest.mark.parametrize(
    ("check", "fact", "links"),
    [
        (
            BudgetCheck(
                cost_budget.BudgetWall.DAILY_USAGE,
                999.0,
                PlanType.FREE,
                reset_at=datetime(2030, 1, 2, tzinfo=UTC),
            ),
            BudgetStopped(window="day", resets="January 2", pro_lifts_it=True),
            (TellLink(purpose=LinkPurpose.UPGRADE, url="/settings?section=subscription"),),
        ),
        (
            BudgetCheck(cost_budget.BudgetWall.TASK_SIZE, 0.01, PlanType.PRO),
            BudgetStopped(window="request", gets_past_it="a_smaller_request"),
            (),
        ),
    ],
    ids=["free-daily", "pro-task-size"],
)
async def test_gaia_writes_the_stop_from_its_facts_never_a_code_sentence(
    stop_writer: AsyncMock, check: BudgetCheck, fact: BudgetStopped, links: tuple[TellLink, ...]
) -> None:
    """Code once wrote "You've reached today's usage limit on the free plan..." as the reply."""
    await _run_stopped_call(check)

    [tell] = [call.args[0] for call in stop_writer.await_args_list]
    assert (tell.user_id, tell.conversation_id) == (USER_ID, "conv-1")
    assert tell.id == notification_id(USER_ID, "budget_stop", check.wall.value, "conv-1")
    assert (tell.facts, tell.links) == ((fact,), links)


async def test_an_executor_stop_is_written_for_the_conversation_not_its_wrapped_thread(
    stop_writer: AsyncMock,
) -> None:
    executor = {
        "configurable": {
            **CHAT_CONFIG["configurable"],
            "thread_id": "executor_conv-1",
            "conversation_id": "conv-1",
        }
    }
    await _run_stopped_call(
        BudgetCheck(cost_budget.BudgetWall.TASK_SIZE, 0.01, PlanType.PRO), executor
    )

    [tell] = [call.args[0] for call in stop_writer.await_args_list]
    assert tell.conversation_id == "conv-1"


async def test_a_stop_gaia_could_not_write_ends_on_the_card_alone_and_alerts(
    stop_writer: AsyncMock,
) -> None:
    down = RuntimeError("model down")
    stop_writer.side_effect = down
    failed = REGISTRY.get_sample_value("gaia_tell_total", {"outcome": "failed"}) or 0.0
    mw = LLMAccountingMiddleware(agent_name="a")
    frames: list[Any] = []
    check = BudgetCheck(cost_budget.BudgetWall.DAILY_USAGE, 999.0, PlanType.FREE)
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
        patch.object(accounting, "get_budget_stop_reason", AsyncMock(return_value=check)),
        patch.object(accounting, "current_stream_writer", lambda: frames.append),
        patch.object(
            accounting, "report_tell_failed", wraps=tell_module.report_tell_failed
        ) as reported,
    ):
        response = await mw.awrap_model_call(_model_request(), AsyncMock())

    reported.assert_called_once_with(stop_writer.await_args.args[0], down)
    assert response.result == [_stop_reply("")]
    assert frames[0]["tool_data"]["data"]["message"] is None
    assert REGISTRY.get_sample_value("gaia_tell_total", {"outcome": "failed"}) == failed + 1


async def test_a_stop_with_no_user_is_not_written() -> None:
    assert (
        await accounting._stop_answer(
            None, cost_budget.BudgetWall.DAILY_USAGE, BudgetCheck(None, 0.0, PlanType.FREE), None
        )
        is None
    )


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
        assert mw.before_model({"messages": []}, None) is None
    # The stamp itself must be a clock reading: a None pushed here still puts a
    # key in the map, so a membership check alone would pass while every
    # handoff latency computed from it becomes a crash or a zero.
    [stamp] = mw._start_ts["conv-1"]
    assert isinstance(stamp, float)


def test_sync_post_hook_consumes_the_threads_start_stamp() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        mw.before_model({"messages": []}, None)
        assert "conv-1" in mw._start_ts
        mw.after_model({"messages": []}, None)
    # Consumed for THIS thread: a pop against the wrong key leaves the stamp to
    # be attributed to the next call on this conversation.
    assert "conv-1" not in mw._start_ts


def test_sync_post_hook_advances_the_step_and_emits_the_high_water_mark() -> None:
    limit = 5  # cap = 4
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=limit)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        for _ in range(_hwm_cap(limit)):
            assert mw.after_model({"messages": []}, None) is None

    assert mw._step_counts["conv-1"] == _hwm_cap(limit)
    events = _hwm_events()
    assert len(events) == 1
    assert events[0]["step_index"] == _hwm_cap(limit)
    assert events[0]["recursion_limit"] == limit


def test_sync_post_hook_stays_silent_below_the_cap() -> None:
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=10)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        mw.after_model({"messages": []}, None)
    assert _hwm_events() == []


def test_a_tiny_recursion_limit_still_yields_a_usable_cap_on_the_sync_path() -> None:
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=1)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        mw.after_model({"messages": []}, None)

    events = _hwm_events()
    assert len(events) == 1
    assert events[0]["hwm_cap"] == 1


def test_sync_high_water_mark_is_emitted_only_once_per_thread() -> None:
    limit = 5
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=limit)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        for _ in range(_hwm_cap(limit) + 4):
            mw.after_model({"messages": []}, None)
    assert len(_hwm_events()) == 1


def test_sync_and_async_paths_share_one_step_counter() -> None:
    mw = LLMAccountingMiddleware(agent_name="a", recursion_limit=10)
    with patch.object(accounting, "current_run_config", lambda: CONFIG):
        mw.after_model({"messages": []}, None)
        mw.after_model({"messages": []}, None)
    assert mw._step_counts["conv-1"] == 2


# --- the llm_call event itself ------------------------------------------------ #


async def test_the_llm_call_event_carries_the_per_step_attribution() -> None:
    # This event is per-step, not aggregated: it is what per-user, per-model cost
    # attribution is reconstructed from downstream.
    emitted: list[tuple[str, dict[str, Any]]] = []
    mw = LLMAccountingMiddleware(agent_name="executor_agent")
    config_patch, cost_patch, usage_patch = _accounting_env()
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(log, "info", lambda message, **kw: emitted.append((message, kw))),
    ):
        await mw.aafter_model(_state(_ai(input_tokens=100, output_tokens=20, cached=40)), None)
        await mw.aafter_model(_state(_ai(input_tokens=7, output_tokens=3)), None)

    assert [message for message, _ in emitted] == ["llm_call", "llm_call"]
    assert emitted[0][1] == {
        "llm_event": "llm_call",
        "status": "ok",
        "error_family": None,
        "error_type": None,
        "agent_name": "executor_agent",
        "background": False,
        "model": "gemini-3-pro",
        "user_id": USER_ID,
        "conversation_id": None,
        "thread_id": "conv-1",
        "channel": None,
        "generation_id": None,
        "finish_reason": None,
        # No awrap_model_call ran, so no provider call was timed.
        "duration_ms": None,
        "step_index": 1,
        "input_tokens": 100,
        "cached_tokens": 40,
        "output_tokens": 20,
        "reasoning_tokens": 0,
        "cost_usd": pytest.approx(0.14),
        "cost_source": "table",
    }
    second = emitted[1][1]
    assert second["input_tokens"] == 7  # per step, not a running total
    assert second["step_index"] == 2


async def test_the_llm_call_event_says_whether_the_price_was_the_providers_or_ours() -> None:
    """A table guess and a provider invoice can disagree by more than 10x per upstream and look identical without this flag."""
    emitted: list[tuple[str, dict[str, Any]]] = []
    mw = LLMAccountingMiddleware(agent_name="executor_agent")
    priced = _ai(input_tokens=100, output_tokens=20)
    priced.response_metadata = {"cost": 0.0031}
    config_patch, cost_patch, usage_patch = _accounting_env()
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(log, "info", lambda message, **kw: emitted.append((message, kw))),
    ):
        await mw.aafter_model(_state(priced), None)
        # No reported price: the pricing table answers instead, and _fixed_cost
        # gives it a figure nothing could confuse with 0.0031.
        await mw.aafter_model(_state(_ai(input_tokens=100, output_tokens=20)), None)

    assert emitted[0][1]["cost_source"] == "provider"
    assert emitted[0][1]["cost_usd"] == pytest.approx(0.0031)
    assert emitted[1][1]["cost_source"] == "table"
    assert emitted[1][1]["cost_usd"] == pytest.approx(0.12)


async def test_the_llm_call_event_carries_the_upstream_generation_id() -> None:
    # `model` above is the lane's configured provider (the aggregator), not the upstream that served it.
    # Zero cached tokens is otherwise ambiguous between "different upstream, no warm prefix" and "prefix broke" —
    # opposite fixes. This id resolves the serving provider without spending a model call.
    emitted: list[tuple[str, dict[str, Any]]] = []
    mw = LLMAccountingMiddleware(agent_name="comms_agent")
    config_patch, cost_patch, usage_patch = _accounting_env()
    ai_message = _ai(input_tokens=100, output_tokens=20, cached=40)
    ai_message.response_metadata = {"id": "gen-xyz789"}
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(log, "info", lambda message, **kw: emitted.append((message, kw))),
    ):
        await mw.aafter_model(_state(ai_message), None)

    assert emitted[0][1]["generation_id"] == "gen-xyz789"


# --- the lane the call is priced against -------------------------------------- #


async def test_the_price_is_looked_up_for_the_lanes_model_and_provider() -> None:
    mw = LLMAccountingMiddleware(agent_name="a")
    model = await _call(mw, _ai())

    assert model["name"] == "gemini-3-pro"
    assert model["provider"] == "gemini"


async def test_a_bag_with_no_lane_says_so_instead_of_undercharging_silently() -> None:
    """Priced as "unknown" matches no pricing entry, so the call silently undercharges the budget without this warning."""
    warned: list[tuple[str, dict[str, Any]]] = []
    config = {"configurable": {"thread_id": "conv-1", "user_id": USER_ID}}
    config_patch, cost_patch, usage_patch = _accounting_env(config)
    mw = LLMAccountingMiddleware(agent_name="executor_agent")
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(log, "warning", lambda message, **kw: warned.append((message, kw))),
    ):
        await mw.aafter_model(_state(_ai()), None)

    assert len(warned) == 1
    assert warned[0][0] == (
        f"{LogTag.AGENT} No lane on the configurable — the call is priced as "
        "'unknown' and undercharges the budget (pre-lane queue item or HIL resume?)"
    )
    assert warned[0][1] == {"agent_name": "executor_agent", "thread_id": "conv-1"}
    priced = dict(log.get().get("model") or {})
    assert priced["name"] == "unknown"
    assert priced["provider"] == "unknown"


async def test_a_bag_that_does_carry_a_lane_warns_about_nothing() -> None:
    warned: list[str] = []
    config_patch, cost_patch, usage_patch = _accounting_env()
    mw = LLMAccountingMiddleware(agent_name="a")
    with (
        config_patch,
        cost_patch,
        usage_patch,
        patch.object(log, "warning", lambda message, **kw: warned.append(message)),
    ):
        await mw.aafter_model(_state(_ai()), None)

    assert warned == []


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
    ("fraction", "expected"),
    [
        (PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION, [f"notify_monthly_heads_up_once:{USER_ID}"]),
        (PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION - 0.01, []),
    ],
)
async def test_a_pro_call_in_the_monthly_heads_up_band_sends_the_heads_up(
    fraction: float, expected: list[str]
) -> None:
    check = BudgetCheck(None, 0.0, PlanType.PRO, PRO_MONTHLY_COST_BUDGET_USD * fraction)
    spawned: list[str] = []

    def _spawn(coro: Any) -> None:
        spawned.append(f"{coro.__qualname__}:{coro.cr_frame.f_locals['user_id']}")
        coro.close()

    _, handler = _recording_handler()
    with (
        patch.object(accounting, "current_run_config", lambda: CONFIG),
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
