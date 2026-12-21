"""A trigger subscription ending at its deadline: a never-fired watch wakes its todo, a fired one ends quietly."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from arq.connections import ArqRedis
import pytest
import time_machine

from app.constants.todos import (
    EXECUTE_TRACKED_TODO_TASK,
    EXPIRE_TRIGGER_SUBSCRIPTION_TASK,
    SUBSCRIPTION_EXPIRED_TRIGGER,
    TRIGGER_EXPIRY_SWEEP_LIMIT,
)
from app.models.todo_models import TodoDocument
from app.models.trigger_subscription_models import (
    ConditionOperator,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)
from app.services.triggers.subscription_lifetime import schedule_expiry
from app.workers.tasks.trigger_expiry_tasks import (
    expire_trigger_subscription,
    safety_net_expire_trigger_subscriptions,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.todos import TodosTriggerExpired
from shared.py.analytics.context import current_analytics_context

pytestmark = pytest.mark.unit

_TASK = "app.workers.tasks.trigger_expiry_tasks"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
TODO_ID = "d7071d09ca908f903e13d1b4"
# Relative, not a fixed date: a pinned deadline silently becomes the past.
DEADLINE = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0)
AFTER_DEADLINE = DEADLINE + timedelta(minutes=1)


def _watch(**overrides: object) -> TriggerSubscription:
    return TriggerSubscription.model_validate(
        {
            "id": "sub-1",
            "trigger_name": "gmail_new_message",
            "action": SubscriptionAction.EXECUTE,
            "resolution": SubscriptionResolution.ACCOUNT,
            "conditions": [
                SubscriptionCondition(
                    field_name="sender", operator=ConditionOperator.CONTAINS, value="acme.com"
                )
            ],
            "max_fires": 1,
            "expires_at": DEADLINE,
            **overrides,
        }
    )


def _todo(*watches: TriggerSubscription, **overrides: object) -> TodoDocument:
    return TodoDocument.model_validate(
        {
            "id": TODO_ID,
            "user_id": USER_ID,
            "title": "Finish the Dune setup",
            "trigger_subscriptions": list(watches),
            **overrides,
        }
        | ({"completed_at": datetime.now(UTC)} if overrides.get("completed") else {})
    )


@pytest.fixture
def seams(arq_queue: ArqRedis) -> Iterator[SimpleNamespace]:
    """Patch the todo read, the delete and the capture; the decision and the queue stay real."""
    attributed: list[Trigger] = []
    with (
        time_machine.travel(AFTER_DEADLINE, tick=False),
        patch(f"{_TASK}.todo_repository") as repo,
        patch(f"{_TASK}.unregister_subscription", new_callable=AsyncMock) as unregister,
        patch(f"{_TASK}.capture") as capture,
    ):
        capture.side_effect = lambda *_: attributed.append(
            current_analytics_context().attribution.trigger
        )
        repo.get_by_id = AsyncMock(return_value=None)
        yield SimpleNamespace(
            repo=repo,
            unregister=unregister,
            capture=capture,
            queue=arq_queue,
            attributed=attributed,
        )


async def _expire() -> str:
    return await expire_trigger_subscription({}, TODO_ID, "sub-1")


class TestAWatchThatNeverFired:
    async def test_the_todo_wakes_with_the_expired_watch_then_the_watch_is_deleted(
        self, seams
    ) -> None:
        seams.repo.get_by_id.return_value = _todo(_watch())

        assert await _expire() == "woke:sub-1"

        seams.repo.get_by_id.assert_awaited_once_with(TODO_ID)
        (job,) = await seams.queue.queued_jobs()
        assert job.function == EXECUTE_TRACKED_TODO_TASK
        assert job.job_id == "trigger_expiry_run:sub-1"
        todo_id, origin = job.args
        assert todo_id == TODO_ID
        assert origin.trigger_name == SUBSCRIPTION_EXPIRED_TRIGGER
        assert origin.subscription_id == "sub-1"
        assert origin.payload == {
            "trigger_name": "gmail_new_message",
            "conditions": "sender contains acme.com",
            "expired_at": DEADLINE.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        seams.unregister.assert_awaited_once_with(
            TODO_ID, USER_ID, "sub-1", reason="its deadline passed"
        )
        seams.capture.assert_called_once_with(
            UserId(USER_ID), TodosTriggerExpired(fired=False, fire_count=0, max_fires=1)
        )

    async def test_a_paused_watch_that_never_fired_wakes_its_todo_too(self, seams) -> None:
        seams.repo.get_by_id.return_value = _todo(_watch(status=TriggerSubscriptionStatus.PAUSED))

        assert await _expire() == "woke:sub-1"
        assert len(await seams.queue.queued_jobs()) == 1

    async def test_a_retry_after_a_failed_delete_queues_no_second_wake(self, seams) -> None:
        seams.repo.get_by_id.return_value = _todo(_watch())
        seams.unregister.side_effect = [RuntimeError("database down"), None]

        with pytest.raises(RuntimeError):
            await _expire()
        await _expire()

        assert len(await seams.queue.queued_jobs()) == 1
        assert seams.unregister.await_count == 2

    async def test_a_wake_that_cannot_be_queued_leaves_the_watch_in_place(self, seams) -> None:
        seams.repo.get_by_id.return_value = _todo(_watch())

        with (
            patch(f"{_TASK}.enqueue_worker_job", AsyncMock(side_effect=ConnectionError("redis"))),
            pytest.raises(ConnectionError),
        ):
            await _expire()

        seams.unregister.assert_not_awaited()
        seams.capture.assert_not_called()

    async def test_a_watch_another_path_already_removed_is_not_counted_again(self, seams) -> None:
        seams.repo.get_by_id.return_value = _todo(_watch())
        seams.unregister.return_value = None

        assert await _expire() == "woke:sub-1"

        seams.capture.assert_not_called()

    async def test_it_counts_as_scheduled_work(self, seams) -> None:
        seams.repo.get_by_id.return_value = _todo(_watch())

        await _expire()

        assert seams.attributed == [Trigger.SCHEDULE]


class TestAWatchThatFired:
    @pytest.mark.parametrize(
        ("max_fires", "fire_count"),
        [(None, 1), (None, 7), (3, 2)],
        ids=["uncapped-once", "uncapped-often", "below-its-cap"],
    )
    async def test_it_ends_quietly_without_a_run(
        self, seams, max_fires: int | None, fire_count: int
    ) -> None:
        seams.repo.get_by_id.return_value = _todo(
            _watch(max_fires=max_fires, fire_count=fire_count)
        )

        assert await _expire() == "ended:sub-1"

        assert await seams.queue.queued_jobs() == []
        seams.unregister.assert_awaited_once_with(
            TODO_ID, USER_ID, "sub-1", reason="its deadline passed"
        )
        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosTriggerExpired(fired=True, fire_count=fire_count, max_fires=max_fires),
        )


class TestAStaleExpiryDoesNothing:
    @pytest.mark.parametrize(
        "todo",
        [
            None,
            _todo(_watch(), completed=True),
            _todo(_watch(id="sub-other")),
            _todo(_watch(expires_at=DEADLINE + timedelta(hours=1))),
            _todo(_watch(expires_at=None)),
        ],
        ids=["todo-deleted", "todo-completed", "watch-gone", "deadline-moved", "deadline-removed"],
    )
    async def test_it_leaves_everything_as_it_was(self, seams, todo: TodoDocument | None) -> None:
        seams.repo.get_by_id.return_value = todo

        assert await _expire() == "stale:sub-1"

        assert await seams.queue.queued_jobs() == []
        seams.unregister.assert_not_awaited()
        seams.capture.assert_not_called()


class TestScheduleExpiry:
    @pytest.fixture(autouse=True)
    def before_the_deadline(self) -> Iterator[None]:
        """Arm each watch an hour before its deadline, whatever today's date is."""
        with time_machine.travel(DEADLINE - timedelta(hours=1), tick=False):
            yield

    async def test_the_job_is_armed_for_the_deadline_under_its_own_id(self, arq_queue) -> None:
        assert await schedule_expiry(TODO_ID, _watch()) is True

        (job,) = await arq_queue.queued_jobs()
        assert job.function == EXPIRE_TRIGGER_SUBSCRIPTION_TASK
        assert job.job_id == "trigger_expiry:sub-1"
        assert job.args == (TODO_ID, "sub-1")
        assert job.score == int(DEADLINE.timestamp() * 1000)

    async def test_a_watch_with_no_deadline_arms_nothing(self, arq_queue) -> None:
        assert await schedule_expiry(TODO_ID, _watch(expires_at=None)) is False

        assert await arq_queue.queued_jobs() == []

    @pytest.mark.regression
    async def test_a_watch_whose_deadline_passed_days_ago_is_still_armed(self, arq_queue) -> None:
        """Regression: a lost expiry re-armed a day late made Redis refuse the job."""
        with time_machine.travel(DEADLINE + timedelta(days=2), tick=False):
            assert await schedule_expiry(TODO_ID, _watch()) is True

            (job,) = await arq_queue.queued_jobs()
            assert job.score == int(DEADLINE.timestamp() * 1000)

    async def test_a_second_arm_of_one_watch_queues_no_second_job(self, arq_queue) -> None:
        await schedule_expiry(TODO_ID, _watch())

        assert await schedule_expiry(TODO_ID, _watch()) is False
        assert len(await arq_queue.queued_jobs()) == 1


class TestTheSafetyNet:
    @pytest.fixture
    def repo(self, arq_queue: ArqRedis) -> Iterator[AsyncMock]:
        with (
            time_machine.travel(DEADLINE + timedelta(hours=1), tick=False),
            patch(f"{_TASK}.todo_repository") as repo,
        ):
            repo.list_with_expired_subscriptions = AsyncMock(return_value=[])
            yield repo

    async def test_it_re_arms_a_lost_expiry_and_only_the_watches_past_their_grace(
        self, repo, arq_queue
    ) -> None:
        repo.list_with_expired_subscriptions.return_value = [
            _todo(
                _watch(),
                _watch(id="sub-2"),
                _watch(id="sub-recent", expires_at=DEADLINE + timedelta(minutes=58)),
                _watch(id="sub-open", expires_at=None),
            )
        ]

        assert await safety_net_expire_trigger_subscriptions({}) == "armed:2"

        jobs = await arq_queue.queued_jobs()
        assert sorted((job.job_id, job.args) for job in jobs) == [
            ("trigger_expiry:sub-1", (TODO_ID, "sub-1")),
            ("trigger_expiry:sub-2", (TODO_ID, "sub-2")),
        ]
        repo.list_with_expired_subscriptions.assert_awaited_once_with(
            before=DEADLINE + timedelta(minutes=55), limit=TRIGGER_EXPIRY_SWEEP_LIMIT
        )

    async def test_an_expiry_still_queued_is_not_armed_twice(self, repo, arq_queue) -> None:
        await schedule_expiry(TODO_ID, _watch())
        repo.list_with_expired_subscriptions.return_value = [_todo(_watch())]

        assert await safety_net_expire_trigger_subscriptions({}) == "armed:0"
        assert len(await arq_queue.queued_jobs()) == 1
