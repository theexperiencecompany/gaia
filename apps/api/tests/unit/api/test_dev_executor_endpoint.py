"""The dev /executor endpoint runs the executor with exactly what it was asked for."""

from unittest.mock import AsyncMock, patch

import pytest

from app.api.v1.endpoints import dev
from app.schemas.dev_schemas import DevAgentRunResponse, RunDevAgentRequest


@pytest.mark.unit
async def test_the_request_reaches_the_executor_run_and_its_answer_comes_back() -> None:
    answer = DevAgentRunResponse(
        user_id="u1",
        conversation_id="conv-1",
        thread_id="executor_conv-1",
        agent="executor_agent",
        message="<run_stalled>report</run_stalled>",
        converged=False,
    )
    payload = RunDevAgentRequest(
        email="dev@gaia.local", task="do it", conversation_id="conv-1", model="minimax-m3"
    )

    with patch.object(dev, "run_executor_direct", AsyncMock(return_value=answer)) as run:
        response = await dev.run_executor(payload)

    run.assert_awaited_once_with("dev@gaia.local", "do it", "conv-1", "minimax-m3")
    assert response is answer
