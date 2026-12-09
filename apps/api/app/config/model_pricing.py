"""Model pricing for token cost calculation — the rate card ships in code.

Pricing used to be synced by hand from a database table. Nothing enforced the sync, so prod drifted: the
vision/memory model's row went missing and every one of its calls was priced at
DEFAULT_PRICING (~10x its real input rate) with only an error log to show for
it. Models are constants in constants/llm.py; their prices now live beside
them, so a rate changes in the same reviewed deploy as the model id, and the
unit suite fails if a runtime-referenced model has no rate.
"""

from typing import NamedTuple, TypedDict

from app.config.settings import settings
from app.constants.llm import (
    DEFAULT_MAX_TOKENS,
    OPENAI_IMAGE_MODEL_NAME,
    SIM_STUB_MODEL_NAME,
    WHISPER_MODEL_NAME,
)
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

# Default cached-input price as a fraction of full input price when the
# model entry doesn't specify one. Matches Gemini's standard implicit-cache
# discount.
DEFAULT_CACHED_INPUT_FRACTION = 0.25


class LongContextPricing(NamedTuple):
    """The rates a request is billed at, whole, once its input passes above_input_tokens."""

    above_input_tokens: int
    input_cost_per_1k: float
    output_cost_per_1k: float
    cached_input_cost_per_1k: float


class ModelPricing(NamedTuple):
    input_cost_per_1k: float
    output_cost_per_1k: float
    cached_input_cost_per_1k: float = 0.0
    long_context: LongContextPricing | None = None
    #: An audio model's rate, billed by the second of audio rather than by the token.
    audio_cost_per_second: float = 0.0


# OpenAI bills a gpt-6-luna request past 272K input tokens at 2x input and 1.5x output.
# List price 2026-12-02 (developers.openai.com/api/docs/pricing): $0.20/$0.75/$0.02 per 1M.
_GPT_6_LUNA_LONG_CONTEXT = LongContextPricing(
    above_input_tokens=272_000,
    input_cost_per_1k=0.0002,
    output_cost_per_1k=0.00075,
    cached_input_cost_per_1k=0.00002,
)


# Default fallback pricing for unknown models. Cached-input is 25% of input.
DEFAULT_PRICING = ModelPricing(
    input_cost_per_1k=0.001,
    output_cost_per_1k=0.002,
    cached_input_cost_per_1k=0.001 * DEFAULT_CACHED_INPUT_FRACTION,
)

# Per-1k USD rates by model id: the price only where the provider reports no
# per-call cost (direct OpenAI, direct Gemini); elsewhere the provider's
# figure is booked. Rows track list prices by hand; re-check when an id moves.
MODEL_PRICING: dict[str, ModelPricing] = {
    # DEFAULT_MODEL_NAME / PAID_MODEL_NAME. UNUSED AS A PRICE: OpenRouter reports
    # every call's cost; this only keeps a cost-less reply off DEFAULT_PRICING.
    # OpenRouter list price 2026-11-03: $0.10/$0.50/$0.01 per 1M.
    "openai/gpt-6-luna": ModelPricing(
        input_cost_per_1k=0.0001,
        output_cost_per_1k=0.0005,
        cached_input_cost_per_1k=0.00001,
        long_context=_GPT_6_LUNA_LONG_CONTEXT,
    ),
    # DEFAULT_MODEL_NAME until 2026-11-03: historical llm_call events still meter at the
    # rate actually served. DeepSeek's first-party list price: $0.15/$0.60/$0.003 per 1M.
    "deepseek/deepseek-v4.1-flash-1017": ModelPricing(
        input_cost_per_1k=0.00015,
        output_cost_per_1k=0.0006,
        cached_input_cost_per_1k=0.000003,
    ),
    # CLOUDFLARE_MODEL_NAME, every role while Workers AI is configured. Cloudflare list
    # price 2026-11-13: $0.30/$1.20/$0.006 per 1M in/out/cached.
    "@cf/deepseek-ai/deepseek-v4.1-flash-1017": ModelPricing(
        input_cost_per_1k=0.0003,
        output_cost_per_1k=0.0012,
        cached_input_cost_per_1k=0.000006,
    ),
    # JEV_TEXT_MODEL, the retired browser agent's model, and DEFAULT_MODEL_NAME
    # until 2026-11-02: historical llm_call events still meter at the rate actually served.
    "deepseek/deepseek-v4-flash-0731": ModelPricing(
        input_cost_per_1k=0.00004,
        output_cost_per_1k=0.00008,
        cached_input_cost_per_1k=0.000016,
    ),
    # HIL_JUDGE_MODEL_NAME — the approval gate's judge (+ eval winner 42/50) —
    # and JEV_TEXT_MODEL, the text helper that writes typed values
    # for Jev's decisions. Live 2026-09-20: $0.30/$2.50/$0.03 per 1M in/out/cached.
    "google/gemini-3.5-flash-lite": ModelPricing(
        input_cost_per_1k=0.0003,
        output_cost_per_1k=0.0025,
        cached_input_cost_per_1k=0.00003,
    ),
    # OPENAI_IMAGE_MODEL_NAME, billed per token: an image is its text prompt in and its image
    # tokens out. List price 2026-12-02: $5 text in, $1.25 cached text, $30 image out per 1M.
    OPENAI_IMAGE_MODEL_NAME: ModelPricing(
        input_cost_per_1k=0.005,
        output_cost_per_1k=0.03,
        cached_input_cost_per_1k=0.00125,
    ),
    # MEMORY_MODEL_NAME / VISION_MODEL_NAME — deliberately a different provider
    # than the graph lane (see constants/llm.py for the cache-collision reason).
    "gemini-3.1-flash-lite": ModelPricing(
        input_cost_per_1k=0.0001,
        output_cost_per_1k=0.0004,
        cached_input_cost_per_1k=0.000025,
    ),
    # "DeepSeek V4 Flash 0423" (Apr 2026): deprecated because its provider pool
    # can't cache or hold session affinity for tool-carrying requests. Row stays
    # so historical llm_call events still meter at the rate actually served.
    "deepseek/deepseek-v4-flash": ModelPricing(
        input_cost_per_1k=0.00006426,
        output_cost_per_1k=0.00012852,
        cached_input_cost_per_1k=0.000012852,
    ),
    # JEV_MODEL, TypeSafe's decision model, served by OpenRouter.
    # $0.042 per 1M input tokens, nothing for output (a decision returns choices,
    # not generated tokens). Confirmed billed 1.722e-05 for 410 in / 38 out tokens.
    "~typesafe/jev-latest": ModelPricing(
        input_cost_per_1k=0.000042,
        output_cost_per_1k=0.0,
        cached_input_cost_per_1k=0.0,
    ),
    # COMMS_MODEL_NAME, the comms lane direct on OpenAI. List price 2026-09-26:
    # $0.20/$1.20 per 1M in/out, $0.02 cached (developers.openai.com/api/docs/pricing).
    "gpt-5.6-luna": ModelPricing(
        input_cost_per_1k=0.0002,
        output_cost_per_1k=0.0012,
        cached_input_cost_per_1k=0.00002,
    ),
    # OPENAI_AGENT_MODEL_NAME (executor, subagents) and ARTIFACT_MODEL_NAME, direct on OpenAI,
    # at the rate OpenRouter lists for openai/gpt-6-luna (2026-11-03), a pass-through price.
    "gpt-6-luna": ModelPricing(
        input_cost_per_1k=0.0001,
        output_cost_per_1k=0.0005,
        cached_input_cost_per_1k=0.00001,
        long_context=_GPT_6_LUNA_LONG_CONTEXT,
    ),
    # WHISPER_MODEL_NAME, voice-note transcription direct on OpenAI. List price 2026-12-02:
    # $0.006 per minute of audio (developers.openai.com/api/docs/pricing).
    WHISPER_MODEL_NAME: ModelPricing(
        input_cost_per_1k=0.0, output_cost_per_1k=0.0, audio_cost_per_second=0.006 / 60
    ),
    # GAIA_SIM_MODE's scripted stub (tools/llm-stub): every sim call names it, and it costs nothing.
    SIM_STUB_MODEL_NAME: ModelPricing(input_cost_per_1k=0.0, output_cost_per_1k=0.0),
    # LOCAL DEV TESTING ONLY (DEV_LLM_MODEL=gpt-4.1-mini over the OpenAI custom
    # lane) - do not ship. OpenAI list price: $0.40/$1.60 per 1M in/out, $0.10 cached.
    "gpt-4.1-mini": ModelPricing(
        input_cost_per_1k=0.0004,
        output_cost_per_1k=0.0016,
        cached_input_cost_per_1k=0.0001,
    ),
}


def get_model_pricing(model_name: str) -> ModelPricing:
    """Return the rate card for model_name, or DEFAULT_PRICING (logged) if unregistered."""
    pricing = _rate_card(model_name)
    if pricing is not None:
        return pricing
    if _is_dev_custom_model(model_name):
        # Any id a developer points DEV_LLM_MODEL at: unpriced by design, and the
        # ledger still marks it cost_source="table". An error per call was noise.
        return DEFAULT_PRICING
    # A model id missing from the table is priced at DEFAULT_PRICING, which is
    # not its real rate — so it must never pass quietly.
    log.error(
        f"{LogTag.AGENT} model missing from pricing table — priced at DEFAULT_PRICING",
        model_name=model_name,
    )
    return DEFAULT_PRICING


def _rate_card(model_name: str) -> ModelPricing | None:
    """Return model_name's own row, or its base model's for an OpenRouter routing variant."""
    pricing = MODEL_PRICING.get(model_name)
    if pricing is not None:
        return pricing
    # OpenRouter routing variants ("model:nitro" sorts providers by throughput,
    # ":floor" by price) name the same model; its rate card is the base id's.
    # No rate-card id holds a colon, so partition would split the same.
    base, _, variant = model_name.rpartition(":")  # pragma: no mutate
    return MODEL_PRICING.get(base) if variant else None


def input_token_budget(model_name: str | None) -> int:
    """Return the most input a call to model_name should carry: its window, capped at its price tier."""
    pricing = _rate_card(model_name) if model_name else None
    if pricing is None or pricing.long_context is None:
        return DEFAULT_MAX_TOKENS
    return min(DEFAULT_MAX_TOKENS, pricing.long_context.above_input_tokens)


def _is_dev_custom_model(model_name: str) -> bool:
    """Whether model_name is the development-only custom endpoint's model (DEV_LLM_MODEL)."""
    return settings.deployment.dev_tools and model_name == settings.DEV_LLM_MODEL


class TokenCost(TypedDict):
    input_cost: float
    cached_input_cost: float
    output_cost: float
    total_cost: float


def calculate_token_cost(
    model_name: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int | None = 0,
) -> TokenCost:
    """Calculate the cost in USD for token usage.

    cached_tokens is the subset of input_tokens that hit the prompt cache. A request
    past the model's long-context tier is billed at that tier's rates, whole.
    Returns input_cost (uncached portion only), cached_input_cost, output_cost and total_cost.
    """
    card = get_model_pricing(model_name)
    tier = card.long_context
    pricing: ModelPricing | LongContextPricing = (
        tier if tier is not None and input_tokens > tier.above_input_tokens else card
    )

    cached = max(int(cached_tokens or 0), 0)
    cached = min(cached, max(int(input_tokens), 0))
    uncached = max(int(input_tokens) - cached, 0)

    input_cost = (uncached / 1000) * pricing.input_cost_per_1k
    cached_input_cost = (cached / 1000) * pricing.cached_input_cost_per_1k
    output_cost = (output_tokens / 1000) * pricing.output_cost_per_1k
    total_cost = input_cost + cached_input_cost + output_cost

    return {
        "input_cost": round(input_cost, 6),
        "cached_input_cost": round(cached_input_cost, 6),
        "output_cost": round(output_cost, 6),
        "total_cost": round(total_cost, 6),
    }


def calculate_audio_cost(model_name: str, seconds: float) -> float:
    """Return the USD cost of seconds of audio on model_name, rounded like a token cost."""
    return round(max(seconds, 0.0) * get_model_pricing(model_name).audio_cost_per_second, 6)
