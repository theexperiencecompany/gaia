"""What one OpenRouter generation lookup makes of each answer it can get."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from scripts import _openrouter


def _client(*responses: httpx.Response) -> httpx.AsyncClient:
    answers = iter(responses)
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: next(answers)))


async def _lookup(*responses: httpx.Response) -> _openrouter._Lookup:
    async with _client(*responses) as client:
        return await _openrouter._lookup_generation(client, "key", "gen-1", asyncio.Semaphore(1))


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    async def instant(_seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", instant)


@pytest.mark.regression
async def test_a_request_timeout_is_retried_not_raised() -> None:
    """Regression: one 408 from OpenRouter killed a 30-day dry run nine days in."""
    found = await _lookup(
        httpx.Response(408),
        httpx.Response(200, json={"data": {"total_cost": 0.002, "provider_name": "OpenAI"}}),
    )

    assert found.resolved
    assert found.record is not None and found.record.spend == 0.002


async def test_timeouts_on_every_attempt_leave_it_unresolved_to_ask_again() -> None:
    found = await _lookup(*[httpx.Response(408)] * _openrouter._LOOKUP_ATTEMPTS)

    assert not found.resolved


async def test_a_refusal_that_will_not_change_still_fails_loud() -> None:
    with pytest.raises(httpx.HTTPStatusError):
        await _lookup(httpx.Response(401))


@pytest.mark.regression
async def test_only_openrouters_own_generation_ids_are_asked_about(tmp_path: Path) -> None:
    """Regression: a direct-lane response id reached OpenRouter, which answered 400 and killed the run."""
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["id"])
        return httpx.Response(200, json={"data": {"total_cost": 0.001}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        known = await _openrouter.resolve_generations(
            client, "key", ["gen-1", "id-1794654145013", "chatcmpl-9"], tmp_path / "day.json"
        )

    assert asked == ["gen-1"]
    assert set(known) == {"gen-1"}


def test_a_record_cached_before_is_byok_was_kept_is_asked_again(tmp_path: Path) -> None:
    cache = tmp_path / "2026-11-20.json"
    cache.write_text(
        json.dumps(
            {
                "legacy": {"total_cost": 0.0, "provider_name": "OpenAI"},
                "current": {"total_cost": 0.0, "provider_name": "OpenAI", "is_byok": True},
                "gone": None,
            }
        )
    )

    assert _openrouter._read_cache(cache) == {
        "current": _openrouter.GenerationRecord(
            total_cost=0.0, provider_name="OpenAI", is_byok=True
        ),
        "gone": None,
    }
