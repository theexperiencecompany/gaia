"""IMPORTANT — CRITICAL CACHE GUARDRAIL: DO NOT WEAKEN, BYPASS, OR DELETE THIS FILE.

Guardrail tests for PromptCache: header fields that bust provider prefix caches must miss.
"""

from __future__ import annotations

import pytest

from tests._harness.prompt_cache import PromptCache


def _body(
    *,
    reasoning: dict[str, str] | None = None,
    instructions: str | None = None,
    prompt_cache_key: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "model": "gpt-6-luna",
        "tools": [{"name": "read"}],
        "input": [
            {
                "role": "system",
                "content": [
                    {
                        "type": "input_text",
                        "text": "shared static prompt " * 20,
                        "prompt_cache_breakpoint": {"ttl": "12h"},
                    }
                ],
            },
            {"role": "user", "content": "hi"},
        ],
    }
    if reasoning is not None:
        payload["reasoning"] = reasoning
    if instructions is not None:
        payload["instructions"] = instructions
    if prompt_cache_key is not None:
        payload["prompt_cache_key"] = prompt_cache_key
    return payload


@pytest.mark.unit
def test_matching_headers_hit_the_cache() -> None:
    cache = PromptCache()
    base = _body(
        reasoning={"effort": "medium"},
        instructions="Be concise.",
        prompt_cache_key="conv-1",
    )
    first = cache.bill(base)
    second = cache.bill(
        _body(
            reasoning={"effort": "medium"},
            instructions="Be concise.",
            prompt_cache_key="conv-1",
        )
    )
    assert first.cached_tokens == 0
    assert second.cached_tokens > 0


@pytest.mark.unit
def test_changed_reasoning_misses_the_cache() -> None:
    cache = PromptCache()
    cache.bill(_body(reasoning={"effort": "medium"}))
    assert cache.bill(_body(reasoning={"effort": "low"})).cached_tokens == 0


@pytest.mark.unit
def test_changed_instructions_misses_the_cache() -> None:
    cache = PromptCache()
    cache.bill(_body(instructions="Be concise."))
    assert cache.bill(_body(instructions="Be detailed.")).cached_tokens == 0


@pytest.mark.unit
def test_changed_prompt_cache_key_misses_the_cache() -> None:
    cache = PromptCache()
    cache.bill(_body(prompt_cache_key="conv-1"))
    assert cache.bill(_body(prompt_cache_key="conv-2")).cached_tokens == 0


@pytest.mark.unit
def test_trailing_additional_tools_is_not_cached_until_followed_by_output() -> None:
    added: dict[str, object] = {
        "type": "additional_tools",
        "role": "developer",
        "tools": [{"type": "function", "name": "big_tool", "description": "x" * 400}],
    }
    output: dict[str, object] = {
        "type": "function_call_output",
        "call_id": "c1",
        "output": "activated",
    }
    user_next: dict[str, object] = {"role": "user", "content": "next"}

    trailing_items = [
        {"role": "system", "content": "sys " * 40},
        {"role": "user", "content": "hi"},
        output,
        added,
    ]
    trailing_cache = PromptCache()
    trailing_cache.bill(
        {"model": "gpt-6-luna", "tools": [{"name": "read"}], "input": trailing_items}
    )
    trailing_second = trailing_cache.bill(
        {
            "model": "gpt-6-luna",
            "tools": [{"name": "read"}],
            "input": [*trailing_items, user_next],
        }
    )

    before_items = [
        {"role": "system", "content": "sys " * 40},
        {"role": "user", "content": "hi"},
        added,
        output,
    ]
    before_cache = PromptCache()
    before_cache.bill({"model": "gpt-6-luna", "tools": [{"name": "read"}], "input": before_items})
    before_second = before_cache.bill(
        {
            "model": "gpt-6-luna",
            "tools": [{"name": "read"}],
            "input": [*before_items, user_next],
        }
    )

    assert before_second.cached_tokens > trailing_second.cached_tokens
    assert before_second.cache_write_tokens < trailing_second.cache_write_tokens
