"""Model pricing: the in-code rate card and token cost arithmetic.

Regression anchor: in production, gemini-3.1-flash-lite (the vision and
memory model) was priced at a default ~10x its real input rate because its row
was missing from the prod ai_models table and nothing enforced the seed. Pricing
now ships in code (MODEL_PRICING), so a runtime-referenced model without a rate
fails this suite instead of silently distorting COGS in prod.
"""

import importlib
import pkgutil

import pytest

from app import constants
from app.config import model_pricing
from app.config.model_pricing import (
    MODEL_PRICING,
    BilledTokens,
    CacheWritePricing,
    ModelPricing,
    TokenCost,
    calculate_token_cost,
    rate_card,
)
from app.constants.llm import (
    AUX_MODEL_NAME,
    COMMS_MODEL_NAME,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL_NAME,
    HIL_JUDGE_MODEL_NAME,
    HOSTED_IMAGE_MODEL_NAME,
    OLLAMA_DEFAULT_MODEL_NAME,
    OPENAI_AGENT_MODEL_NAME,
    OPENAI_VISION_MODEL_NAME,
    OPENROUTER_MODEL_TOOL_IMAGE_SUPPORT,
    SIM_STUB_MODEL_NAME,
    UNKNOWN_MODEL_NAME,
    WHISPER_MODEL_NAME,
    LLMProviderName,
)
from app.constants.memory import EMBEDDING_MODELS, HOSTED_EMBEDDING_MODEL, RERANKER_MODEL_NAME
from app.constants.providers import LLM_MODEL_PROFILES

#: Model names that run on nobody's meter, or whose price nobody states.
UNPRICED_BY_DESIGN = {
    UNKNOWN_MODEL_NAME: "stands in for a call that names no model",
    OLLAMA_DEFAULT_MODEL_NAME: "runs on the operator's own machine",
    RERANKER_MODEL_NAME: "runs in our own process",
    HOSTED_IMAGE_MODEL_NAME: "GAIA's own Worker, which reports neither usage nor a price",
}


def _model_constants() -> dict[str, str]:
    """Every string constant of app.constants named as a model, by its value."""
    found: dict[str, str] = {}
    for module in pkgutil.iter_modules(constants.__path__):
        namespace = vars(importlib.import_module(f"app.constants.{module.name}"))
        for name, value in namespace.items():
            if name.endswith(("_MODEL", "_MODEL_NAME")) and isinstance(value, str):
                found.setdefault(value, name)
    return found


# Every model id the runtime names. A new model constant must be added to
# MODEL_PRICING, or the coverage test below catches it.
RUNTIME_MODEL_IDS = sorted(
    {*_model_constants(), *OPENROUTER_MODEL_TOOL_IMAGE_SUPPORT, HOSTED_EMBEDDING_MODEL.name}
    - set(UNPRICED_BY_DESIGN)
    - ({*EMBEDDING_MODELS} - {HOSTED_EMBEDDING_MODEL.name})
)


# Every catalog model served through a provider that reports no per-call cost:
# all but OpenRouter (cost reported) and the operator-run custom and Ollama endpoints.
TABLE_PRICED_MODEL_IDS = sorted(
    {
        model
        for provider, profile in LLM_MODEL_PROFILES.items()
        if provider
        not in {LLMProviderName.OPENROUTER, LLMProviderName.CUSTOM, LLMProviderName.OLLAMA}
        for model in (profile.chat, profile.helper, profile.judge, profile.memory, profile.vision)
        if model is not None
    }
)


def _card(model_id: str) -> ModelPricing:
    card = rate_card(model_id)
    assert card is not None, f"{model_id} has no price"
    return card


def _cost(
    model_id: str,
    input_tokens: int,
    output_tokens: int = 0,
    *,
    cached: int = 0,
    written: int = 0,
    written_12h: int = 0,
) -> TokenCost:
    cost = calculate_token_cost(
        model_id,
        BilledTokens(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached,
            cache_write_tokens=written,
            cache_write_12h_tokens=written_12h,
        ),
    )
    assert cost is not None, f"{model_id} has no price"
    return cost


class TestEveryRuntimeModelIsPriced:
    """The drift-proofing this refactor exists for."""

    def test_the_sweep_sees_the_models_gaia_runs(self) -> None:
        """A sweep that finds nothing would pass every assertion below."""
        assert {
            DEFAULT_MODEL_NAME,
            COMMS_MODEL_NAME,
            OPENAI_AGENT_MODEL_NAME,
            HIL_JUDGE_MODEL_NAME,
            WHISPER_MODEL_NAME,
            "typesafe/jev-1.13",
            "text-embedding-3-small",
            "models/gemini-embedding-001",
        } <= set(RUNTIME_MODEL_IDS)

    @pytest.mark.parametrize("model_id", RUNTIME_MODEL_IDS)
    def test_a_referenced_model_has_a_price(self, model_id: str) -> None:
        """Without one its calls are recorded as unpriced and charge nobody."""
        assert rate_card(model_id) is not None

    @pytest.mark.regression
    def test_the_memory_and_vision_model_carries_its_real_rate(self) -> None:
        """Google lists it at $0.25/$1.50 per 1M; the table said $0.10/$0.40 until 2026-12-23."""
        pricing = MODEL_PRICING["gemini-3.1-flash-lite"]

        assert pricing.input_cost_per_1k == 0.00025
        assert pricing.output_cost_per_1k == 0.0015
        assert pricing.cached_input_cost_per_1k == 0.000025

    def test_the_default_model_carries_its_real_rate(self) -> None:
        pricing = _card(DEFAULT_MODEL_NAME)

        assert pricing.input_cost_per_1k == 0.0001
        assert pricing.output_cost_per_1k == 0.0005
        assert pricing.cached_input_cost_per_1k == 0.00001

    def test_the_judge_model_carries_its_real_rate(self) -> None:
        pricing = _card(HIL_JUDGE_MODEL_NAME)

        assert pricing.input_cost_per_1k == 0.0003
        assert pricing.output_cost_per_1k == 0.0025
        assert pricing.cached_input_cost_per_1k == 0.00003

    def test_an_unknown_model_has_no_price_rather_than_a_guess(self) -> None:
        assert rate_card("some-model-nobody-registered") is None
        assert (
            calculate_token_cost(
                "some-model-nobody-registered", BilledTokens(input_tokens=10, output_tokens=10)
            )
            is None
        )

    def test_the_sim_stub_model_is_free(self) -> None:
        assert _card(SIM_STUB_MODEL_NAME) == ModelPricing(
            input_cost_per_1k=0.0, output_cost_per_1k=0.0
        )

    @pytest.mark.parametrize("variant", ["nitro", "floor"])
    def test_an_openrouter_routing_variant_is_priced_as_its_base_model(self, variant: str) -> None:
        """Routing variants such as :nitro only pick the provider."""
        assert rate_card(f"{DEFAULT_MODEL_NAME}:{variant}") == MODEL_PRICING[DEFAULT_MODEL_NAME]

    def test_the_onboarding_declaration_matches_the_rate_card(self) -> None:
        """Every id in OPENROUTER_MODEL_TOOL_IMAGE_SUPPORT must carry a rate; the default model stays text-only, or flipping it without the live gate run would 400 real turns mid-stream."""
        assert OPENROUTER_MODEL_TOOL_IMAGE_SUPPORT == {DEFAULT_MODEL_NAME: False}
        assert set(OPENROUTER_MODEL_TOOL_IMAGE_SUPPORT) <= set(MODEL_PRICING)


class TestEveryNoProviderCostLaneIsPriced:
    """Where the provider reports no per-call cost, the rate card is the whole price."""

    @pytest.mark.parametrize("model_id", TABLE_PRICED_MODEL_IDS)
    def test_the_model_carries_its_own_rate(self, model_id: str) -> None:
        assert model_id in MODEL_PRICING


class TestAuxModelPricing:
    """The aux lane runs on the same model id as the graph, isolated by session suffixes rather than a second model id.

    Measured: the old separate id's provider pool could not hold session
    affinity for tool-carrying requests (fixed sessions read
    [1536,0]/[0,0]/[0,0]) while the 0731 pool chains perfectly
    ([0,1792,1792]/[1792,1792,1792]); pricing follows at the default rate.
    """

    def test_aux_resolves_to_the_default_model_id(self) -> None:
        assert AUX_MODEL_NAME == DEFAULT_MODEL_NAME

    def test_aux_spend_meters_at_the_default_rate(self) -> None:
        assert rate_card(AUX_MODEL_NAME) == rate_card(DEFAULT_MODEL_NAME)

    def test_the_retired_aux_id_still_meters_at_its_served_rate(self) -> None:
        """Historical llm_call events on the old "0423" id must price at the rate they were actually served at."""
        retired = MODEL_PRICING["deepseek/deepseek-v4-flash"]

        assert retired.input_cost_per_1k == 0.00006426
        assert retired.output_cost_per_1k == 0.00012852

    def test_aux_cached_tokens_meter_at_the_cached_rate_end_to_end(self) -> None:
        """Cached input prices at ~1/10th; a metering bug billing it at the full rate would silently erase that saving."""
        result = _cost(AUX_MODEL_NAME, 100_000, 2_000, cached=80_000)
        rate = _card(AUX_MODEL_NAME)

        assert result.input_cost == pytest.approx(20_000 / 1000 * rate.input_cost_per_1k)
        assert result.cached_input_cost == pytest.approx(
            80_000 / 1000 * rate.cached_input_cost_per_1k
        )
        assert rate.cached_input_cost_per_1k == pytest.approx(rate.input_cost_per_1k / 10)


@pytest.fixture
def _any_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Price "any-model" at round numbers, so the arithmetic is read off the page."""
    monkeypatch.setitem(
        MODEL_PRICING,
        "any-model",
        ModelPricing(
            input_cost_per_1k=0.01,
            output_cost_per_1k=0.03,
            cached_input_cost_per_1k=0.001,
            cache_write=CacheWritePricing(cost_per_1k_30m=0.0125, cost_per_1k_12h=0.025),
        ),
    )


@pytest.mark.usefixtures("_any_model")
class TestCalculateTokenCost:
    """Arithmetic and rounding, isolated from the table's own rates."""

    def test_input_and_output_are_each_billed_at_their_rate(self) -> None:
        assert _cost("any-model", 1000, 500) == TokenCost(
            input_cost=0.01,
            cached_input_cost=0.0,
            cache_write_cost=0.0,
            output_cost=0.015,
            total_cost=0.025,
        )

    def test_zero_tokens_cost_nothing(self) -> None:
        assert _cost("any-model", 0).total_cost == 0.0

    def test_a_single_cheap_token_still_costs_something(self) -> None:
        """One embedded query costs under a millionth of a dollar; rounding there booked it as free."""
        assert _cost("text-embedding-3-small", 5).total_cost == 0.0000001

    def test_cached_tokens_are_billed_at_their_own_rate(self) -> None:
        result = _cost("any-model", 1000, cached=600)

        assert result.input_cost == pytest.approx(0.004)
        assert result.cached_input_cost == pytest.approx(0.0006)
        assert result.total_cost == pytest.approx(0.0046)

    def test_a_token_written_to_the_cache_is_billed_once_at_the_write_rate(self) -> None:
        result = _cost("any-model", 1000, cached=600, written=300)

        assert result.input_cost == pytest.approx(0.001)
        assert result.cached_input_cost == pytest.approx(0.0006)
        assert result.cache_write_cost == pytest.approx(0.00375)
        assert result.total_cost == pytest.approx(0.00535)

    def test_a_write_kept_for_twelve_hours_is_billed_at_its_own_rate(self) -> None:
        result = _cost("any-model", 1000, written=1000, written_12h=400)

        assert result.cache_write_cost == pytest.approx(0.6 * 0.0125 + 0.4 * 0.025)

    def test_a_provider_that_does_not_charge_for_writes_bills_them_as_input(self) -> None:
        plain = _cost("gemini-3.1-flash-lite", 1000)

        assert _cost("gemini-3.1-flash-lite", 1000, written=1000) == plain

    @pytest.mark.parametrize(
        ("cached", "written"), [(500, 0), (0, 500), (500, 500)], ids=["read", "write", "both"]
    )
    def test_cache_counts_past_the_input_never_bill_more_tokens_than_were_sent(
        self, cached: int, written: int
    ) -> None:
        """A provider reporting more cached than prompt tokens must not produce a negative uncached cost."""
        result = _cost("any-model", 100, cached=cached, written=written)

        assert result.input_cost == 0.0
        assert result.total_cost <= 100 / 1000 * 0.0125


class TestCacheWritePricing:
    """OpenAI's list price, 2026-12-23: 1.25x input for a 30 minute write, 2.5x for 12 hours."""

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("model_id", "per_million_30m", "per_million_12h"),
        [
            (OPENAI_AGENT_MODEL_NAME, 0.125, 0.25),
            (DEFAULT_MODEL_NAME, 0.125, 0.25),
            (COMMS_MODEL_NAME, 0.125, 0.25),
            (OPENAI_VISION_MODEL_NAME, 0.25, 0.5),
        ],
    )
    def test_a_write_costs_more_than_the_input_it_replaces(
        self, model_id: str, per_million_30m: float, per_million_12h: float
    ) -> None:
        """Every one of them was booked at the plain input rate, a fifth too low."""
        short = _cost(model_id, 100_000, written=100_000)
        long = _cost(model_id, 100_000, written=100_000, written_12h=100_000)

        assert short.total_cost == pytest.approx(per_million_30m / 10)
        assert long.total_cost == pytest.approx(per_million_12h / 10)

    def test_the_price_doubles_past_the_long_context_tier(self) -> None:
        result = _cost(OPENAI_AGENT_MODEL_NAME, 400_000, written=400_000)

        assert result.cache_write_cost == pytest.approx(0.1)


class TestLongContextPricing:
    """OpenAI bills a gpt-6-luna request past 272K input tokens at 2x input and 1.5x output, whole."""

    @pytest.mark.regression
    def test_a_request_past_the_tier_is_billed_at_the_long_context_rate(self) -> None:
        result = _cost(OPENAI_AGENT_MODEL_NAME, 300_000, 1_000, cached=280_000)

        # 20K uncached @ $0.20/1M, 280K cached @ $0.02/1M, 1K out @ $0.75/1M
        assert result.input_cost == pytest.approx(0.004)
        assert result.cached_input_cost == pytest.approx(0.0056)
        assert result.output_cost == pytest.approx(0.00075)
        assert result.total_cost == pytest.approx(0.01035)

    def test_a_request_at_the_tier_stays_on_the_standard_rate(self) -> None:
        result = _cost(OPENAI_AGENT_MODEL_NAME, 272_000, 1_000)

        assert result.input_cost == pytest.approx(0.0272)
        assert result.output_cost == pytest.approx(0.0005)

    @pytest.mark.regression
    def test_the_openrouter_id_carries_the_same_tier(self) -> None:
        result = _cost(DEFAULT_MODEL_NAME, 300_000)

        assert result.input_cost == pytest.approx(0.06)

    @pytest.mark.parametrize("model_id", ["gpt-6.2-sol", "gpt-6.3-astra"])
    def test_dev_frontier_openai_models_are_priced_and_tiered_at_272k(self, model_id: str) -> None:
        card = _card(model_id)
        assert card.cache_write is not None
        assert card.long_context is not None
        assert model_pricing.input_token_budget(model_id) == 272_000

        standard = _cost(model_id, 10_000, 1_000, cached=2_000, written=1_000)
        long_ctx = _cost(model_id, 300_000, 1_000)
        assert standard.total_cost > 0.0
        assert long_ctx.input_cost == pytest.approx(300 * card.long_context.input_cost_per_1k)
        assert long_ctx.output_cost == pytest.approx(card.long_context.output_cost_per_1k)


class TestInputTokenBudget:
    @pytest.mark.regression
    def test_a_tiered_model_budgets_up_to_its_price_tier(self) -> None:
        assert model_pricing.input_token_budget(OPENAI_AGENT_MODEL_NAME) == 272_000

    def test_an_untiered_model_budgets_the_whole_window(self) -> None:
        assert model_pricing.input_token_budget(HIL_JUDGE_MODEL_NAME) == DEFAULT_MAX_TOKENS

    def test_a_routing_variant_budgets_as_its_base_model(self) -> None:
        assert model_pricing.input_token_budget(f"{DEFAULT_MODEL_NAME}:nitro") == 272_000

    def test_no_model_budgets_the_whole_window(self) -> None:
        assert model_pricing.input_token_budget(None) == DEFAULT_MAX_TOKENS


class TestAudioPricing:
    def test_a_minute_of_whisper_audio_costs_its_list_price(self) -> None:
        assert model_pricing.calculate_audio_cost(WHISPER_MODEL_NAME, 60.0) == pytest.approx(0.006)

    def test_a_fraction_of_a_second_is_priced(self) -> None:
        assert model_pricing.calculate_audio_cost(WHISPER_MODEL_NAME, 0.123) == 0.0000123

    def test_an_unknown_audio_model_has_no_price(self) -> None:
        assert model_pricing.calculate_audio_cost("whisper-9", 60.0) is None

    def test_no_audio_costs_nothing(self) -> None:
        assert model_pricing.calculate_audio_cost(WHISPER_MODEL_NAME, -3.0) == 0.0

    def test_a_token_model_bills_no_audio(self) -> None:
        assert model_pricing.calculate_audio_cost(OPENAI_AGENT_MODEL_NAME, 60.0) == 0.0
