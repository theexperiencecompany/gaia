"""Says why an agent step paid full price for a prompt its thread had already sent.

Each step leaves a small fingerprint of its request in Redis: the model, the cache key, digests of
its tools and messages, never their text. The next step on the thread compares itself to it.
"""

import time

from pydantic import BaseModel, ConfigDict, ValidationError

from app.agents.llm.prompt_shape import PromptShape
from app.constants.llm_ledger import (
    CACHE_FINGERPRINT_TTL_SECONDS,
    CACHE_REUSED_FRACTION,
    PROMPT_CACHE_LIFETIME_SECONDS,
    CacheBreak,
)
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from shared.py.wide_events import log

_FINGERPRINT_KEY = "llm_prompt:{thread}:{agent}"


class PromptFingerprint(BaseModel):
    """What one request looked like, as the next one on its thread compares itself to it."""

    model_config = ConfigDict(frozen=True)

    model: str
    cache_key: str | None
    tools: str
    messages: int
    prefix: str
    input_tokens: int
    sent_at: float

    @classmethod
    def of(cls, shape: PromptShape, input_tokens: int, *, sent_at: float) -> "PromptFingerprint":
        count = len(shape.message_digests)
        return cls(
            model=shape.model,
            cache_key=shape.cache_key,
            tools=shape.tools_digest,
            messages=count,
            prefix=shape.prefix_digest(count),
            input_tokens=input_tokens,
            sent_at=sent_at,
        )


def cache_break(
    shape: PromptShape,
    *,
    input_tokens: int,
    cached_tokens: int,
    earlier: PromptFingerprint | None,
    now: float,
) -> CacheBreak | None:
    """Return why the request missed the cache, the first cause that explains it; None when it reused its prefix.

    What it could reuse is the earlier request whole, or with none, its tools and standing prompt,
    which other threads send too.
    """
    split = shape.split(input_tokens)
    reusable = (
        split.tool_schema_tokens + split.static_prompt_tokens
        if earlier is None
        else earlier.input_tokens
    )
    if cached_tokens >= CACHE_REUSED_FRACTION * min(reusable, input_tokens):
        return None
    if earlier is None:
        return CacheBreak.FIRST_CALL
    if (earlier.model, earlier.cache_key) != (shape.model, shape.cache_key):
        return CacheBreak.KEY_CHANGED
    if earlier.tools != shape.tools_digest:
        return CacheBreak.TOOLS_CHANGED
    if earlier.prefix != shape.prefix_digest(earlier.messages):
        return CacheBreak.HISTORY_REWRITTEN
    if now - earlier.sent_at > PROMPT_CACHE_LIFETIME_SECONDS:
        return CacheBreak.EXPIRED
    return CacheBreak.PROVIDER_MISS


async def explain_cache_use(
    shape: PromptShape, *, thread_id: str, agent_name: str, input_tokens: int, cached_tokens: int
) -> CacheBreak | None:
    """Compare the request with its thread's previous one, and leave its own fingerprint for the next.

    A Redis failure is reported and leaves the row's cache_break empty: it costs an explanation.
    """
    now = time.time()
    fingerprint = PromptFingerprint.of(shape, input_tokens, sent_at=now)
    client = redis_cache.redis
    if client is None:
        log.warning(f"{LogTag.STORAGE} Redis unavailable — cache break not explained")
        return None
    try:
        stored = await client.set(
            _FINGERPRINT_KEY.format(thread=thread_id, agent=agent_name),
            fingerprint.model_dump_json(),
            ex=CACHE_FINGERPRINT_TTL_SECONDS,
            get=True,
        )
        earlier = PromptFingerprint.model_validate_json(stored) if stored else None
    except ValidationError as e:
        # Written by a release with another shape: this thread starts over.
        log.warning(f"{LogTag.STORAGE} Unreadable prompt fingerprint", error=str(e))
        earlier = None
    except Exception as e:
        log.warning(
            f"{LogTag.STORAGE} Prompt fingerprint exchange failed — cache break not explained",
            error=str(e),
            error_type=type(e).__name__,
        )
        return None
    return cache_break(
        shape,
        input_tokens=input_tokens,
        cached_tokens=cached_tokens,
        earlier=earlier,
        now=now,
    )
