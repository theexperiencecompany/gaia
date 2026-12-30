"""Model pricing for token cost calculation — the rate card ships in code.

Pricing used to be synced by hand from a database table. Nothing enforced the sync, so prod drifted: the
vision/memory model's row went missing and every one of its calls was priced at
a default ~10x its real input rate. Models are constants in constants/llm.py; their
prices now live beside them, so a rate changes in the same reviewed deploy as the
model id. A model with no rate is never given one: the unit suite fails on it, and
in production its calls are recorded as unpriced, with an error.
"""

from dataclasses import dataclass
from typing import NamedTuple

from app.constants.catalog import GEMINI_EMBEDDING_MODEL
from app.constants.hil import HIL_JEV_JUDGE_MODEL_NAME, HIL_JEV_MODEL_NAME
from app.constants.llm import (
    DEFAULT_MAX_TOKENS,
    OPENAI_IMAGE_MODEL_NAME,
    SIM_STUB_MODEL_NAME,
    WHISPER_MODEL_NAME,
)
from app.constants.memory import HOSTED_EMBEDDING_MODEL

# A cost is kept to a billionth of a dollar: one embedded query costs well under a millionth.
_COST_DECIMALS = 9


class CacheWritePricing(NamedTuple):
    """What a token written to the prompt cache costs in place of the input rate, by the lifetime asked for."""

    cost_per_1k_30m: float
    cost_per_1k_12h: float


class LongContextPricing(NamedTuple):
    """The rates a request is billed at, whole, once its input passes above_input_tokens."""

    above_input_tokens: int
    input_cost_per_1k: float
    output_cost_per_1k: float
    cached_input_cost_per_1k: float
    cache_write: CacheWritePricing | None = None


class ModelPricing(NamedTuple):
    input_cost_per_1k: float
    output_cost_per_1k: float
    cached_input_cost_per_1k: float = 0.0
    long_context: LongContextPricing | None = None
    #: None where the provider bills a cache write as plain input.
    cache_write: CacheWritePricing | None = None
    #: An audio model's rate, billed by the second of audio rather than by the token.
    audio_cost_per_second: float = 0.0


# From GPT-5.6 on, OpenAI bills a cache write at 1.25x input for its 30 minute lifetime and
# 2.5x for 12 hours. List price 2026-12-23: $0.125/$0.25 per 1M, doubled past the long tier.
_GPT_6_LUNA_CACHE_WRITE = CacheWritePricing(cost_per_1k_30m=0.000125, cost_per_1k_12h=0.00025)

# OpenAI bills a gpt-6-luna request past 272K input tokens at 2x input and 1.5x output.
# List price 2026-12-02 (developers.openai.com/api/docs/pricing): $0.20/$0.75/$0.02 per 1M.
_GPT_6_LUNA_LONG_CONTEXT = LongContextPricing(
    above_input_tokens=272_000,
    input_cost_per_1k=0.0002,
    output_cost_per_1k=0.00075,
    cached_input_cost_per_1k=0.00002,
    cache_write=CacheWritePricing(cost_per_1k_30m=0.00025, cost_per_1k_12h=0.0005),
)

# List price 2026-12-23 (ai.google.dev/gemini-api/docs/pricing): $0.25/$1.50/$0.025 per 1M.
_GEMINI_3_1_FLASH_LITE = ModelPricing(
    input_cost_per_1k=0.00025, output_cost_per_1k=0.0015, cached_input_cost_per_1k=0.000025
)

# $0.042 per 1M input tokens, nothing for output: a decision returns choices, not generated
# tokens. Confirmed billed 1.2642e-05 for 301 in / 21 out tokens on 2026-12-23.
_JEV = ModelPricing(input_cost_per_1k=0.000042, output_cost_per_1k=0.0)

# Per-1k USD rates by model id: the price only where the provider reports no
# per-call cost (direct OpenAI, direct Gemini); elsewhere the provider's
# figure is booked. Rows track list prices by hand; re-check when an id moves.
MODEL_PRICING: dict[str, ModelPricing] = {
    # DEFAULT_MODEL_NAME / PAID_MODEL_NAME. OpenRouter reports every call's cost; this prices
    # a reply that states none.
    # OpenRouter list price 2026-11-03: $0.10/$0.50/$0.01 per 1M.
    "openai/gpt-6-luna": ModelPricing(
        input_cost_per_1k=0.0001,
        output_cost_per_1k=0.0005,
        cached_input_cost_per_1k=0.00001,
        long_context=_GPT_6_LUNA_LONG_CONTEXT,
        cache_write=_GPT_6_LUNA_CACHE_WRITE,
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
    # The retired browser agent's text model, and DEFAULT_MODEL_NAME
    # until 2026-11-02: historical llm_call events still meter at the rate actually served.
    "deepseek/deepseek-v4-flash-0731": ModelPricing(
        input_cost_per_1k=0.00004,
        output_cost_per_1k=0.00008,
        cached_input_cost_per_1k=0.000016,
    ),
    # HIL_JUDGE_MODEL_NAME — the approval gate's judge (+ eval winner 42/50).
    # Live 2026-09-20: $0.30/$2.50/$0.03 per 1M in/out/cached.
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
    "gemini-3.1-flash-lite": _GEMINI_3_1_FLASH_LITE,
    # OPENROUTER_VISION_MODEL_NAME: the same model at Google's own price, through OpenRouter.
    "google/gemini-3.1-flash-lite": _GEMINI_3_1_FLASH_LITE,
    # "DeepSeek V4 Flash 0423" (Apr 2026): deprecated because its provider pool
    # can't cache or hold session affinity for tool-carrying requests. Row stays
    # so historical llm_call events still meter at the rate actually served.
    "deepseek/deepseek-v4-flash": ModelPricing(
        input_cost_per_1k=0.00006426,
        output_cost_per_1k=0.00012852,
        cached_input_cost_per_1k=0.000012852,
    ),
    # HIL_JEV_MODEL_NAME, HIL_JEV_JUDGE_MODEL_NAME and the retired browser agent's decision model.
    # OpenRouter states each decision's cost; this prices one that states none.
    HIL_JEV_MODEL_NAME: _JEV,
    HIL_JEV_JUDGE_MODEL_NAME: _JEV,
    "~typesafe/jev-latest": _JEV,
    # OPENAI_VISION_MODEL_NAME, direct on OpenAI (vision fallback; gpt-6-luna has no image input). List price 2026-12-23
    # (developers.openai.com/api/docs/models/gpt-5.6-luna): $0.20/$1.20/$0.02 per 1M in/out/cached,
    # writes at 1.25x input, and past 272K input tokens 2x input and 1.5x output.
    "gpt-5.6-luna": ModelPricing(
        input_cost_per_1k=0.0002,
        output_cost_per_1k=0.0012,
        cached_input_cost_per_1k=0.00002,
        cache_write=CacheWritePricing(cost_per_1k_30m=0.00025, cost_per_1k_12h=0.0005),
        long_context=LongContextPricing(
            above_input_tokens=272_000,
            input_cost_per_1k=0.0004,
            output_cost_per_1k=0.0018,
            cached_input_cost_per_1k=0.00004,
            cache_write=CacheWritePricing(cost_per_1k_30m=0.0005, cost_per_1k_12h=0.001),
        ),
    ),
    # OPENAI_AGENT_MODEL_NAME (executor, subagents) and ARTIFACT_MODEL_NAME, direct on OpenAI,
    # at the rate OpenRouter lists for openai/gpt-6-luna (2026-11-03), a pass-through price.
    "gpt-6-luna": ModelPricing(
        input_cost_per_1k=0.0001,
        output_cost_per_1k=0.0005,
        cached_input_cost_per_1k=0.00001,
        long_context=_GPT_6_LUNA_LONG_CONTEXT,
        cache_write=_GPT_6_LUNA_CACHE_WRITE,
    ),
    # DEV-ONLY (DEV_MODEL_OPTIONS): provisional list-rate estimate for dev benchmarking
    # ($1.25/$10.00/$0.125 per 1M; 1.25x/2.5x cache write; 2x/1.5x past 272K).
    "gpt-6.2-sol": ModelPricing(
        input_cost_per_1k=0.00125,
        output_cost_per_1k=0.01,
        cached_input_cost_per_1k=0.000125,
        cache_write=CacheWritePricing(cost_per_1k_30m=0.0015625, cost_per_1k_12h=0.003125),
        long_context=LongContextPricing(
            above_input_tokens=272_000,
            input_cost_per_1k=0.0025,
            output_cost_per_1k=0.015,
            cached_input_cost_per_1k=0.00025,
            cache_write=CacheWritePricing(cost_per_1k_30m=0.003125, cost_per_1k_12h=0.00625),
        ),
    ),
    # DEV-ONLY (DEV_MODEL_OPTIONS): provisional list-rate estimate for dev benchmarking
    # ($2.50/$15.00/$0.25 per 1M; 1.25x/2.5x cache write; 2x/1.5x past 272K).
    "gpt-6.3-astra": ModelPricing(
        input_cost_per_1k=0.0025,
        output_cost_per_1k=0.015,
        cached_input_cost_per_1k=0.00025,
        cache_write=CacheWritePricing(cost_per_1k_30m=0.003125, cost_per_1k_12h=0.00625),
        long_context=LongContextPricing(
            above_input_tokens=272_000,
            input_cost_per_1k=0.005,
            output_cost_per_1k=0.0225,
            cached_input_cost_per_1k=0.0005,
            cache_write=CacheWritePricing(cost_per_1k_30m=0.00625, cost_per_1k_12h=0.0125),
        ),
    ),
    # WHISPER_MODEL_NAME, voice-note transcription direct on OpenAI. List price 2026-12-02:
    # $0.006 per minute of audio (developers.openai.com/api/docs/pricing).
    WHISPER_MODEL_NAME: ModelPricing(
        input_cost_per_1k=0.0, output_cost_per_1k=0.0, audio_cost_per_second=0.006 / 60
    ),
    # The hosted embedder. List price 2026-12-23: $0.02 per 1M tokens
    # (developers.openai.com/api/docs/models/text-embedding-3-small).
    HOSTED_EMBEDDING_MODEL.name: ModelPricing(input_cost_per_1k=0.00002, output_cost_per_1k=0.0),
    # The tool and trigger catalog's embedder. List price 2026-12-23: $0.15 per 1M tokens.
    GEMINI_EMBEDDING_MODEL: ModelPricing(input_cost_per_1k=0.00015, output_cost_per_1k=0.0),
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


def rate_card(model_name: str) -> ModelPricing | None:
    """Return model_name's own row, or its base model's for an OpenRouter routing variant; None when unpriced."""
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
    pricing = rate_card(model_name) if model_name else None
    if pricing is None or pricing.long_context is None:
        return DEFAULT_MAX_TOKENS
    return min(DEFAULT_MAX_TOKENS, pricing.long_context.above_input_tokens)


@dataclass(frozen=True)
class TokenCost:
    """What one request cost in USD, by the rate each part was billed at."""

    input_cost: float
    cached_input_cost: float
    cache_write_cost: float
    output_cost: float
    total_cost: float


@dataclass(frozen=True)
class BilledTokens:
    """One request's token counts by the rate each is billed at; every cache count is a subset of input_tokens."""

    input_tokens: int
    output_tokens: int
    cached_tokens: int = 0
    #: Tokens written to the prompt cache at any lifetime.
    cache_write_tokens: int = 0
    #: Those of them written for 12 hours.
    cache_write_12h_tokens: int = 0


def calculate_token_cost(model_name: str, tokens: BilledTokens) -> TokenCost | None:
    """Return the cost in USD of one request on model_name, or None when the table has no price for it.

    A request past the model's long-context tier is billed at that tier's rates, whole. input_cost
    is the plain input alone: a token read from or written to the cache is billed at that rate instead.
    """
    card = rate_card(model_name)
    if card is None:
        return None
    tier = card.long_context
    pricing: ModelPricing | LongContextPricing = (
        tier if tier is not None and tokens.input_tokens > tier.above_input_tokens else card
    )
    remaining = max(tokens.input_tokens, 0)
    cached = min(max(tokens.cached_tokens, 0), remaining)
    remaining -= cached
    written = min(max(tokens.cache_write_tokens, 0), remaining) if pricing.cache_write else 0
    plain = remaining - written

    input_cost = plain / 1000 * pricing.input_cost_per_1k
    cached_input_cost = cached / 1000 * pricing.cached_input_cost_per_1k
    cache_write_cost = 0.0
    if pricing.cache_write is not None:
        long_lived = min(max(tokens.cache_write_12h_tokens, 0), written)
        cache_write_cost = (written - long_lived) / 1000 * pricing.cache_write.cost_per_1k_30m
        cache_write_cost += long_lived / 1000 * pricing.cache_write.cost_per_1k_12h
    output_cost = tokens.output_tokens / 1000 * pricing.output_cost_per_1k
    total = input_cost + cached_input_cost + cache_write_cost + output_cost
    return TokenCost(
        input_cost=round(input_cost, _COST_DECIMALS),
        cached_input_cost=round(cached_input_cost, _COST_DECIMALS),
        cache_write_cost=round(cache_write_cost, _COST_DECIMALS),
        output_cost=round(output_cost, _COST_DECIMALS),
        total_cost=round(total, _COST_DECIMALS),
    )


def calculate_audio_cost(model_name: str, seconds: float) -> float | None:
    """Return the USD cost of seconds of audio on model_name; None when the table has no price for it."""
    card = rate_card(model_name)
    return (
        None
        if card is None
        else round(max(seconds, 0.0) * card.audio_cost_per_second, _COST_DECIMALS)
    )
