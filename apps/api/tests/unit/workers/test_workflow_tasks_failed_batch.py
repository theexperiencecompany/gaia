"""A failed batched run hands its events to the next one, unless running them again could do harm."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import ExitStack
import json
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import pytest

from app.agents.tools.run_record import append_call
from app.db.redis import AsyncRedisCommands
from app.models.workflow_execution_models import RecordedCall
from app.models.workflow_models import Workflow
from app.services.triggers.batching import (
    MAX_TRIGGER_BATCH_EVENTS,
    MAX_TRIGGER_BATCH_RETURNS,
    TRIGGER_BATCH_KEY,
    drain_trigger_batch,
)
from app.services.workflow.execution_service import (
    PlaybookFallbackFailed,
    WorkflowRunFailed,
    WorkflowTurnFailed,
)
from app.workers.tasks.workflow_tasks import execute_workflow_by_id
from tests.unit.workers.test_workflow_tasks import (
    _FirePatches,
    _make_workflow,
    _no_real_analytics,  # noqa: F401 -- autouse there, active here only when imported
    _onboarded_user,  # noqa: F401 -- autouse there, active here only when imported
)

pytestmark = pytest.mark.unit

_RULE = "app.services.workflow.unhandled_events"
_EVENTS = [{"id": "email-1"}, {"id": "email-2"}]
_READS = "GMAIL_FETCH_EMAILS"
_SENDS = "GMAIL_SEND_EMAIL"


class _Batch:
    """One workflow whose batch lives in Redis, and what each of its fires runs into."""

    def __init__(
        self, redis: AsyncRedisCommands, seams: _FirePatches, workflow: Workflow, log: MagicMock
    ) -> None:
        self.redis, self.seams, self.workflow, self.log = redis, seams, workflow, log
        self.key = TRIGGER_BATCH_KEY.format(workflow_id=workflow.id)

    async def arrive(self, *events: dict[str, str]) -> None:
        await self.redis.rpush(self.key, *(json.dumps(event) for event in events))

    async def waiting(self) -> list[dict[str, str]]:
        return [json.loads(raw) for raw in await self.redis.lrange(self.key, 0, -1)]

    def outcome(self) -> object:
        """Return what the last failure recorded as the fate of its events."""
        return self.log.set_ns.call_args.kwargs["failed_batch_events"]

    async def fire(self, failure: Exception | Callable[..., Awaitable[None]] | None = None) -> None:
        self.seams.chat.side_effect = failure
        context: dict[str, object] = {
            "trigger_type": "integration",
            "trigger_batch_key": self.key,
        }
        if failure is None:
            await execute_workflow_by_id({}, self.workflow.id, context)
            return
        with pytest.raises(WorkflowRunFailed):
            await execute_workflow_by_id({}, self.workflow.id, context)


@pytest.fixture
async def batch(fake_redis: fakeredis.aioredis.FakeRedis) -> AsyncIterator[_Batch]:
    workflow = _make_workflow()
    seams = _FirePatches(workflow)
    seams.drain = AsyncMock(side_effect=drain_trigger_batch)

    async def resolve(user_id: str, name: str) -> str:
        assert user_id == workflow.user_id
        return name

    async def reads(tool: str) -> bool:
        return tool == _READS

    with (
        ExitStack() as stack,
        patch(f"{_RULE}.resolve_tool", resolve),
        patch(f"{_RULE}.reads_only", reads),
        patch(f"{_RULE}.coalesce_window_seconds", MagicMock(return_value=900)) as window,
        patch(f"{_RULE}.log") as log,
        patch("app.workers.tasks.workflow_tasks.enforce_tiered_limit", AsyncMock()),
    ):
        seams.enter(stack)
        yield _Batch(cast(AsyncRedisCommands, fake_redis), seams, workflow, log)
        assert all(call.args == (workflow.trigger_config,) for call in window.call_args_list)


def _turn_failed(*, stopped: bool = False) -> WorkflowTurnFailed:
    return WorkflowTurnFailed("model down", conversation_id="conv_1", trace=[], stopped=stopped)


async def test_events_of_a_failed_run_wait_ahead_of_newer_ones(batch: _Batch) -> None:
    await batch.arrive(*_EVENTS)
    await append_call("exec_1", RecordedCall(tool_name=_READS))

    await batch.fire(_turn_failed())
    await batch.arrive({"id": "email-3"})

    assert await batch.waiting() == [*_EVENTS, {"id": "email-3"}]
    assert batch.outcome() == "given_back"
    batch.seams.reschedule.assert_awaited_once()


async def test_a_batch_that_overflows_on_return_drops_its_oldest_events(batch: _Batch) -> None:
    await batch.arrive(*_EVENTS)
    newer = [{"id": f"new-{n}"} for n in range(MAX_TRIGGER_BATCH_EVENTS - 1)]

    async def more_arrive_mid_run(*_args: object, **_kwargs: object) -> None:
        await batch.arrive(*newer)
        raise _turn_failed()

    await batch.fire(more_arrive_mid_run)

    assert await batch.waiting() == [_EVENTS[1], *newer]


async def test_a_run_that_already_sent_something_is_not_repeated(batch: _Batch) -> None:
    await batch.arrive(*_EVENTS)
    await append_call("exec_1", RecordedCall(tool_name=_READS))
    await append_call("exec_1", RecordedCall(tool_name=_SENDS))

    await batch.fire(_turn_failed())

    assert await batch.waiting() == []
    assert batch.outcome() == "kept_run_had_acted"


async def test_what_a_stopped_replay_sent_counts_too(batch: _Batch) -> None:
    await batch.arrive(*_EVENTS)
    trace = [RecordedCall(tool_name=_SENDS, replayed=True)]

    await batch.fire(
        PlaybookFallbackFailed(RuntimeError("down"), conversation_id="conv_1", trace=trace)
    )

    assert await batch.waiting() == []


@pytest.mark.parametrize("wrapped", [False, True])
async def test_a_run_the_user_stopped_is_not_started_again(batch: _Batch, wrapped: bool) -> None:
    await batch.arrive(*_EVENTS)
    stopped: Exception = _turn_failed(stopped=True)
    if wrapped:
        stopped = PlaybookFallbackFailed(stopped, conversation_id="conv_1", trace=[])

    batch.seams.chat.side_effect = stopped
    ended = await execute_workflow_by_id(
        {}, batch.workflow.id, {"trigger_type": "integration", "trigger_batch_key": batch.key}
    )

    assert ended.endswith("stopped by the user")
    assert await batch.waiting() == []


async def test_a_run_that_keeps_failing_stops_costing_the_user(batch: _Batch) -> None:
    await batch.arrive(*_EVENTS)

    for _ in range(MAX_TRIGGER_BATCH_RETURNS):
        await batch.fire(_turn_failed())
        assert await batch.waiting() == _EVENTS
    await batch.fire(_turn_failed())

    assert await batch.redis.keys("trigger_batch:*") == []
    assert batch.outcome() == "dropped_after_repeated_failures"


async def test_a_good_run_restores_the_full_number_of_retries(batch: _Batch) -> None:
    await batch.arrive(*_EVENTS)
    for _ in range(MAX_TRIGGER_BATCH_RETURNS):
        await batch.fire(_turn_failed())
    await batch.fire()
    await batch.arrive({"id": "email-3"})

    await batch.fire(_turn_failed())

    assert await batch.waiting() == [{"id": "email-3"}]


async def test_returned_events_live_as_long_as_a_fresh_batch(batch: _Batch) -> None:
    await batch.arrive(*_EVENTS)

    await batch.fire(_turn_failed())

    assert 3500 < await batch.redis.ttl(batch.key) <= 3600
    assert 3500 < await batch.redis.ttl(f"{batch.key}:returns") <= 3600


async def test_the_runs_own_failure_is_raised_when_the_events_cannot_go_back(
    batch: _Batch,
) -> None:
    await batch.arrive(*_EVENTS)
    with patch(f"{_RULE}.read_run_record", AsyncMock(side_effect=ConnectionError("Redis down"))):
        await batch.fire(_turn_failed())
