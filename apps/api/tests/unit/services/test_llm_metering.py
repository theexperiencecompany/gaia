"""Unit tests for app/services/llm_metering.py, the one recorder of model calls.

Covers extract_message_usage (the AIMessage -> token counts read, including
every provider-shape fallback) and what record_llm_call books and charges.
"""

from dataclasses import replace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage
from langchain_core.messages.ai import InputTokenDetails, OutputTokenDetails
import pytest

from app.config.model_pricing import TokenCost
from app.constants.llm import UNKNOWN_MODEL_NAME
from app.constants.llm_ledger import LlmJob, LlmStep
from app.models.llm_call_models import ModelCallSpend
from app.services.llm_metering import (
    LLMCallContext,
    TokenUsage,
    extract_generation_id,
    extract_message_cost,
    extract_message_model,
    extract_message_usage,
    record_llm_call,
    served_fast,
)
from shared.py.wide_events import log
from tests.helpers import last_await


def _ai(
    input_tokens: int = 100,
    output_tokens: int = 20,
    cached: int = 0,
    **kwargs: Any,
) -> AIMessage:
    return AIMessage(
        content="response",
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "input_token_details": {"cache_read": cached},
        },
        **kwargs,
    )


# --- extract_message_usage ---------------------------------------------------- #


def test_canonical_usage_metadata_is_read_verbatim() -> None:
    assert extract_message_usage(_ai(input_tokens=100, output_tokens=20, cached=40)) == {
        "input_tokens": 100,
        "output_tokens": 20,
        "cached_tokens": 40,
        "reasoning_tokens": 0,
        "cache_write_tokens": 0,
        "cache_write_12h_tokens": 0,
    }


def test_a_fast_mode_answers_cache_and_reasoning_are_read_under_its_own_names() -> None:
    message = AIMessage(
        content="hi",
        usage_metadata={
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
            "input_token_details": cast(InputTokenDetails, {"priority_cache_read": 90}),
            "output_token_details": cast(OutputTokenDetails, {"priority_reasoning": 5}),
        },
    )
    usage = extract_message_usage(message)
    assert (usage["cached_tokens"], usage["reasoning_tokens"]) == (90, 5)


@pytest.mark.parametrize(("tier", "fast"), [("priority", True), ("default", False), (None, False)])
def test_openai_says_itself_which_tier_it_answered_in(tier: str | None, fast: bool) -> None:
    message = AIMessage(content="hi", response_metadata={"service_tier": tier})
    assert served_fast(message) is fast


@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
async def test_a_fast_mode_answer_costs_twice_the_table_price(usage: AsyncMock) -> None:
    tokens = TokenUsage(
        input_tokens=20_000, output_tokens=40, cached_tokens=19_000, reasoning_tokens=0
    )
    costs = [
        await record_llm_call(usage=tokens, model_name="gpt-5.6-luna", context=_CONTEXT, fast=fast)
        for fast in (False, True)
    ]
    assert costs[0] > 0
    assert costs[1] == pytest.approx(2 * costs[0])


def test_message_without_any_usage_reports_zeros() -> None:
    assert extract_message_usage(AIMessage(content="x")) == {
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "reasoning_tokens": 0,
        "cache_write_tokens": 0,
        "cache_write_12h_tokens": 0,
    }


def test_provider_native_response_metadata_is_used_when_usage_metadata_is_absent() -> None:
    message = AIMessage(
        content="x",
        response_metadata={
            "usage_metadata": {
                "prompt_token_count": 500,
                "candidates_token_count": 70,
                "cached_content_token_count": 200,
            }
        },
    )
    assert extract_message_usage(message) == {
        "input_tokens": 500,
        "output_tokens": 70,
        "cached_tokens": 200,
        "reasoning_tokens": 0,
        "cache_write_tokens": 0,
        "cache_write_12h_tokens": 0,
    }


def test_langchain_normalised_keys_in_response_metadata_are_accepted() -> None:
    message = AIMessage(
        content="x",
        response_metadata={"usage_metadata": {"input_tokens": 11, "output_tokens": 3}},
    )
    assert extract_message_usage(message) == {
        "input_tokens": 11,
        "output_tokens": 3,
        "cached_tokens": 0,
        "reasoning_tokens": 0,
        "cache_write_tokens": 0,
        "cache_write_12h_tokens": 0,
    }


def test_reasoning_tokens_are_read_from_output_token_details() -> None:
    message = AIMessage(
        content="x",
        usage_metadata={
            "input_tokens": 100,
            "output_tokens": 50,
            "total_tokens": 150,
            "output_token_details": {"reasoning": 30},
        },
    )
    assert extract_message_usage(message)["reasoning_tokens"] == 30


def test_missing_output_token_details_does_not_raise() -> None:
    message = AIMessage(
        content="x",
        usage_metadata={"input_tokens": 5, "output_tokens": 1, "total_tokens": 6},
    )
    assert extract_message_usage(message)["reasoning_tokens"] == 0


def test_output_tokens_fall_back_even_when_input_tokens_are_present() -> None:
    # Regression: the output fallback used to be nested inside the "no input
    # tokens" branch, so a message reporting only its input count silently
    # billed zero output tokens.
    message = AIMessage(
        content="x",
        usage_metadata={"input_tokens": 100, "output_tokens": 0, "total_tokens": 100},
        response_metadata={"usage_metadata": {"candidates_token_count": 70}},
    )
    assert extract_message_usage(message)["output_tokens"] == 70


def test_input_tokens_fall_back_even_when_output_tokens_are_present() -> None:
    message = AIMessage(
        content="x",
        usage_metadata={"input_tokens": 0, "output_tokens": 20, "total_tokens": 20},
        response_metadata={"usage_metadata": {"prompt_token_count": 640}},
    )
    assert extract_message_usage(message)["input_tokens"] == 640


def test_cached_tokens_fall_back_to_the_provider_specific_key() -> None:
    message = _ai(cached=0)
    message.response_metadata = {"usage_metadata": {"cached_content_token_count": 33}}
    assert extract_message_usage(message)["cached_tokens"] == 33


def test_canonical_cache_read_wins_over_the_provider_specific_key() -> None:
    message = _ai(cached=40)
    message.response_metadata = {"usage_metadata": {"cached_content_token_count": 999}}
    assert extract_message_usage(message)["cached_tokens"] == 40


def test_missing_input_token_details_does_not_raise() -> None:
    message = AIMessage(
        content="x",
        usage_metadata={"input_tokens": 5, "output_tokens": 1, "total_tokens": 6},
    )
    assert extract_message_usage(message)["cached_tokens"] == 0


# --- extract_message_model ----------------------------------------------------- #


def test_the_model_is_read_from_what_the_provider_reported() -> None:
    """The spend belongs to the model that actually answered, not the one the lane asked for."""
    message = AIMessage(content="hi", response_metadata={"model_name": "served/model"})

    assert extract_message_model(message) == "served/model"


def test_a_response_with_no_model_is_unknown_rather_than_guessed() -> None:
    """Unknown has no price, so the miss is loud, not hidden."""
    assert extract_message_model(AIMessage(content="hi")) == UNKNOWN_MODEL_NAME
    assert extract_message_model(AIMessage(content="hi", response_metadata={})) == (
        UNKNOWN_MODEL_NAME
    )
    assert (
        extract_message_model(AIMessage(content="hi", response_metadata={"model_name": ""}))
        == UNKNOWN_MODEL_NAME
    )


# The call's identity, which every route now has to state. These tests are about
# pricing and the rollup, so they pass the same minimal one throughout — the
# ledger row it produces is covered in test_llm_metering_ledger.py.
_CONTEXT = LLMCallContext(
    agent_name="test_agent", background=False, charge_to_budget=True, user_id="u1"
)
_UNCHARGED = replace(_CONTEXT, background=True, charge_to_budget=False)


# --- record_llm_call ---------------------------------------------------------- #
# Only exercised through callers that fill in every counter; a wrong default here
# would silently mis-book real money.


@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
@patch(
    "app.services.llm_metering.calculate_token_cost",
    return_value=TokenCost(0.0, 0.0, 0.0, 0.0, 0.25),
)
async def test_the_priced_call_reaches_the_rollup_whole(
    _price: MagicMock, usage: AsyncMock
) -> None:
    cost = await record_llm_call(
        usage=TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=40, reasoning_tokens=7),
        model_name="deepseek/deepseek-v4-flash",
        context=replace(_CONTEXT, root_request_id="req-1"),
    )

    assert cost == 0.25
    usage.assert_awaited_once_with(
        "u1",
        ModelCallSpend(
            cost=0.25, input_tokens=100, output_tokens=20, cached_tokens=40, reasoning_tokens=7
        ),
        "req-1",
    )


@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
@patch(
    "app.services.llm_metering.calculate_token_cost",
    return_value=TokenCost(0.0, 0.0, 0.0, 0.0, 0.25),
)
async def test_an_unreported_reasoning_count_is_booked_as_none_of_it(
    _price: MagicMock, usage: AsyncMock
) -> None:
    # Most providers report no reasoning tokens at all, and those callers omit
    # the argument. Defaulting to anything but zero would invent hidden-thinking
    # usage for every one of them.
    await record_llm_call(
        usage=TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=0, reasoning_tokens=0),
        model_name="deepseek/deepseek-v4-flash",
        context=_CONTEXT,
    )

    assert last_await(usage).args[1].reasoning_tokens == 0
    assert last_await(usage).args[1].cached_tokens == 0


# --- extract_generation_id ------------------------------------------------------ #


def test_the_generation_id_is_read_from_the_response() -> None:
    """The id resolves the serving upstream via the generation-metadata endpoint, no model call spent."""
    message = AIMessage(content="hi", response_metadata={"id": "gen-abc123"})

    assert extract_generation_id(message) == "gen-abc123"


def test_a_response_with_no_generation_id_is_none_rather_than_empty() -> None:
    """None drops the key from the wide event; an empty string would look like a real id."""
    assert extract_generation_id(AIMessage(content="hi")) is None
    assert extract_generation_id(AIMessage(content="hi", response_metadata={})) is None
    assert extract_generation_id(AIMessage(content="hi", response_metadata={"id": ""})) is None


# --- the price the provider reported ------------------------------------------ #
# OpenRouter's per-model pool spans $0.030-$0.440/M input tokens; table pricing
# under-stated real spend by 44% across 1,486 calls, so the provider's own figure wins.


def test_the_reported_price_is_read_from_the_response() -> None:
    assert (
        extract_message_cost(AIMessage(content="hi", response_metadata={"cost": 0.0037})) == 0.0037
    )


def test_a_reported_price_of_zero_is_a_real_answer_not_a_missing_one() -> None:
    # Free and promotional routes exist. Returning None here would send the
    # caller back to the pricing table and invent a charge that never happened.
    assert extract_message_cost(AIMessage(content="hi", response_metadata={"cost": 0})) == 0.0


def test_a_response_with_no_price_reports_none_so_the_table_is_used() -> None:
    assert extract_message_cost(AIMessage(content="hi")) is None
    assert extract_message_cost(AIMessage(content="hi", response_metadata={})) is None


def test_an_unparseable_price_falls_back_rather_than_raising() -> None:
    assert extract_message_cost(AIMessage(content="hi", response_metadata={"cost": "n/a"})) is None


@pytest.mark.parametrize("raw", ["inf", "-inf", "nan", float("inf"), float("nan")])
def test_a_non_finite_price_falls_back_to_the_table(raw: str | float) -> None:
    # `inf >= 0.0` is true, so the ordinary sign check waves these through; a
    # non-finite dollar figure poisons every sum it reaches, so it falls back to the table.
    assert extract_message_cost(AIMessage(content="hi", response_metadata={"cost": raw})) is None


def _byok(cost_details: object) -> AIMessage:
    return AIMessage(
        content="hi",
        response_metadata={"cost": 0.0002, "is_byok": True, "cost_details": cost_details},
    )


@pytest.mark.regression
def test_a_byok_price_adds_what_the_upstream_billed_to_openrouters_fee() -> None:
    assert extract_message_cost(_byok({"upstream_inference_cost": 0.006})) == pytest.approx(0.0062)


@pytest.mark.parametrize("details", [None, {}, {"upstream_inference_cost": "n/a"}], ids=str)
def test_a_byok_price_without_the_upstream_charge_falls_back_to_the_table(details: object) -> None:
    """OpenRouter's fee alone is not the call's price: a BYOK reply missing the upstream charge has none."""
    assert extract_message_cost(_byok(details)) is None


def test_a_negative_price_falls_back_to_the_table() -> None:
    assert extract_message_cost(AIMessage(content="hi", response_metadata={"cost": -1.0})) is None


@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
@patch(
    "app.services.llm_metering.calculate_token_cost",
    return_value=TokenCost(0.0, 0.0, 0.0, 0.0, 0.25),
)
async def test_the_provider_price_wins_over_the_table(price: MagicMock, usage: AsyncMock) -> None:
    cost = await record_llm_call(
        usage=TokenUsage(
            input_tokens=73_093, output_tokens=390, cached_tokens=0, reasoning_tokens=0
        ),
        model_name="deepseek/deepseek-v4-flash",
        provider_cost=0.0037,
        context=_CONTEXT,
    )

    assert cost == 0.0037
    price.assert_not_called()
    assert usage.await_args is not None
    assert usage.await_args.args[1].cost == 0.0037


@pytest.mark.parametrize("bad_cost", [float("inf"), float("-inf"), float("nan")])
@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
@patch(
    "app.services.llm_metering.calculate_token_cost",
    return_value=TokenCost(0.0, 0.0, 0.0, 0.0, 0.25),
)
async def test_a_non_finite_provider_price_is_repriced_from_the_table(
    price: MagicMock, usage: AsyncMock, bad_cost: float
) -> None:
    # `inf >= 0.0` is true, so a malformed provider cost would otherwise write a
    # non-finite figure into budget windows, contaminating every total.
    cost = await record_llm_call(
        usage=TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=0, reasoning_tokens=0),
        model_name="deepseek/deepseek-v4-flash",
        provider_cost=bad_cost,
        context=_CONTEXT,
    )

    assert cost == 0.25
    price.assert_called_once()
    assert usage.await_args is not None
    assert usage.await_args.args[1].cost == 0.25


@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
@patch(
    "app.services.llm_metering.calculate_token_cost",
    return_value=TokenCost(0.0, 0.0, 0.0, 0.0, 0.25),
)
async def test_a_free_call_is_booked_as_free_not_repriced(
    price: MagicMock, usage: AsyncMock
) -> None:
    cost = await record_llm_call(
        usage=TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=0, reasoning_tokens=0),
        model_name="deepseek/deepseek-v4-flash",
        provider_cost=0.0,
        context=_CONTEXT,
    )

    assert cost == 0.0
    price.assert_not_called()
    assert usage.await_args is not None
    assert usage.await_args.args[1].cost == 0.0


@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
@patch(
    "app.services.llm_metering.calculate_token_cost",
    return_value=TokenCost(0.0, 0.0, 0.0, 0.0, 0.25),
)
async def test_a_lane_that_reports_no_price_still_uses_the_table(
    price: MagicMock, usage: AsyncMock
) -> None:
    # Direct Gemini and the sim lane never report a price; they must keep
    # working exactly as before.
    cost = await record_llm_call(
        usage=TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=0, reasoning_tokens=0),
        model_name="gemini-3.1-flash-lite",
        provider_cost=None,
        context=_CONTEXT,
    )

    assert cost == 0.25
    price.assert_called_once()
    assert usage.await_args is not None
    assert usage.await_args.args[1].cost == 0.25


@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
async def test_a_call_the_user_is_not_charged_for_never_reaches_their_budget(
    usage: AsyncMock,
) -> None:
    """A summary, a digest, a judge or an embedding costs us money and nobody their allowance."""
    cost = await record_llm_call(
        usage=TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=0, reasoning_tokens=0),
        model_name="deepseek/deepseek-v4-flash",
        provider_cost=0.0037,
        context=replace(_UNCHARGED, root_request_id="req-42"),
    )

    assert cost == 0.0037
    usage.assert_not_awaited()


# --- tokens written to the prompt cache --------------------------------------- #


def _writing(**details: int) -> AIMessage:
    return AIMessage(
        content="x",
        usage_metadata={
            "input_tokens": 100,
            "output_tokens": 1,
            "total_tokens": 101,
            "input_token_details": cast("InputTokenDetails", details),
        },
    )


def test_cache_writes_are_read_with_the_share_kept_for_twelve_hours() -> None:
    usage = extract_message_usage(_writing(cache_creation=80, cache_creation_12h=30))

    assert (usage["cache_write_tokens"], usage["cache_write_12h_tokens"]) == (80, 30)


@pytest.mark.parametrize(
    ("written_12h", "cost"),
    [pytest.param(0, 0.0125, id="30-minutes"), pytest.param(100_000, 0.025, id="12-hours")],
)
@patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock)
async def test_a_cache_write_is_charged_at_its_own_rate(
    _budget: AsyncMock, written_12h: int, cost: float
) -> None:
    """The same 100,000 tokens as plain input would cost $0.01."""
    booked = await record_llm_call(
        usage={
            "input_tokens": 100_000,
            "output_tokens": 0,
            "cached_tokens": 0,
            "reasoning_tokens": 0,
            "cache_write_tokens": 100_000,
            "cache_write_12h_tokens": written_12h,
        },
        model_name="gpt-6-luna",
        context=_CONTEXT,
    )

    assert booked == pytest.approx(cost)


# --- the run's totals on its wide event ---------------------------------------- #


@pytest.fixture
def _fresh_wide_event() -> None:
    log.reset()


_STEP = replace(_CONTEXT, job=LlmJob.CHAT, step=LlmStep.TOOL_STEP, lane_provider="openai")


async def _step(usage: TokenUsage, *, context: LLMCallContext = _STEP) -> dict[str, Any]:
    """Record one call at $0.14 and return the totals the wide event then carries."""
    with patch("app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock):
        await record_llm_call(
            usage=usage, model_name="gpt-6-luna", provider_cost=0.14, context=context
        )
    return dict(log.get().get("model") or {})


_USED = TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=40, reasoning_tokens=5)


@pytest.mark.usefixtures("_fresh_wide_event")
async def test_each_agent_step_adds_to_its_runs_totals() -> None:
    for step in (1, 2, 3):
        assert await _step(_USED) == {
            "name": "gpt-6-luna",
            "provider": "openai",
            "agent_name": "test_agent",
            "input_tokens": 100 * step,
            "output_tokens": 20 * step,
            "tokens_used": 120 * step,
            "cached_tokens": 40 * step,
            "reasoning_tokens": 5 * step,
            "cache_hit_rate": 0.4,
            "cost_usd": pytest.approx(0.14 * step),
            "credits_charged": pytest.approx(0.14 * step),
        }


@pytest.mark.usefixtures("_fresh_wide_event")
async def test_totals_start_over_from_a_block_that_carries_none() -> None:
    log.set(model={"input_tokens": None, "cost_usd": None})

    model = await _step(_USED)

    assert (model["input_tokens"], model["cost_usd"]) == (100, 0.14)


@pytest.mark.usefixtures("_fresh_wide_event")
async def test_a_helpers_call_stays_out_of_the_runs_totals() -> None:
    """A fold inside a run is not one of its steps; counting it would misreport the lane."""
    assert await _step(_USED, context=replace(_STEP, step=LlmStep.FOLD)) == {}
