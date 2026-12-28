"""A blocking subagent call entered again takes the thread its dead run still holds; nobody else can."""

from dataclasses import replace
from typing import Any

import pytest

from app.agents.core.background.running_registry import RunningSubagents
from app.models.agent_models import RunningSubagent

pytestmark = pytest.mark.unit

HELD = RunningSubagent(
    subagent_id="row-1",
    subagent_thread_id="thread-1",
    integration_id="spawn",
    agent_name="spawned_subagent",
    task_summary="",
    started_at="",
)


async def test_the_same_call_frees_the_thread_its_dead_run_held(fake_redis: Any) -> None:
    registry = RunningSubagents("c1")
    assert await registry.claim(HELD)

    assert await registry.left_by_dead_run(HELD)
    assert await registry.get("row-1") is None
    assert await registry.claim(HELD)


async def test_another_call_leaves_the_thread_to_its_holder(fake_redis: Any) -> None:
    registry = RunningSubagents("c1")
    assert await registry.claim(HELD)
    other = replace(HELD, subagent_id="row-2")

    assert not await registry.left_by_dead_run(other)
    assert not await registry.claim(other)
    assert await registry.get("row-1") == HELD
