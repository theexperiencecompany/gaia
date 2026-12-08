"""Unit tests for app.services.triggers.todo_trigger_window.

A todo's trigger window is its cost fence: one agent run per window, and every
event inside it held for the run at the window's end. Redis is fakeredis, so
the window key's value and TTL and the held list behave as in production.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from redis.exceptions import RedisError
import time_machine

from app.db.redis import redis_cache
from app.models.todo_models import TodoDocument
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    SubscriptionResolution,
    TriggerOrigin,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)
from app.services.triggers.batching import MAX_TRIGGER_BATCH_EVENTS
from app.services.triggers.todo_trigger_window import (
    TriggerWindow,
    buffer_todo_trigger_event,
    buffer_todo_trigger_event_until,
    held_todo_trigger_events,
    hold_trigger_event_while_paused,
    open_trigger_window,
    release_trigger_events_held_while_paused,
    reschedule_todo_trigger_drain,
    trigger_window,
)
from app.utils.occurrence import occurrence_stamp
from app.utils.redis_utils import RedisPoolManager
from tests.helpers import captured_wide_event

pytestmark = pytest.mark.unit

TODO_ID = "d7071d09ca908f903e13d1b4"
WINDOW_KEY = f"todo_trigger_window:{TODO_ID}"
BATCH_KEY = f"trigger_batch:todo:{TODO_ID}"
HOLD_KEY = f"trigger_hold:todo:{TODO_ID}"
REFILLED = "[TRIGGER] Trigger batch refilled mid-run — follow-up run scheduled"


def _watch(
    cooldown_seconds: int,
    action: SubscriptionAction = SubscriptionAction.EXECUTE,
    status: TriggerSubscriptionStatus = TriggerSubscriptionStatus.ACTIVE,
) -> TriggerSubscription:
    return TriggerSubscription(
        trigger_name="gmail_new_message",
        action=action,
        resolution=SubscriptionResolution.ACCOUNT,
        cooldown_seconds=cooldown_seconds,
        status=status,
    )


def _todo(*watches: TriggerSubscription) -> TodoDocument:
    return TodoDocument(
        id=TODO_ID, user_id="user-1", title="Chase Acme", trigger_subscriptions=list(watches)
    )


def _now() -> int:
    return occurrence_stamp(datetime.now(UTC))


def _event(message_id: str = "m-1") -> TriggerOrigin:
    return TriggerOrigin(
        subscription_id="sub-1",
        trigger_name="gmail_new_message",
        payload={"message_id": message_id},
    )


@pytest.fixture
def pool() -> Iterator[MagicMock]:
    """Serve an ARQ pool whose enqueue_job records the drain runs scheduled."""
    arq_pool = MagicMock(enqueue_job=AsyncMock(return_value=MagicMock()))
    with patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=arq_pool)):
        yield arq_pool


class TestTriggerWindowSize:
    def test_the_window_is_the_longest_live_execute_cooldown(self) -> None:
        before = _now()
        window = trigger_window(
            _todo(
                _watch(300),
                _watch(900),
                _watch(3600, action=SubscriptionAction.NOTIFY),
            )
        )

        assert (window.key, window.seconds) == (WINDOW_KEY, 900)
        assert before + 900 <= window.end <= _now() + 900

    def test_a_paused_watch_does_not_stretch_the_window(self) -> None:
        """Dispatch never fires a paused watch, so its cooldown must not hold back the live one's replies."""
        window = trigger_window(
            _todo(_watch(300), _watch(3600, status=TriggerSubscriptionStatus.PAUSED))
        )

        assert window.seconds == 300

    def test_a_todo_with_no_live_execute_watch_opens_no_window(self) -> None:
        before = _now()
        window = trigger_window(
            _todo(
                _watch(600, action=SubscriptionAction.NOTIFY),
                _watch(600, status=TriggerSubscriptionStatus.PAUSED),
            )
        )

        assert window.seconds == 0
        assert before <= window.end <= _now()


class TestOpenTriggerWindow:
    async def test_the_window_holds_its_end_until_it_closes(self, fake_redis) -> None:
        await open_trigger_window(TriggerWindow(key=WINDOW_KEY, seconds=900, end=1_790_000_900))

        assert await fake_redis.get(WINDOW_KEY) == "1790000900"
        assert 899 <= await fake_redis.ttl(WINDOW_KEY) <= 900

    async def test_a_one_second_window_still_opens(self, fake_redis) -> None:
        await open_trigger_window(TriggerWindow(key=WINDOW_KEY, seconds=1, end=1_790_000_001))

        assert await fake_redis.get(WINDOW_KEY) == "1790000001"

    async def test_a_zero_window_stays_shut(self, fake_redis) -> None:
        with patch.object(fake_redis, "set", AsyncMock()) as write:
            await open_trigger_window(TriggerWindow(key=WINDOW_KEY, seconds=0, end=1_790_000_000))

        write.assert_not_awaited()
        assert await fake_redis.exists(WINDOW_KEY) == 0

    async def test_without_redis_the_run_goes_on_and_says_so(self, monkeypatch) -> None:
        monkeypatch.setattr(redis_cache, "redis", None)

        async with captured_wide_event() as event:
            await open_trigger_window(TriggerWindow(key=WINDOW_KEY, seconds=900, end=1))

        assert event["warnings"] == [
            {"msg": "todo_trigger.window_unavailable", "window_key": WINDOW_KEY}
        ]

    async def test_a_failed_window_write_does_not_stop_the_run(self, fake_redis) -> None:
        """The run has already drained its held events; an exception here would lose them."""
        with patch.object(fake_redis, "set", AsyncMock(side_effect=RedisError("reset"))):
            async with captured_wide_event() as event:
                await open_trigger_window(TriggerWindow(key=WINDOW_KEY, seconds=900, end=1))

        assert event["warnings"] == [
            {
                "msg": "todo_trigger.window_unavailable",
                "window_key": WINDOW_KEY,
                "error": "reset",
                "error_type": "RedisError",
            }
        ]


class TestHoldingEvents:
    async def test_an_event_inside_an_open_window_drains_at_its_end(self, fake_redis, pool) -> None:
        window_end = _now() + 600
        await fake_redis.set(WINDOW_KEY, str(window_end), ex=600)

        assert await buffer_todo_trigger_event(TODO_ID, _event())

        (held,) = await fake_redis.lrange(BATCH_KEY, 0, -1)
        assert TriggerOrigin.model_validate_json(held) == _event()
        call = pool.enqueue_job.await_args
        assert call.args == ("execute_tracked_todo", TODO_ID)
        assert call.kwargs["_job_id"] == f"trigger_batch:todo:{TODO_ID}:{window_end}"
        assert call.kwargs["trigger_window"] == window_end
        assert 598 <= call.kwargs["_defer_by"] <= 600

    async def test_an_event_with_no_window_open_drains_now(self, fake_redis, pool) -> None:
        before = _now()

        assert await buffer_todo_trigger_event(TODO_ID, _event())

        call = pool.enqueue_job.await_args
        assert call.kwargs["_defer_by"] == 0
        assert before <= call.kwargs["trigger_window"] <= _now()

    async def test_a_refill_drains_at_the_open_windows_end_and_names_the_todo(
        self, fake_redis, pool
    ) -> None:
        window_end = _now() + 300
        await fake_redis.set(WINDOW_KEY, str(window_end), ex=300)
        await fake_redis.rpush(BATCH_KEY, _event().model_dump_json())

        with patch("app.services.triggers.batching.log") as log_mock:
            assert await reschedule_todo_trigger_drain(TODO_ID)

        call = pool.enqueue_job.await_args
        assert call.kwargs["_job_id"] == f"trigger_batch:todo:{TODO_ID}:{window_end}"
        assert 298 <= call.kwargs["_defer_by"] <= 300
        log_mock.info.assert_called_once_with(
            REFILLED, todo_id=TODO_ID, window_seconds=call.kwargs["_defer_by"]
        )

    async def test_an_event_that_cannot_be_held_is_logged_against_its_todo(
        self, monkeypatch
    ) -> None:
        monkeypatch.setattr(redis_cache, "redis", None)

        with patch("app.services.triggers.batching.log") as log_mock:
            assert not await buffer_todo_trigger_event(TODO_ID, _event())

        assert log_mock.warning.call_args.kwargs == {"todo_id": TODO_ID}

    async def test_nothing_held_schedules_no_drain(self, fake_redis, pool) -> None:
        assert not await reschedule_todo_trigger_drain(TODO_ID)

        pool.enqueue_job.assert_not_awaited()


class TestHoldingEventsUntilQuietHoursEnd:
    """An event held for the morning drains then, and no run in between sends it sooner."""

    async def test_a_held_event_drains_when_quiet_hours_end(self, fake_redis, pool) -> None:
        morning = _now() + 6 * 3600

        assert await buffer_todo_trigger_event_until(
            TODO_ID, _event(), datetime.fromtimestamp(morning, UTC)
        )

        (held,) = await fake_redis.lrange(BATCH_KEY, 0, -1)
        assert TriggerOrigin.model_validate_json(held) == _event()
        call = pool.enqueue_job.await_args
        assert call.kwargs["_job_id"] == f"trigger_batch:todo:{TODO_ID}:{morning}"
        assert call.kwargs["trigger_window"] == morning
        assert 6 * 3600 - 2 <= call.kwargs["_defer_by"] <= 6 * 3600

    async def test_a_run_that_ends_overnight_leaves_the_held_event_for_the_morning(
        self, fake_redis, pool
    ) -> None:
        morning = _now() + 6 * 3600
        await buffer_todo_trigger_event_until(
            TODO_ID, _event(), datetime.fromtimestamp(morning, UTC)
        )
        pool.enqueue_job.reset_mock()

        # What every run's end calls, a scheduled or resumed run overnight included.
        assert await reschedule_todo_trigger_drain(TODO_ID)

        assert pool.enqueue_job.await_args.kwargs["trigger_window"] == morning

    async def test_a_window_open_past_the_morning_keeps_its_later_end(
        self, fake_redis, pool
    ) -> None:
        later = _now() + 2 * 3600
        await fake_redis.set(WINDOW_KEY, str(later), ex=2 * 3600)

        assert await buffer_todo_trigger_event_until(
            TODO_ID, _event(), datetime.fromtimestamp(_now() + 3600, UTC)
        )

        assert pool.enqueue_job.await_args.kwargs["trigger_window"] == later

    async def test_the_window_lives_until_the_morning_and_no_longer(self, fake_redis, pool) -> None:
        with time_machine.travel(datetime(2026, 10, 1, 21, 0, tzinfo=UTC), tick=False):
            await buffer_todo_trigger_event_until(
                TODO_ID, _event(), datetime(2026, 10, 2, 2, 30, tzinfo=UTC)
            )

            assert await fake_redis.ttl(WINDOW_KEY) == 5 * 3600 + 30 * 60

    async def test_a_morning_already_here_still_holds_for_a_second(self, fake_redis, pool) -> None:
        with time_machine.travel(datetime(2026, 10, 2, 2, 30, tzinfo=UTC), tick=False):
            await buffer_todo_trigger_event_until(TODO_ID, _event(), datetime.now(UTC))

            assert await fake_redis.ttl(WINDOW_KEY) == 1

    async def test_a_failed_window_stretch_holds_nothing_and_says_why(
        self, fake_redis, pool
    ) -> None:
        with patch.object(fake_redis, "set", AsyncMock(side_effect=RedisError("reset"))):
            async with captured_wide_event() as event:
                held = await buffer_todo_trigger_event_until(
                    TODO_ID, _event(), datetime.fromtimestamp(_now() + 3600, UTC)
                )

        assert held is False
        assert await fake_redis.lrange(BATCH_KEY, 0, -1) == []
        assert event["warnings"] == [
            {
                "msg": "todo_trigger.window_unavailable",
                "window_key": WINDOW_KEY,
                "error": "reset",
                "error_type": "RedisError",
            }
        ]

    async def test_every_held_event_is_read_oldest_first_and_stays_held(
        self, fake_redis, pool
    ) -> None:
        morning = datetime.fromtimestamp(_now() + 3600, UTC)
        for message_id in ("m-1", "m-2", "m-3"):
            await buffer_todo_trigger_event_until(TODO_ID, _event(message_id), morning)

        held = await held_todo_trigger_events(TODO_ID)

        assert held == [_event("m-1"), _event("m-2"), _event("m-3")]
        assert len(await fake_redis.lrange(BATCH_KEY, 0, -1)) == 3

    async def test_without_redis_an_event_is_not_held_and_says_so(self, monkeypatch) -> None:
        monkeypatch.setattr(redis_cache, "redis", None)

        async with captured_wide_event() as event:
            held = await buffer_todo_trigger_event_until(
                TODO_ID, _event(), datetime.fromtimestamp(_now() + 3600, UTC)
            )

        assert held is False
        assert event["warnings"] == [
            {"msg": "todo_trigger.window_unavailable", "window_key": WINDOW_KEY}
        ]


class TestEventsHeldWhilePaused:
    async def test_an_event_held_while_paused_schedules_no_run(self, fake_redis, pool) -> None:
        assert await hold_trigger_event_while_paused(TODO_ID, _event())

        (held,) = await fake_redis.lrange(HOLD_KEY, 0, -1)
        assert TriggerOrigin.model_validate_json(held) == _event()
        assert await fake_redis.exists(BATCH_KEY) == 0
        pool.enqueue_job.assert_not_awaited()

    async def test_a_release_replays_each_held_event_exactly_once(self, fake_redis, pool) -> None:
        await hold_trigger_event_while_paused(TODO_ID, _event("m-1"))
        await hold_trigger_event_while_paused(TODO_ID, _event("m-2"))

        assert await release_trigger_events_held_while_paused(TODO_ID) == 2
        assert await release_trigger_events_held_while_paused(TODO_ID) == 0

        batch = [
            TriggerOrigin.model_validate_json(e) for e in await fake_redis.lrange(BATCH_KEY, 0, -1)
        ]
        assert batch == [_event("m-1"), _event("m-2")]
        assert await fake_redis.exists(HOLD_KEY) == 0
        assert {c.args for c in pool.enqueue_job.await_args_list} == {
            ("execute_tracked_todo", TODO_ID)
        }

    async def test_a_release_whose_run_cannot_be_scheduled_raises_and_the_retry_schedules_it(
        self, fake_redis, pool
    ) -> None:
        await hold_trigger_event_while_paused(TODO_ID, _event())
        pool.enqueue_job.side_effect = ConnectionError("arq down")

        with pytest.raises(ConnectionError, match="^arq down$"):
            await release_trigger_events_held_while_paused(TODO_ID)

        pool.enqueue_job.side_effect = None
        assert await release_trigger_events_held_while_paused(TODO_ID) == 0
        (held,) = await fake_redis.lrange(BATCH_KEY, 0, -1)
        assert TriggerOrigin.model_validate_json(held) == _event()
        assert pool.enqueue_job.await_args.args == ("execute_tracked_todo", TODO_ID)

    async def test_without_redis_a_release_raises_rather_than_strand_the_events(
        self, monkeypatch
    ) -> None:
        monkeypatch.setattr(redis_cache, "redis", None)

        with pytest.raises(RuntimeError, match=f"events held for {TODO_ID} cannot replay"):
            await release_trigger_events_held_while_paused(TODO_ID)

    async def test_a_full_hold_keeps_the_newest_events(self, fake_redis, pool) -> None:
        for n in range(MAX_TRIGGER_BATCH_EVENTS + 1):
            await hold_trigger_event_while_paused(TODO_ID, _event(f"m-{n}"))

        held = [
            TriggerOrigin.model_validate_json(e) for e in await fake_redis.lrange(HOLD_KEY, 0, -1)
        ]
        assert len(held) == MAX_TRIGGER_BATCH_EVENTS
        assert (held[0], held[-1]) == (_event("m-1"), _event(f"m-{MAX_TRIGGER_BATCH_EVENTS}"))

    async def test_without_redis_an_event_is_not_held_and_says_so(self, monkeypatch) -> None:
        monkeypatch.setattr(redis_cache, "redis", None)

        async with captured_wide_event() as event:
            assert await hold_trigger_event_while_paused(TODO_ID, _event()) is False

        assert event["warnings"] == [{"msg": "todo_trigger.hold_unavailable", "todo_id": TODO_ID}]

    async def test_a_failed_hold_write_is_reported_not_raised(self, fake_redis) -> None:
        with patch.object(fake_redis, "rpush", AsyncMock(side_effect=RedisError("reset"))):
            async with captured_wide_event() as event:
                assert await hold_trigger_event_while_paused(TODO_ID, _event()) is False

        assert event["warnings"] == [
            {
                "msg": "todo_trigger.hold_unavailable",
                "todo_id": TODO_ID,
                "error": "reset",
                "error_type": "RedisError",
            }
        ]
