"""E2E: a fired trigger fans out to subscribed todos, against real Postgres + Redis.

Unlike the dispatch unit test (which mocks the repository, Redis, enqueue,
notifications and completion), every one of those is real here:
dispatch_to_subscribed_todos resolves subscribers via the real todo finders,
evaluates conditions, claims the cooldown slot in real Redis, and runs each
action for real.

Seeding goes through the real todo_repository.add_trigger_subscription, because finders
match an active watch by its status — the exclude_unset regression that once shipped
would store a subscription without status and silently break that match. Needs USE_REAL_SERVICES=1; skipped at collection
otherwise. Does NOT run the woken execute_tracked_todo agent (covered
elsewhere) — only the hand-off, so enqueue_worker_job is spied not executed.
"""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, patch

from arq.connections import ArqRedis
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.constants import notifications
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.models.tell_models import WatchFired
from app.models.todo_models import TodoDocument
from app.models.trigger_subscription_models import (
    ConditionMatch,
    ConditionOperator,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TriggerOrigin,
    TriggerSubscription,
)
from app.models.user_models import UserDocument
from app.services.triggers.subscription_dispatch import dispatch_to_subscribed_todos
from shared.py.ids import new_object_id
from tests.helpers import ensure_postgres_user, last_await

pytestmark = pytest.mark.e2e

_MOD = "app.services.triggers.subscription_dispatch"
_BATCHING = "app.services.triggers.batching"
GMAIL = "gmail_new_message"
GMAIL_SENT = "gmail_email_sent"
SLACK = "slack_new_message"


def _condition(field: str, op: ConditionOperator, value: str) -> SubscriptionCondition:
    return SubscriptionCondition(field_name=field, operator=op, value=value)


async def _seed_watch(
    user_id: str,
    *,
    conditions: list[SubscriptionCondition],
    action: SubscriptionAction = SubscriptionAction.EXECUTE,
    match: ConditionMatch = ConditionMatch.ALL,
    resolution: SubscriptionResolution = SubscriptionResolution.ACCOUNT,
    composio_trigger_ids: list[str] | None = None,
    cooldown_seconds: int = 0,
    trigger_name: str = GMAIL,
    labels: list[str] | None = None,
) -> tuple[str, TriggerSubscription]:
    """Create a todo, then attach a subscription through the real update path.

    The update path (not create) is deliberate: it is the one that dropped nested
    defaults via exclude_unset before the fix, and it is what registration
    actually uses.
    """
    todo = await todo_repository.create(
        TodoDocument.model_validate(
            {"user_id": user_id, "title": "Chase the thing", "labels": labels or []}
        )
    )
    subscription = TriggerSubscription(
        trigger_name=trigger_name,
        conditions=conditions,
        match=match,
        action=action,
        cooldown_seconds=cooldown_seconds,
        resolution=resolution,
        composio_trigger_ids=composio_trigger_ids or [],
    )
    await todo_repository.add_trigger_subscription(
        todo.id, user_id=user_id, subscription=subscription
    )
    return todo.id, subscription


@pytest.fixture
async def _new_user(pg_engine: AsyncEngine) -> AsyncIterator[str]:
    """Yield a fresh users row's id; deleting it takes its todos and watches with it."""
    user = await user_repository.create(UserDocument(email=f"{new_object_id()}@example.com"))
    yield user.id
    await user_repository.delete(user.id)


@pytest.mark.usefixtures("real_redis")
class TestTriggerDispatchAgainstRealInfra:
    async def test_a_matching_event_enqueues_execute_with_its_origin(self, _new_user) -> None:
        todo_id, sub = await _seed_watch(
            _new_user, conditions=[_condition("thread_id", ConditionOperator.EQUALS, "t-1")]
        )

        with patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue:
            with patch(f"{_MOD}.capture"):
                fired = await dispatch_to_subscribed_todos(
                    GMAIL, None, _new_user, {"thread_id": "t-1", "sender": "a@acme.com"}
                )

        assert fired == 1
        # The subscription was found by the real $elemMatch on status="active",
        # which only passes if it round-tripped whole through the update path.
        assert enqueue.await_count == 1
        args = last_await(enqueue).args
        assert args[1] == "execute_tracked_todo"
        assert args[2] == todo_id
        origin = args[3]
        assert isinstance(origin, TriggerOrigin)
        assert origin.subscription_id == sub.id
        assert origin.payload["thread_id"] == "t-1"

    async def test_a_non_matching_payload_does_not_fire(self, _new_user) -> None:
        await _seed_watch(
            _new_user, conditions=[_condition("thread_id", ConditionOperator.EQUALS, "t-1")]
        )

        with patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue:
            with patch(f"{_MOD}.capture"):
                fired = await dispatch_to_subscribed_todos(
                    GMAIL, None, _new_user, {"thread_id": "t-999"}
                )

        assert fired == 0
        enqueue.assert_not_awaited()

    async def test_the_users_own_reply_on_the_watched_thread_wakes_the_todo(
        self, _new_user
    ) -> None:
        todo_id, sub = await _seed_watch(
            _new_user,
            trigger_name=GMAIL_SENT,
            conditions=[_condition("thread_id", ConditionOperator.EQUALS, "t-1")],
        )
        reply: dict[str, object] = {
            "thread_id": "t-1",
            "recipients": "alice@acme.com, bob@acme.com",
        }

        with patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue:
            with patch(f"{_MOD}.capture"):
                fired = await dispatch_to_subscribed_todos(GMAIL_SENT, None, _new_user, reply)

        assert fired == 1
        _pool, task_name, woken_todo_id, origin = last_await(enqueue).args
        assert task_name == "execute_tracked_todo"
        assert woken_todo_id == todo_id
        assert origin.subscription_id == sub.id
        assert origin.trigger_name == GMAIL_SENT
        assert origin.payload["thread_id"] == "t-1"

    async def test_a_reply_on_another_thread_does_not_wake_the_todo(self, _new_user) -> None:
        await _seed_watch(
            _new_user,
            trigger_name=GMAIL_SENT,
            conditions=[_condition("thread_id", ConditionOperator.EQUALS, "t-1")],
        )

        with patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue:
            with patch(f"{_MOD}.capture"):
                fired = await dispatch_to_subscribed_todos(
                    GMAIL_SENT, None, _new_user, {"thread_id": "t-2"}
                )

        assert fired == 0
        enqueue.assert_not_awaited()

    async def test_a_per_resource_event_resolves_by_trigger_id_without_a_user(
        self, _new_user
    ) -> None:
        # Unique per run: the lookup spans users, and the test database is not
        # wiped, so a fixed id also matched every earlier run's todo.
        trigger_id = f"ti-{new_object_id()}"
        todo_id, _ = await _seed_watch(
            _new_user,
            trigger_name=SLACK,
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=[trigger_id],
            conditions=[],
        )

        with patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue:
            with patch(f"{_MOD}.capture"):
                fired = await dispatch_to_subscribed_todos(
                    SLACK, trigger_id, None, {"channel": "C1"}
                )

        assert fired == 1
        assert last_await(enqueue).args[2] == todo_id

    async def test_any_mode_fires_on_a_single_matching_condition(self, _new_user) -> None:
        # match=any: one satisfied condition is enough, where match=all would need both.
        await _seed_watch(
            _new_user,
            match=ConditionMatch.ANY,
            conditions=[
                _condition("sender", ConditionOperator.CONTAINS, "acme.com"),
                _condition("sender", ConditionOperator.CONTAINS, "northwind.com"),
            ],
        )

        with patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue:
            with patch(f"{_MOD}.capture"):
                fired = await dispatch_to_subscribed_todos(
                    GMAIL, None, _new_user, {"sender": "ap@northwind.com"}
                )

        assert fired == 1
        assert enqueue.await_count == 1

    async def test_a_second_fire_inside_the_window_is_held_for_the_next_run(
        self, _new_user, real_redis
    ) -> None:
        todo_id, sub = await _seed_watch(
            _new_user,
            cooldown_seconds=300,
            conditions=[_condition("thread_id", ConditionOperator.EQUALS, "t-1")],
        )

        with (
            patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue,
            patch(f"{_BATCHING}.enqueue_worker_job", new_callable=AsyncMock) as drain,
            patch(f"{_MOD}.capture"),
        ):
            first = await dispatch_to_subscribed_todos(
                GMAIL, None, _new_user, {"thread_id": "t-1", "message_id": "m-1"}
            )
            second = await dispatch_to_subscribed_todos(
                GMAIL, None, _new_user, {"thread_id": "t-1", "message_id": "m-2"}
            )

        # The real SET NX window is claimed by the first fire, which runs now; the
        # second lands inside the 300s window and waits in the todo's buffer.
        assert (first, second) == (1, 1)
        assert enqueue.await_count == 1
        (held,) = await real_redis.lrange(f"trigger_batch:todo:{todo_id}", 0, -1)
        origin = TriggerOrigin.model_validate_json(held)
        assert (origin.subscription_id, origin.payload["message_id"]) == (sub.id, "m-2")
        assert last_await(drain).args[1:3] == ("execute_tracked_todo", todo_id)

    async def test_notify_tells_the_user_and_leaves_the_todo_open(
        self, _new_user, pg_engine: AsyncEngine, worker_pool: ArqRedis
    ) -> None:
        await ensure_postgres_user(pg_engine, _new_user)
        todo_id, sub = await _seed_watch(
            _new_user,
            action=SubscriptionAction.NOTIFY,
            conditions=[_condition("thread_id", ConditionOperator.EQUALS, "t-1")],
        )

        with patch(f"{_MOD}.capture"):
            fired = await dispatch_to_subscribed_todos(GMAIL, None, _new_user, {"thread_id": "t-1"})

        assert fired == 1
        (told,) = [
            job.args[0]
            for job in await worker_pool.queued_jobs()
            if job.function == notifications.TELL_TASK
        ]
        assert [type(fact) for fact in told.facts] == [WatchFired]
        # notify changes no todo state — that is the whole point of the action.
        after = await todo_repository.get(todo_id, user_id=_new_user)
        assert after is not None and after.completed is False
        assert len(after.trigger_subscriptions) == 1

    async def test_complete_action_completes_the_todo_and_tears_down_the_watch(
        self, _new_user
    ) -> None:
        todo_id, _ = await _seed_watch(
            _new_user,
            action=SubscriptionAction.COMPLETE,
            conditions=[_condition("thread_id", ConditionOperator.EQUALS, "t-1")],
        )

        with patch(f"{_MOD}.capture"):
            fired = await dispatch_to_subscribed_todos(GMAIL, None, _new_user, {"thread_id": "t-1"})

        assert fired == 1
        after = await todo_repository.get(todo_id, user_id=_new_user)
        assert after is not None
        assert after.completed is True
        # Completion tears the watch down, or a done todo keeps burning events.
        assert after.trigger_subscriptions == []

    async def test_a_paused_subscription_does_not_fire(self, _new_user) -> None:
        # The real $elemMatch requires status="active"; a paused watch is invisible
        # to dispatch until the integration reconnects.
        await _seed_watch(
            _new_user, conditions=[_condition("thread_id", ConditionOperator.EQUALS, "t-1")]
        )
        # Pause the stored subscription through the repository's pause path.
        (todo,) = await todo_repository.find_active_by_user_and_trigger(_new_user, GMAIL)
        await todo_repository.pause_trigger_subscriptions(
            todo.id,
            user_id=_new_user,
            subscription_ids={todo.trigger_subscriptions[0].id},
        )

        with patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue:
            with patch(f"{_MOD}.capture"):
                fired = await dispatch_to_subscribed_todos(
                    GMAIL, None, _new_user, {"thread_id": "t-1"}
                )

        assert fired == 0
        enqueue.assert_not_awaited()
