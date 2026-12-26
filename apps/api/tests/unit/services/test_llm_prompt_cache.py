"""Why an agent step paid full price: the first change since the thread's previous request that explains it."""

import fakeredis.aioredis
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
import pytest

from app.agents.llm.prompt_shape import PromptShape
from app.constants.llm_ledger import (
    CACHE_FINGERPRINT_TTL_SECONDS,
    PROMPT_CACHE_LIFETIME_SECONDS,
    CacheBreak,
)
from app.services import llm_prompt_cache
from app.services.llm_prompt_cache import PromptFingerprint, cache_break, explain_cache_use

PROMPT = SystemMessage("s" * 4_000)
ASKED = HumanMessage("h" * 400)
TOOLS = [{"name": "read"}]
GROWN: list[AnyMessage] = [PROMPT, ASKED, AIMessage("a"), HumanMessage("more")]


def _shape(
    messages: list[AnyMessage],
    *,
    tools: object = TOOLS,
    model: str = "gpt-6-luna",
    cache_key: str | None = "conv-executor",
) -> PromptShape:
    return PromptShape.of(messages, tools, model=model, cache_key=cache_key)


BEFORE = PromptFingerprint.of(_shape([PROMPT, ASKED]), 1_100, sent_at=1_000.0)


def _break(shape: PromptShape, *, cached: int = 0, at: float = 1_010.0) -> CacheBreak | None:
    return cache_break(shape, input_tokens=1_200, cached_tokens=cached, earlier=BEFORE, now=at)


def test_a_step_that_reused_the_request_before_it_broke_nothing() -> None:
    assert _break(_shape(GROWN), cached=1_024) is None


@pytest.mark.parametrize(
    ("shape", "why"),
    [
        (_shape(GROWN, model="gpt-5.6-luna"), CacheBreak.KEY_CHANGED),
        (_shape(GROWN, cache_key="another"), CacheBreak.KEY_CHANGED),
        (_shape(GROWN, tools=[*TOOLS, {"name": "write"}]), CacheBreak.TOOLS_CHANGED),
        (_shape([PROMPT, HumanMessage("a summary")]), CacheBreak.HISTORY_REWRITTEN),
        (_shape(GROWN), CacheBreak.PROVIDER_MISS),
    ],
    ids=["model", "cache-key", "tools", "history", "nothing-changed"],
)
def test_a_cold_step_names_what_changed(shape: PromptShape, why: CacheBreak) -> None:
    assert _break(shape) is why


def test_an_unchanged_request_past_the_promised_lifetime_expired() -> None:
    late = 1_000.0 + PROMPT_CACHE_LIFETIME_SECONDS + 1

    assert _break(_shape(GROWN), at=late) is CacheBreak.EXPIRED


def test_history_rewritten_after_its_cache_expired_cost_nothing_so_the_expiry_is_named() -> None:
    late = 1_000.0 + PROMPT_CACHE_LIFETIME_SECONDS + 1

    assert _break(_shape([PROMPT, HumanMessage("shorter")]), at=late) is CacheBreak.EXPIRED


def test_a_fold_that_kept_the_tools_and_prompt_warm_still_rewrote_history() -> None:
    """Partly cached is still broken: the thread's own turns were read at full price."""
    assert (
        _break(_shape([PROMPT, HumanMessage("a summary")]), cached=900)
        is CacheBreak.HISTORY_REWRITTEN
    )


def test_a_threads_first_step_is_cold_unless_other_threads_kept_its_prompt_warm() -> None:
    shape = _shape([PROMPT, ASKED])

    def first(cached: int) -> CacheBreak | None:
        return cache_break(
            shape, input_tokens=1_100, cached_tokens=cached, earlier=None, now=1_000.0
        )

    assert first(0) is CacheBreak.FIRST_CALL
    assert first(1_000) is None


async def _explain(shape: PromptShape, cached: int) -> CacheBreak | None:
    return await explain_cache_use(
        shape,
        thread_id="executor_1",
        agent_name="executor_agent",
        input_tokens=1_100,
        cached_tokens=cached,
    )


async def test_each_step_is_compared_with_the_one_before_it_on_its_thread(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    assert await _explain(_shape([PROMPT, ASKED]), 0) is CacheBreak.FIRST_CALL
    assert await _explain(_shape(GROWN), 1_024) is None
    assert await _explain(_shape(GROWN, tools=[{"name": "x"}]), 0) is CacheBreak.TOOLS_CHANGED
    assert await _explain(_shape(GROWN, tools=[{"name": "x"}]), 0) is CacheBreak.PROVIDER_MISS

    [key] = await fake_redis.keys("llm_prompt:*")
    stored = await fake_redis.get(key)
    assert b"ssss" not in stored if isinstance(stored, bytes) else "ssss" not in stored


async def test_an_unreachable_redis_costs_the_reason_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_prompt_cache.redis_cache, "redis", None)

    assert await _explain(_shape([PROMPT, ASKED]), 0) is None


def test_nine_tenths_of_the_reusable_prefix_is_reuse_and_less_is_not() -> None:
    earlier = PromptFingerprint.of(_shape([PROMPT, ASKED]), 1_000, sent_at=1_000.0)

    def why(cached: int) -> CacheBreak | None:
        return cache_break(
            _shape(GROWN), input_tokens=1_200, cached_tokens=cached, earlier=earlier, now=1_010.0
        )

    assert why(900) is None
    assert why(899) is CacheBreak.PROVIDER_MISS


def test_a_prompt_lives_to_the_last_second_it_was_promised() -> None:
    assert _break(_shape(GROWN), at=1_000.0 + PROMPT_CACHE_LIFETIME_SECONDS) is (
        CacheBreak.PROVIDER_MISS
    )


async def test_each_agent_of_a_thread_is_compared_with_itself_for_a_day(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await _explain(_shape([PROMPT, ASKED]), 0)

    assert await fake_redis.keys("*") in (
        ["llm_prompt:executor_1:executor_agent"],
        [b"llm_prompt:executor_1:executor_agent"],
    )
    ttl = await fake_redis.ttl("llm_prompt:executor_1:executor_agent")
    assert 0 < ttl <= CACHE_FINGERPRINT_TTL_SECONDS


async def test_a_fingerprint_of_an_older_release_starts_the_thread_over(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await fake_redis.set("llm_prompt:executor_1:executor_agent", '{"shape": "older"}')

    assert await _explain(_shape([PROMPT, ASKED]), 0) is CacheBreak.FIRST_CALL
