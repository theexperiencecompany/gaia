"""The dev endpoints: a direct executor run, and what a seeding records."""

from unittest.mock import AsyncMock, patch

import pytest

from app.api.v1.endpoints import dev
from app.schemas.dev_schemas import (
    DevAgentRunResponse,
    RunDevAgentRequest,
    SeedDevDataRequest,
    SeedDevDataResponse,
)
from tests.helpers import captured_wide_event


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


@pytest.mark.unit
async def test_seed_wide_event_records_the_requested_counts() -> None:
    seeded = SeedDevDataResponse(
        email="dev@gaia.local",
        user_id="u1",
        tasks_created=3,
        conversations_created=2,
        postmarks_created=12,
        editions_created=0,
        platforms_linked=[],
        platform_user_ids={},
        pro=False,
        notifications_created=0,
    )
    with patch(
        "app.api.v1.endpoints.dev.seed_dev_data",
        new_callable=AsyncMock,
        return_value=seeded,
    ):
        async with captured_wide_event() as event:
            await dev.seed_dev_user_data(
                SeedDevDataRequest(
                    email="dev@gaia.local", tasks=3, conversations=2, postmarks=12, editions=4
                )
            )

    assert event["dev"] == {
        "operation": "seed",
        "email": "dev@gaia.local",
        "tasks": 3,
        "conversations": 2,
        "postmarks": 12,
        "editions": 4,
        "user_id": "u1",
    }
