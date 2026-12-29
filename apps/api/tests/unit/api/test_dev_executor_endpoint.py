"""The dev /executor endpoint runs the executor with exactly what it was asked for."""

from unittest.mock import AsyncMock, patch

import pytest

from app.api.v1.endpoints import dev
from app.schemas.dev_schemas import (
    DevAgentRunResponse,
    DevRunUsage,
    DevToolCall,
    RunDevAgentRequest,
)


@pytest.mark.unit
async def test_the_request_reaches_the_executor_run_and_its_answer_comes_back() -> None:
    answer = DevAgentRunResponse(
        user_id="u1",
        conversation_id="conv-1",
        thread_id="executor_conv-1",
        agent="executor_agent",
        message="<run_stalled>report</run_stalled>",
        converged=False,
        usage=DevRunUsage(
            input_tokens=12_400,
            cached_tokens=9_100,
            output_tokens=320,
            reasoning_tokens=80,
            cost_usd=0.0042,
            llm_calls=3,
        ),
        tool_calls=[
            DevToolCall(name="web_search_tool", args_preview='{"query":"london"}', failed=False)
        ],
    )
    payload = RunDevAgentRequest(
        email="dev@gaia.local", task="do it", conversation_id="conv-1", model="minimax-m3"
    )

    with patch.object(dev, "run_executor_direct", AsyncMock(return_value=answer)) as run:
        response = await dev.run_executor(payload)

    run.assert_awaited_once_with("dev@gaia.local", "do it", "conv-1", "minimax-m3")
    assert response is answer
    dumped = response.model_dump()
    assert dumped["usage"] == {
        "input_tokens": 12_400,
        "cached_tokens": 9_100,
        "output_tokens": 320,
        "reasoning_tokens": 80,
        "cost_usd": 0.0042,
        "llm_calls": 3,
    }
    assert dumped["tool_calls"] == [
        {"name": "web_search_tool", "args_preview": '{"query":"london"}', "failed": False}
    ]


@pytest.mark.unit
def test_dev_agent_run_response_keeps_usage_and_tool_calls_optional() -> None:
    minimal = DevAgentRunResponse(
        user_id="u1",
        conversation_id="conv-1",
        thread_id="executor_conv-1",
        agent="executor_agent",
        message="FINAL ANSWER: 42",
    )

    assert minimal.usage is None
    assert minimal.tool_calls == []
