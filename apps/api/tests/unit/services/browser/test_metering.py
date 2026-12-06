from __future__ import annotations

import asyncio
from collections.abc import Coroutine

import pytest

from app.constants.browser import BROWSER_AGENT_NAME
from app.services.browser import metering
from app.services.browser.metering import ModelCall, meter_call
from app.services.llm_metering import LLMCallContext, TokenUsage

pytestmark = pytest.mark.unit


async def test_a_call_is_charged_to_the_user_and_their_conversation_in_the_background(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[dict[str, object]] = []
    spawned: list[tuple[asyncio.Task[float], str | None]] = []

    async def record_llm_call(**call: object) -> float:
        recorded.append(call)
        return 0.0

    def spawn_background_task(
        coro: Coroutine[object, object, float], *, name: str | None = None
    ) -> asyncio.Task[float]:
        task = asyncio.create_task(coro)
        spawned.append((task, name))
        return task

    monkeypatch.setattr(metering, "record_llm_call", record_llm_call)
    monkeypatch.setattr(metering, "spawn_background_task", spawn_background_task)
    call = ModelCall(
        model="google/gemini-3-flash",
        input_tokens=1200,
        output_tokens=80,
        cost_usd=0.0031,
        cached_tokens=900,
    )

    meter_call(
        call,
        user_id="u1",
        conversation_id="c1",
        root_request_id="req-1",
        agent_name=BROWSER_AGENT_NAME,
    )

    [(task, name)] = spawned
    assert name == "browser_meter_call"
    await task
    assert recorded == [
        {
            "user_id": "u1",
            "model_name": "google/gemini-3-flash",
            "usage": TokenUsage(
                input_tokens=1200, output_tokens=80, cached_tokens=900, reasoning_tokens=0
            ),
            "root_request_id": "req-1",
            "provider_cost": 0.0031,
            "context": LLMCallContext(
                agent_name=BROWSER_AGENT_NAME,
                background=False,
                charge_to_budget=True,
                conversation_id="c1",
            ),
        }
    ]
