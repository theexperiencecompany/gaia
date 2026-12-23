"""Fanning a fired trigger out to subscribed todos.

The account-level case is the one that matters most: Gmail registers no Composio
instance, so a webhook arrives with a user id and no trigger id. Resolving on
trigger ids alone finds nothing there — and that is the entire reply-watching
flow, failing silently.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from redis.exceptions import RedisError
import respx
import time_machine

from app.constants.notifications import LinkPurpose, NotificationKind
from app.constants.todos import TodoActivityEvent, TodoCompleter
from app.constants.trigger_gates import GateAuthor
from app.db.repositories.errors import RepositoryError
from app.models.notification.details_models import TodoTriggerFiredNotification
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.tell_models import TellLink, WatchFired
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument
from app.models.trigger_gate_models import AuthoredGate
from app.models.trigger_subscription_models import (
    ConditionMatch,
    ConditionOperator,
    RepeatCooldown,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TodoWatch,
    TriggerOrigin,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)
from app.services.triggers.subscription_dispatch import (
    dispatch_to_subscribed_todos,
    dispatch_to_todo,
    fire_subscription,
)
from app.services.triggers.todo_trigger_window import TODO_TRIGGER_WINDOW_CLAIMED
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.todos import TodosTriggerFired
from shared.py.analytics.context import (
    AnalyticsContext,
    current_analytics_context,
    worker_context,
)
from tests.helpers import captured_wide_event, last_await, trigger_gate_seams

_DISPATCH = "app.services.triggers.subscription_dispatch"

pytestmark = pytest.mark.unit

_MOD = "app.services.triggers.subscription_dispatch"
_LIFETIME = "app.services.triggers.subscription_lifetime"
_EXPIRY = "app.services.todos.thread_expiry"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
TODO_ID = "d7071d09ca908f903e13d1b4"
GMAIL = "gmail_new_message"
SLACK = "slack_new_message"


#: A Composio event whose datetime only serializes through str, and its canonical (key-sorted) JSON.
EVENT: dict[str, object] = {
    "id": "msg-1",
    "at": datetime(2026, 11, 14, 9, 0, tzinfo=UTC),
    "from": "a@x.io",
}
EVENT_NOTIFICATION_ID = notification_id(
    USER_ID,
    "todo_trigger",
    "sub-1",
    hashlib.sha256(
        b'{"at": "2026-11-14 09:00:00+00:00", "from": "a@x.io", "id": "msg-1"}'
    ).hexdigest(),
)


def _subscription(**overrides: object) -> TriggerSubscription:
    return TriggerSubscription.model_validate(
        {
            "trigger_name": GMAIL,
            "action": SubscriptionAction.EXECUTE,
            "resolution": SubscriptionResolution.ACCOUNT,
            **overrides,
        }
    )


def _todo(**overrides: object) -> TodoDocument:
    return TodoDocument.model_validate(
        {
            "id": TODO_ID,
            "user_id": USER_ID,
            "title": "Chase Acme",
            "trigger_subscriptions": [_subscription()],
            **overrides,
        }
    )


def _watches_of(
    subscribers: list[TodoDocument],
    trigger_name: str,
    *,
    user_id: str | None,
    composio_trigger_id: str | None,
) -> list[TodoWatch]:
    """Look up watches the way the repository does, over an in-memory todo list."""
    return [
        TodoWatch(todo.id, subscription)
        for todo in subscribers
        if not todo.completed
        for subscription in todo.trigger_subscriptions
        if subscription.trigger_name == trigger_name
        and subscription.status is TriggerSubscriptionStatus.ACTIVE
        and (
            todo.user_id == user_id
            or (
                composio_trigger_id is not None
                and composio_trigger_id in subscription.composio_trigger_ids
            )
        )
    ]


@pytest.fixture
def deps():
    """Patch the seams dispatch writes through; condition matching stays real."""
    subscribers: list[TodoDocument] = []
    with (
        patch(f"{_MOD}.todo_repository") as repo,
        patch(f"{_LIFETIME}.todo_repository", repo),
        patch(f"{_EXPIRY}.todo_repository", repo),
        patch(f"{_MOD}.unregister_subscription", new_callable=AsyncMock) as unregister,
        patch(f"{_MOD}.redis_cache") as redis,
        patch(f"{_MOD}.enqueue_worker_job", new_callable=AsyncMock) as enqueue,
        patch(f"{_MOD}.RedisPoolManager.get_pool", new_callable=AsyncMock) as get_pool,
        patch(f"{_MOD}.tell_user", new_callable=AsyncMock) as notify,
        patch(f"{_MOD}.complete_tracked_todo", new_callable=AsyncMock) as done,
        patch(f"{_MOD}.capture") as capture,
        patch(f"{_MOD}.record_todo_activity", new_callable=AsyncMock) as activity,
        patch(f"{_EXPIRY}.record_todo_activity", activity),
        patch(f"{_MOD}.buffer_todo_trigger_event", new_callable=AsyncMock) as hold,
        patch(f"{_MOD}.buffer_todo_trigger_event_until", new_callable=AsyncMock) as hold_until,
    ):
        repo.find_active_watches = AsyncMock(
            side_effect=lambda *args, **kwargs: _watches_of(subscribers, *args, **kwargs)
        )
        repo.find_open_by_ids = AsyncMock(
            side_effect=lambda ids: [t for t in subscribers if t.id in ids and not t.completed]
        )
        repo.update = AsyncMock(return_value=None)
        repo.claim_subscription_fire = AsyncMock(return_value=1)
        repo.release_subscription_fire = AsyncMock(return_value=True)
        repo.note_watch_event = AsyncMock()
        repo.claim_subscription_repeat = AsyncMock(return_value=True)
        repo.release_subscription_repeat = AsyncMock(return_value=True)
        redis.redis = MagicMock(set=AsyncMock(return_value=True))
        hold.return_value = True
        hold_until.return_value = True
        yield SimpleNamespace(
            subscribers=subscribers,
            hold_until=hold_until,
            repo=repo,
            redis=redis,
            enqueue=enqueue,
            notify=notify,
            complete=done,
            capture=capture,
            pool=get_pool.return_value,
            activity=activity,
            hold=hold,
            unregister=unregister,
        )


class TestResolution:
    async def test_account_level_event_resolves_by_user_and_trigger(self, deps) -> None:
        # No trigger id on the wire — the whole Gmail case.
        deps.subscribers[:] = [_todo()]

        fired = await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-1"})

        assert fired == 1
        deps.repo.find_active_watches.assert_awaited_once_with(
            GMAIL, user_id=USER_ID, composio_trigger_id=None
        )

    async def test_per_resource_event_resolves_by_trigger_id_without_a_user(self, deps) -> None:
        # Poll webhooks frequently arrive with no user id; gating on one drops them.
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(
                        trigger_name=SLACK,
                        resolution=SubscriptionResolution.TRIGGER_ID,
                        composio_trigger_ids=["ti_1"],
                    )
                ]
            )
        ]

        fired = await dispatch_to_subscribed_todos(SLACK, "ti_1", None, {"channel": "C1"})

        assert fired == 1
        # The instance id on the wire is the lookup key; passing anything else
        # (e.g. None) finds nothing for a per-resource trigger.
        deps.repo.find_active_watches.assert_awaited_once_with(
            SLACK, user_id=None, composio_trigger_id="ti_1"
        )

    async def test_an_event_no_watch_matches_loads_no_todo(self, deps) -> None:
        # 99.8% of Gmail events match no watch; loading each watching todo whole was half the DB's time.
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(
                        conditions=[
                            SubscriptionCondition(
                                field_name="thread_id",
                                operator=ConditionOperator.EQUALS,
                                value="t-1",
                            )
                        ]
                    )
                ]
            )
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-2"}) == 0
        deps.repo.find_open_by_ids.assert_not_awaited()

    async def test_a_watch_that_cannot_be_evaluated_does_not_stop_the_others(self, deps) -> None:
        poisoned = _subscription(
            conditions=[
                SubscriptionCondition(
                    field_name="thread_id", operator=ConditionOperator.EQUALS, value="t-1"
                )
            ]
        )
        healthy = _subscription()
        deps.subscribers[:] = [
            _todo(id="a" * 24, trigger_subscriptions=[poisoned]),
            _todo(id="b" * 24, trigger_subscriptions=[healthy]),
        ]

        with patch(
            f"{_MOD}.conditions_match", side_effect=[OverflowError("too large"), True, True]
        ):
            fired = await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-1"})

        assert fired == 1
        deps.repo.find_open_by_ids.assert_awaited_once_with(["b" * 24])

    async def test_only_the_todos_a_watch_matches_are_loaded(self, deps) -> None:
        watching = _subscription(
            conditions=[
                SubscriptionCondition(
                    field_name="thread_id", operator=ConditionOperator.EQUALS, value="t-1"
                )
            ]
        )
        other = _subscription(
            conditions=[
                SubscriptionCondition(
                    field_name="thread_id", operator=ConditionOperator.EQUALS, value="t-9"
                )
            ]
        )
        deps.subscribers[:] = [
            _todo(id="a" * 24, trigger_subscriptions=[watching]),
            _todo(id="b" * 24, trigger_subscriptions=[other]),
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-1"}) == 1
        deps.repo.find_open_by_ids.assert_awaited_once_with(["a" * 24])

    async def test_a_matching_event_is_noted_on_the_watching_subscription(self, deps) -> None:
        subscription = _subscription()
        deps.subscribers[:] = [_todo(trigger_subscriptions=[subscription])]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-1"})

        deps.repo.note_watch_event.assert_awaited_once_with(TODO_ID, subscription.id)

    async def test_a_resource_scoped_sub_ignores_another_instances_event(self, deps) -> None:
        # Two repo-scoped subs share a trigger name but watch different Composio
        # instances. The account lookup returns both; an event from instance ti_A
        # must NOT fire the sub that only watches ti_B.
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(
                        trigger_name=SLACK,
                        resolution=SubscriptionResolution.TRIGGER_ID,
                        composio_trigger_ids=["ti_B"],
                    )
                ]
            )
        ]

        assert await dispatch_to_subscribed_todos(SLACK, "ti_A", USER_ID, {}) == 0
        deps.enqueue.assert_not_awaited()

    async def test_a_resource_scoped_sub_fires_on_its_own_instances_event(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(
                        trigger_name=SLACK,
                        resolution=SubscriptionResolution.TRIGGER_ID,
                        composio_trigger_ids=["ti_B"],
                    )
                ]
            )
        ]

        assert await dispatch_to_subscribed_todos(SLACK, "ti_B", USER_ID, {}) == 1

    async def test_one_failing_subscription_does_not_strand_the_rest(self, deps) -> None:
        # A failure on one todo must not skip the rest of the fan-out, and must surface as a wide-event
        # error carrying which todo, which subscription, which trigger, and the failure itself.
        deps.notify.side_effect = [RuntimeError("notify boom"), None]
        sub_a = _subscription(action=SubscriptionAction.NOTIFY)
        todo_a = _todo(id="58afedd7697690e5ee20c00c", trigger_subscriptions=[sub_a])
        todo_b = _todo(
            id="3dc5a52edb221d081629862d",
            trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY)],
        )
        deps.subscribers[:] = [todo_a, todo_b]

        async with captured_wide_event() as event:
            fired = await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert fired == 1  # 3dc5a52edb221d081629862d still fired despite todo-a raising
        assert deps.notify.await_count == 2
        (error,) = event["errors"]
        assert error["msg"] == "todo_subscription.fire_failed"
        assert error["todo_id"] == "58afedd7697690e5ee20c00c"
        assert error["subscription_id"] == sub_a.id
        assert error["trigger_name"] == GMAIL
        assert error["error"] == "notify boom"
        assert error["error_type"] == "RuntimeError"

    async def test_the_fire_failure_is_logged_with_a_traceback(self, deps) -> None:
        # exc_info is popped before the wide event's errors[] entry is built, so it can't be asserted through
        # captured_wide_event; assert it reaches the logger as True instead, or the stack trace is lost.
        deps.notify.side_effect = RuntimeError("notify boom")
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY)])
        ]

        with patch(f"{_MOD}.log") as log:
            await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        log.error.assert_called_once()
        assert log.error.call_args.kwargs["exc_info"] is True

    async def test_a_todo_found_by_both_strategies_fires_once(self, deps) -> None:
        todo = _todo()
        deps.subscribers[:] = [todo]
        deps.subscribers[:] = [todo]

        fired = await dispatch_to_subscribed_todos(GMAIL, "ti_1", USER_ID, {"thread_id": "t-1"})

        assert fired == 1

    async def test_a_duplicate_from_one_strategy_does_not_drop_later_todos(self, deps) -> None:
        # The dedupe must SKIP the repeat and keep scanning — stopping at the
        # first duplicate would silently drop every todo behind it.
        todo_a = _todo(
            id="58afedd7697690e5ee20c00c",
            trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY)],
        )
        todo_b = _todo(
            id="3dc5a52edb221d081629862d",
            trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY)],
        )
        deps.subscribers[:] = [todo_a]
        deps.subscribers[:] = [todo_a, todo_b]

        # Combined order is [a, a, b]: the second `a` is the duplicate to skip.
        assert await dispatch_to_subscribed_todos(GMAIL, "ti_1", USER_ID, {}) == 2
        assert deps.notify.await_count == 2

    async def test_two_subscriptions_on_one_todo_each_fire_and_stamp_the_counts(self, deps) -> None:
        # Two firing subscriptions on one todo: `fired` must accumulate to 2, and
        # the wide event must carry two watches, one matched todo and two actions.
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(action=SubscriptionAction.NOTIFY),
                    _subscription(action=SubscriptionAction.NOTIFY),
                ]
            )
        ]

        async with captured_wide_event() as event:
            fired = await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert fired == 2
        assert event["trigger"] == {
            "todo_watches": 2,
            "todos_matched": 1,
            "todo_actions_fired": 2,
        }
        assert deps.notify.await_count == 2

    async def test_no_subscribers_is_a_clean_zero(self, deps) -> None:
        assert await dispatch_to_subscribed_todos(GMAIL, "ti_1", USER_ID, {}) == 0
        deps.enqueue.assert_not_awaited()


class TestGating:
    async def test_a_subscription_for_another_trigger_does_not_fire(self, deps) -> None:
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(trigger_name=SLACK)])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 0

    async def test_a_paused_subscription_does_not_fire(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(status=TriggerSubscriptionStatus.PAUSED)])
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 0

    @pytest.mark.parametrize(
        ("event_account", "fired"),
        [("acct_work", 1), ("acct_home", 0), (None, 0)],
        ids=["its_account", "another_account", "no_account"],
    )
    async def test_a_watch_on_one_account_fires_only_for_that_accounts_events(
        self, deps, event_account: str | None, fired: int
    ) -> None:
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(action=SubscriptionAction.NOTIFY, account_id="acct_work")
                ]
            )
        ]
        payload: dict[str, object] = {"gaia_account_id": event_account} if event_account else {}

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, payload) == fired

    async def test_a_watch_on_every_account_fires_for_any_of_them(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY)])
        ]

        payload: dict[str, object] = {"gaia_account_id": "acct_home"}
        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, payload) == 1

    async def test_failing_conditions_do_not_fire(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(
                        conditions=[
                            SubscriptionCondition(
                                field_name="thread_id",
                                operator=ConditionOperator.EQUALS,
                                value="t-1",
                            )
                        ]
                    )
                ]
            )
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-2"}) == 0

    async def test_match_any_fires_when_one_condition_holds_against_the_payload(self, deps) -> None:
        # Pins that conditions_match receives the real payload AND the match mode:
        # under ANY the matching thread_id fires it; under ALL (or a dropped
        # match arg) the failing sender would veto it.
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(
                        action=SubscriptionAction.NOTIFY,
                        match=ConditionMatch.ANY,
                        conditions=[
                            SubscriptionCondition(
                                field_name="thread_id",
                                operator=ConditionOperator.EQUALS,
                                value="t-1",
                            ),
                            SubscriptionCondition(
                                field_name="sender",
                                operator=ConditionOperator.EQUALS,
                                value="never@example.com",
                            ),
                        ],
                    )
                ]
            )
        ]

        fired = await dispatch_to_subscribed_todos(
            GMAIL, None, USER_ID, {"thread_id": "t-1", "sender": "real@acme.com"}
        )
        assert fired == 1

    async def test_a_held_cooldown_suppresses_the_repeat(self, deps) -> None:
        deps.redis.redis.set = AsyncMock(return_value=None)  # NX lost the race
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY)])
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 0
        deps.notify.assert_not_awaited()

    async def test_a_held_trigger_window_holds_the_repeat_for_the_next_run(self, deps) -> None:
        """A second reply inside the window used to be dropped; it must ride the todo's next run."""
        deps.redis.redis.set = AsyncMock(return_value=None)  # the window is already open
        sub = _subscription()
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]
        payload: dict[str, object] = {"thread_id": "t-1", "message_id": "m-2"}

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, payload) == 1

        deps.hold.assert_awaited_once_with(
            TODO_ID, TriggerOrigin(subscription_id=sub.id, trigger_name=GMAIL, payload=payload)
        )
        deps.enqueue.assert_not_awaited()
        detail = deps.activity.await_args.args[3]
        assert detail == {"trigger": GMAIL, "action": "execute", "held": "next_run"}

    async def test_a_repeat_that_cannot_be_held_runs_now_rather_than_vanish(self, deps) -> None:
        deps.redis.redis.set = AsyncMock(return_value=None)
        deps.hold.return_value = False
        deps.subscribers[:] = [_todo()]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 1
        assert deps.enqueue.await_args.args[1:3] == ("execute_tracked_todo", TODO_ID)

    async def test_execute_claims_the_todos_trigger_window(self, deps) -> None:
        # One window per todo, so its subscriptions share one run per window.
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(cooldown_seconds=300),
                    _subscription(trigger_name=SLACK, cooldown_seconds=900),
                ]
            )
        ]
        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        call = deps.redis.redis.set.await_args
        assert call.args[0] == f"todo_trigger_window:{TODO_ID}"
        # A claim, not an end: only the run, once it starts, says when its window ends.
        assert call.args[1] == TODO_TRIGGER_WINDOW_CLAIMED
        assert call.kwargs["nx"] is True
        assert call.kwargs["ex"] == 900
        deps.hold.assert_not_awaited()

    async def test_the_cooldown_is_claimed_with_set_if_absent(self, deps) -> None:
        # Read-then-write would let two events in the same second both through.
        sub = _subscription(action=SubscriptionAction.NOTIFY, cooldown_seconds=900)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        call = deps.redis.redis.set.await_args
        assert call.args[0] == f"todo_subscription_cooldown:{sub.id}"
        assert call.args[1] == "1"
        assert call.kwargs["nx"] is True
        assert call.kwargs["ex"] == 900

    async def test_a_zero_cooldown_never_touches_redis(self, deps) -> None:
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(cooldown_seconds=0)])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 1
        deps.redis.redis.set.assert_not_awaited()

    async def test_a_positive_cooldown_does_claim_the_slot(self, deps) -> None:
        # The guard is `<= 0`: a one-second cooldown must still reach Redis, or a
        # duplicate in that second is never suppressed.
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(cooldown_seconds=1)])]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})
        assert deps.redis.redis.set.await_args.kwargs["ex"] == 1

    @pytest.mark.parametrize("action", [SubscriptionAction.EXECUTE, SubscriptionAction.NOTIFY])
    async def test_redis_down_fires_and_records_the_warning(
        self, deps, action: SubscriptionAction
    ) -> None:
        # A duplicate action is recoverable; a missed reply-watch is the failure
        # this whole feature exists to prevent — but the degradation must be
        # visible on the wide event, not silent.
        deps.redis.redis = None
        sub = _subscription(action=action)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        async with captured_wide_event() as event:
            fired = await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert fired == 1
        (warning,) = event["warnings"]
        assert warning["msg"] == "todo_subscription.cooldown_unavailable"
        assert warning["subscription_id"] == sub.id

    @pytest.mark.parametrize("action", [SubscriptionAction.EXECUTE, SubscriptionAction.NOTIFY])
    async def test_a_redis_error_fires_and_records_the_error(
        self, deps, action: SubscriptionAction
    ) -> None:
        # The set can raise mid-flight (connection dropped); the same fire-rather-
        # than-suppress rule holds, and the error surfaces on the wide event.
        deps.redis.redis.set = AsyncMock(side_effect=RedisError("connection reset"))
        sub = _subscription(action=action)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        async with captured_wide_event() as event:
            fired = await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert fired == 1
        (warning,) = event["warnings"]
        assert warning["msg"] == "todo_subscription.cooldown_unavailable"
        assert warning["subscription_id"] == sub.id
        assert warning["error"] == "connection reset"
        assert warning["error_type"] == "RedisError"


class TestRepeatCooldown:
    """A watch's repeat cooldown drops a second event about one subject, whatever else differs."""

    _REPEAT = RepeatCooldown(key_fields=["integration_id", "account_label"], seconds=432_000)
    _NOW = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)

    @staticmethod
    def _subjects(deps: SimpleNamespace) -> list[str]:
        return [
            call.kwargs["subject"] for call in deps.repo.claim_subscription_repeat.await_args_list
        ]

    async def test_a_subject_already_fired_within_the_cooldown_is_dropped(self, deps) -> None:
        deps.repo.claim_subscription_repeat.return_value = False
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(repeat_cooldown=self._REPEAT)])
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 0
        deps.enqueue.assert_not_awaited()
        deps.hold.assert_not_awaited()

    async def test_the_subject_is_claimed_on_the_watch_for_the_cooldown(self, deps) -> None:
        sub = _subscription(repeat_cooldown=self._REPEAT)
        todo = _todo(trigger_subscriptions=[sub])
        deps.subscribers[:] = [todo]

        with time_machine.travel(self._NOW, tick=False):
            await dispatch_to_subscribed_todos(
                GMAIL, None, USER_ID, {"integration_id": "splitwise", "account_label": "ada"}
            )

        call = deps.repo.claim_subscription_repeat.await_args
        assert call.args == (todo.id,)
        assert {k: v for k, v in call.kwargs.items() if k != "subject"} == {
            "user_id": USER_ID,
            "subscription_id": sub.id,
            "now": self._NOW,
            "holds_off": timedelta(seconds=432_000),
        }

    async def test_a_failed_claim_fires_nothing(self, deps) -> None:
        deps.repo.claim_subscription_repeat.side_effect = RepositoryError("mongo down")
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(repeat_cooldown=self._REPEAT)])
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 0
        deps.enqueue.assert_not_awaited()
        deps.hold.assert_not_awaited()

    async def test_events_share_a_subject_only_when_their_key_fields_match(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(repeat_cooldown=self._REPEAT)])
        ]
        payloads: list[dict[str, object]] = [
            {"integration_id": "splitwise", "account_label": "ada", "reconnected": False},
            {"integration_id": "splitwise", "account_label": "ada", "reconnected": True},
            {"integration_id": "splitwise", "account_label": "bob"},
            {"integration_id": "todoist", "account_label": "ada"},
        ]
        for payload in payloads:
            await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, payload)

        first, same_subject, other_account, other_app = self._subjects(deps)
        assert first == same_subject
        assert len({first, other_account, other_app}) == 3

    async def test_a_watch_without_one_claims_no_repeat_slot(self, deps) -> None:
        deps.subscribers[:] = [_todo()]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 1
        deps.repo.claim_subscription_repeat.assert_not_awaited()


_REPEAT_SLOT = RepeatCooldown(key_fields=["integration_id", "account_label"], seconds=432_000)
_REPEAT_SUBJECT: dict[str, object] = {"integration_id": "splitwise", "account_label": "ada"}


class TestRepeatClaimReleasedWhenNothingRan:
    """A subject's slot is held only when its event actually ran; a suppressed one frees it again."""

    @staticmethod
    def _one_watch(deps: SimpleNamespace, **subscription: object) -> TriggerSubscription:
        sub = _subscription(repeat_cooldown=_REPEAT_SLOT, **subscription)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]
        return sub

    @staticmethod
    def _assert_gave_back_the_slot(deps: SimpleNamespace, watch: TriggerSubscription) -> None:
        claim = deps.repo.claim_subscription_repeat.await_args
        release = deps.repo.release_subscription_repeat.await_args
        assert release.args == (TODO_ID,)
        # The exact slot: releasing under another user or watch would leave this one held.
        assert release.kwargs == {
            "user_id": USER_ID,
            "subscription_id": watch.id,
            "subject": claim.kwargs["subject"],
            "claimed_at": claim.kwargs["now"],
        }

    async def test_the_slot_is_given_back_when_the_cooldown_suppresses_the_action(
        self, deps
    ) -> None:
        watch = self._one_watch(deps, action=SubscriptionAction.NOTIFY, cooldown_seconds=60)
        deps.redis.redis.set.return_value = None

        async with captured_wide_event() as event:
            assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT) == 0

        # A suppressed repeat is a normal outcome, not a failure: releasing it must not error.
        assert event.get("errors", []) == []
        self._assert_gave_back_the_slot(deps, watch)
        deps.notify.assert_not_awaited()

    async def test_the_slot_is_given_back_when_the_watch_has_no_fire_left(self, deps) -> None:
        watch = self._one_watch(deps, action=SubscriptionAction.NOTIFY, max_fires=1)
        deps.repo.claim_subscription_fire.return_value = None

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT) == 0

        self._assert_gave_back_the_slot(deps, watch)
        deps.notify.assert_not_awaited()

    async def test_the_slot_is_given_back_when_the_action_raises(self, deps) -> None:
        watch = self._one_watch(deps, action=SubscriptionAction.NOTIFY)

        with patch(f"{_MOD}.fire_subscription", AsyncMock(side_effect=RuntimeError("app down"))):
            assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT) == 0

        self._assert_gave_back_the_slot(deps, watch)

    async def test_the_slot_is_given_back_when_cancelled_before_the_run_is_accepted(
        self, deps
    ) -> None:
        """A worker deadline is not an Exception: without its own handler the claim strands."""
        watch = self._one_watch(deps, action=SubscriptionAction.NOTIFY)

        with patch(f"{_MOD}._coalesced_run", AsyncMock(side_effect=asyncio.CancelledError())):
            with pytest.raises(asyncio.CancelledError):
                await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT)
        await asyncio.sleep(0)

        self._assert_gave_back_the_slot(deps, watch)
        deps.notify.assert_not_awaited()

    async def test_the_slot_is_given_back_when_deciding_the_run_raises(self, deps) -> None:
        watch = self._one_watch(deps, action=SubscriptionAction.NOTIFY)

        with patch(f"{_MOD}._coalesced_run", AsyncMock(side_effect=RuntimeError("redis down"))):
            assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT) == 0

        self._assert_gave_back_the_slot(deps, watch)
        deps.notify.assert_not_awaited()

    async def test_the_slot_is_given_back_when_cancelled_inside_the_action(self, deps) -> None:
        watch = self._one_watch(deps, action=SubscriptionAction.NOTIFY)

        with patch(f"{_MOD}.fire_subscription", AsyncMock(side_effect=asyncio.CancelledError())):
            with pytest.raises(asyncio.CancelledError):
                await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT)
        await asyncio.sleep(0)

        self._assert_gave_back_the_slot(deps, watch)
        deps.notify.assert_not_awaited()

    async def test_the_slot_stays_when_cancellation_lands_after_the_event_is_buffered(
        self, deps
    ) -> None:
        """The buffer stored the event before the cancel: releasing would duplicate it on redelivery."""
        watch = self._one_watch(deps)
        deps.redis.redis.set.return_value = None
        origin = TriggerOrigin(
            subscription_id=watch.id, trigger_name=GMAIL, payload=_REPEAT_SUBJECT
        )

        with (
            patch(
                f"{_MOD}.buffer_todo_trigger_event",
                AsyncMock(side_effect=asyncio.CancelledError()),
            ),
            patch(f"{_MOD}.held_todo_trigger_events", AsyncMock(return_value=[origin])),
        ):
            with pytest.raises(asyncio.CancelledError):
                await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT)
        await asyncio.sleep(0)

        deps.repo.release_subscription_repeat.assert_not_awaited()

    async def test_the_slot_is_given_back_when_cancellation_precedes_buffering(self, deps) -> None:
        watch = self._one_watch(deps)
        deps.redis.redis.set.return_value = None

        other_origin = TriggerOrigin(
            subscription_id=watch.id,
            trigger_name=GMAIL,
            payload={"integration_id": "other", "account_label": "ada"},
        )
        with (
            patch(
                f"{_MOD}.buffer_todo_trigger_event",
                AsyncMock(side_effect=asyncio.CancelledError()),
            ) as buffer,
            patch(
                f"{_MOD}.held_todo_trigger_events", AsyncMock(return_value=[other_origin])
            ) as held,
        ):
            with pytest.raises(asyncio.CancelledError):
                await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT)
        await asyncio.sleep(0)

        assert last_await(buffer).args[0] == TODO_ID
        held.assert_awaited_once_with(TODO_ID)
        self._assert_gave_back_the_slot(deps, watch)

    async def test_a_fire_keeps_the_slot(self, deps) -> None:
        self._one_watch(deps, action=SubscriptionAction.NOTIFY)

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, _REPEAT_SUBJECT) == 1

        deps.repo.release_subscription_repeat.assert_not_awaited()
        deps.notify.assert_awaited_once()


class TestTheRepeatSubjectDigestsWhateverTheKeyFieldsHold:
    """A key field can hold a value JSON has no encoder for — a timestamp is the one that happens."""

    async def test_a_timestamp_in_a_key_field_still_takes_the_slot(self, deps) -> None:
        sub = _subscription(repeat_cooldown=_REPEAT_SLOT, action=SubscriptionAction.NOTIFY)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]
        when = datetime(2026, 1, 1, tzinfo=UTC)

        fired = await dispatch_to_subscribed_todos(
            GMAIL, None, USER_ID, {"integration_id": "splitwise", "account_label": when}
        )

        assert fired == 1
        assert (
            deps.repo.claim_subscription_repeat.await_args.kwargs["subject"]
            == hashlib.sha256(json.dumps(["splitwise", when], default=str).encode()).hexdigest()
        )


class TestActions:
    async def test_a_fire_is_on_the_todos_timeline(self, deps) -> None:
        sub = _subscription()
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        todo_id, user_id, event, detail = deps.activity.await_args.args
        assert (todo_id, user_id, event) == (TODO_ID, USER_ID, TodoActivityEvent.TRIGGER_FIRED)
        assert detail == {"trigger": GMAIL, "action": sub.action.value}

    async def test_a_fire_on_a_mail_thread_todo_moves_its_expiry_a_week_out(self, deps) -> None:
        """Founder rule (Dec 14): each new email on a thread moves the todo's close-by date a week out."""
        deps.subscribers[:] = [
            _todo(external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1"))
        ]
        now = datetime(2026, 12, 14, 9, tzinfo=UTC)

        with time_machine.travel(now, tick=False):
            await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-1"})

        update = deps.repo.update
        assert update.await_args.args == (TODO_ID,)
        assert update.await_args.kwargs["update"].expires_at == now + timedelta(days=7)
        assert deps.activity.await_args_list[-1].args[2:] == (
            TodoActivityEvent.EXPIRY_CHANGED,
            {
                "because": "new mail on the thread",
                "expires_at": (now + timedelta(days=7)).isoformat(),
            },
        )

    @pytest.mark.parametrize(
        "ref",
        [ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1"), None],
        ids=["another-thread", "no-thread"],
    )
    async def test_mail_on_another_thread_leaves_the_todos_week_alone(
        self, deps, ref: ExternalRef | None
    ) -> None:
        """#2286 review: an unconditioned Gmail watch matched every thread and moved this one's expiry."""
        deps.subscribers[:] = [_todo(external_ref=ref)]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-2"})

        deps.repo.update.assert_not_awaited()
        assert TodoActivityEvent.EXPIRY_CHANGED not in [
            c.args[2] for c in deps.activity.await_args_list
        ]

    async def test_an_action_that_fails_is_on_the_timeline_after_the_fire(self, deps) -> None:
        """Regression: a failed action left only "trigger_fired", reading as if it had run."""
        sub = _subscription(action=SubscriptionAction.NOTIFY)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]
        deps.notify.side_effect = RuntimeError("push service down")

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 0

        assert [c.args for c in deps.activity.await_args_list] == [
            (
                TODO_ID,
                USER_ID,
                TodoActivityEvent.TRIGGER_FIRED,
                {"trigger": GMAIL, "action": "notify"},
            ),
            (
                TODO_ID,
                USER_ID,
                TodoActivityEvent.TRIGGER_ACTION_FAILED,
                {"action": "notify", "error": "RuntimeError"},
            ),
        ]

    async def test_a_non_mail_event_on_a_mail_thread_todo_leaves_its_expiry_alone(
        self, deps
    ) -> None:
        """Regression: an integration_connected fire on a thread todo restarted its quiet week."""
        sub = _subscription(trigger_name="integration_connected", action=SubscriptionAction.NOTIFY)
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[sub],
                external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1"),
            )
        ]

        await dispatch_to_subscribed_todos("integration_connected", None, USER_ID, {})

        deps.repo.update.assert_not_awaited()

    async def test_an_expiry_push_that_fails_is_on_the_timeline_and_runs_no_action(
        self, deps
    ) -> None:
        """Regression: a failed expiry update left "trigger_fired" with no failure after it."""
        sub = _subscription(action=SubscriptionAction.NOTIFY)
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[sub],
                external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1"),
            )
        ]
        deps.repo.update.side_effect = RuntimeError("db hiccup")

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-1"}) == 0

        deps.notify.assert_not_awaited()
        assert deps.activity.await_args_list[-1].args[2] is TodoActivityEvent.TRIGGER_ACTION_FAILED

    async def test_the_fire_is_stamped_onto_the_wide_event(self, deps) -> None:
        # Every field the action is dispatched under must land on the event, so a
        # fired subscription is attributable after the fact.
        sub = _subscription(action=SubscriptionAction.EXECUTE)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        async with captured_wide_event() as event:
            await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert event["component"] == "trigger_subscription"
        assert event["operation"] == "fire"
        assert event["todo_id"] == TODO_ID
        assert event["subscription_id"] == sub.id
        assert event["trigger_name"] == GMAIL
        assert event["subscription_action"] == "execute"

    async def test_execute_enqueues_with_the_origin_and_payload(self, deps) -> None:
        deps.subscribers[:] = [_todo()]
        payload: dict[str, object] = {"thread_id": "t-1", "sender": "alice@acme.com"}

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, payload)

        args = deps.enqueue.await_args.args
        # arg[0] is the live pool, not None — enqueueing against None loses the job.
        assert args[0] is deps.pool
        assert args[1] == "execute_tracked_todo"
        assert args[2] == TODO_ID
        origin = args[3]
        assert isinstance(origin, TriggerOrigin)
        assert origin.trigger_name == GMAIL
        assert origin.payload == payload

    async def test_notify_tells_the_facts_with_a_deep_link_and_changes_nothing(self, deps) -> None:
        sub = _subscription(action=SubscriptionAction.NOTIFY)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        told = deps.notify.await_args.args[0]
        assert told.id == notification_id(
            USER_ID, "todo_trigger", sub.id, hashlib.sha256(b"{}").hexdigest()
        )
        assert told.user_id == USER_ID
        assert told.source == NotificationSourceEnum.TODO_TRIGGER
        assert told.type == NotificationType.INFO
        assert told.facts == (WatchFired(todo="Chase Acme"),)
        assert told.links == (
            TellLink(purpose=LinkPurpose.OPEN_TODO, url=f"/todos?todoId={TODO_ID}"),
        )
        assert told.details == TodoTriggerFiredNotification(
            kind=NotificationKind.TODO_TRIGGER_FIRED, todo_id=TODO_ID, subscription_id=sub.id
        )
        deps.enqueue.assert_not_awaited()
        deps.repo.update.assert_not_awaited()

    async def test_complete_goes_through_the_idempotent_completion_path(self, deps) -> None:
        # Not a direct repository write: completion also archives the canvas and
        # tears the subscriptions down, and skipping that leaks the trigger.
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(action=SubscriptionAction.COMPLETE)])
        ]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        deps.complete.assert_awaited_once()
        assert deps.complete.await_args.args[:2] == (TODO_ID, USER_ID)
        assert (
            deps.complete.await_args.kwargs["summary"] == f"Completed automatically: {GMAIL} fired."
        )
        assert deps.complete.await_args.kwargs["by"] is TodoCompleter.TRIGGER

    async def test_unblock_removes_only_the_blocking_labels(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(
                labels=["gaia-tracked", "waiting-for-reply", "work"],
                trigger_subscriptions=[_subscription(action=SubscriptionAction.UNBLOCK)],
            )
        ]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        call = deps.repo.update.await_args
        assert call.args[0] == TODO_ID
        assert call.kwargs["user_id"] == USER_ID
        assert call.kwargs["update"].labels == ["gaia-tracked", "work"]
        deps.notify.assert_not_awaited()

    async def test_unblock_with_no_blocking_label_degrades_to_notify(self, deps) -> None:
        # Silently doing nothing would look identical to the subscription never
        # having fired at all.
        deps.subscribers[:] = [
            _todo(
                labels=["gaia-tracked"],
                trigger_subscriptions=[
                    _subscription(id="sub-1", action=SubscriptionAction.UNBLOCK)
                ],
            )
        ]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, EVENT)

        deps.notify.assert_awaited_once()
        assert deps.notify.await_args.args[0].id == EVENT_NOTIFICATION_ID
        deps.repo.update.assert_not_awaited()

    async def test_a_redelivered_event_notifies_under_its_one_id_whatever_its_key_order(
        self, deps
    ) -> None:
        sub = _subscription(id="sub-1", action=SubscriptionAction.NOTIFY)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, EVENT)
        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(reversed(EVENT.items())))
        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {**EVENT, "id": "msg-2"})

        ids = [awaited.args[0].id for awaited in deps.notify.await_args_list]
        assert ids[:2] == [EVENT_NOTIFICATION_ID, EVENT_NOTIFICATION_ID]
        assert ids[2] not in (EVENT_NOTIFICATION_ID, None)


class TestLifetime:
    """A capped or deadlined watch: the claim counts each fire, and the last one deletes the watch."""

    async def test_a_spent_watch_does_nothing(self, deps) -> None:
        deps.repo.claim_subscription_fire.return_value = None
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(max_fires=1)])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 0
        deps.enqueue.assert_not_awaited()
        deps.capture.assert_not_called()
        deps.unregister.assert_not_awaited()

    async def test_the_claim_carries_the_watchs_cap_and_the_current_time(self, deps) -> None:
        sub = _subscription(max_fires=3)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        now = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
        with time_machine.travel(now, tick=False):
            await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        deps.repo.claim_subscription_fire.assert_awaited_once_with(
            TODO_ID, user_id=USER_ID, subscription_id=sub.id, max_fires=3, now=now
        )

    async def test_the_last_fire_runs_with_its_note_then_deletes_the_watch(self, deps) -> None:
        sub = _subscription(max_fires=2)
        deps.repo.claim_subscription_fire.return_value = 2
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"id": "m"}) == 1

        origin = deps.enqueue.await_args.args[3]
        assert origin.final_fire is True
        deps.unregister.assert_awaited_once_with(
            TODO_ID, USER_ID, sub.id, reason="its last fire was used"
        )
        assert deps.capture.call_args.args[1].final_fire is True

    async def test_a_fire_below_the_cap_keeps_the_watch(self, deps) -> None:
        deps.repo.claim_subscription_fire.return_value = 1
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(max_fires=2)])]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert deps.enqueue.await_args.args[3].final_fire is False
        deps.unregister.assert_not_awaited()
        assert deps.capture.call_args.args[1].final_fire is False

    async def test_a_watch_with_no_lifetime_fires_without_being_counted(self, deps) -> None:
        deps.subscribers[:] = [_todo()]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 1

        deps.repo.claim_subscription_fire.assert_not_awaited()
        assert deps.enqueue.await_args.args[3].final_fire is False
        deps.unregister.assert_not_awaited()

    async def test_a_last_fire_whose_action_fails_gives_its_fire_back(self, deps) -> None:
        sub = _subscription(action=SubscriptionAction.NOTIFY, max_fires=1)
        deps.notify.side_effect = RuntimeError("push down")

        with pytest.raises(RuntimeError):
            await fire_subscription(_todo(trigger_subscriptions=[sub]), sub, {})

        deps.repo.release_subscription_fire.assert_awaited_once_with(
            TODO_ID, user_id=USER_ID, subscription_id=sub.id
        )
        deps.unregister.assert_not_awaited()
        deps.capture.assert_not_called()

    async def test_a_failed_fire_of_an_uncounted_watch_releases_nothing(self, deps) -> None:
        sub = _subscription(action=SubscriptionAction.NOTIFY)
        deps.notify.side_effect = RuntimeError("push down")

        with pytest.raises(RuntimeError):
            await fire_subscription(_todo(trigger_subscriptions=[sub]), sub, {})

        deps.repo.release_subscription_fire.assert_not_awaited()

    @time_machine.travel(datetime(2026, 12, 2, 18, 0, tzinfo=UTC), tick=False)
    async def test_a_watch_past_its_deadline_is_left_to_the_expiry_job(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(expires_at=datetime(2026, 12, 2, 17, 59, tzinfo=UTC))
                ]
            )
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 0
        deps.repo.claim_subscription_fire.assert_not_awaited()
        deps.enqueue.assert_not_awaited()

    @time_machine.travel(datetime(2026, 12, 2, 18, 0, tzinfo=UTC), tick=False)
    async def test_a_watch_before_its_deadline_fires(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(expires_at=datetime(2026, 12, 2, 18, 1, tzinfo=UTC))
                ]
            )
        ]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {}) == 1

    async def test_a_fire_the_cooldown_suppresses_spends_no_count(self, deps) -> None:
        deps.redis.redis.set = AsyncMock(return_value=None)
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY, max_fires=3)]
            )
        ]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        deps.repo.claim_subscription_fire.assert_not_awaited()


class TestAnalytics:
    """The webhook path has no request context, so the id must be explicit.

    Getting it wrong is silent: the event still lands, just on a fresh anonymous
    profile, so it never shows up in that user's funnel and nothing goes red.
    """

    async def test_a_fire_is_attributed_to_the_todos_owner(self, deps) -> None:
        deps.subscribers[:] = [_todo()]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        deps.capture.assert_called_once()
        assert deps.capture.call_args.args[0] == UserId(USER_ID)
        assert isinstance(deps.capture.call_args.args[1], TodosTriggerFired)

    async def test_the_event_carries_shape_not_content(self, deps) -> None:
        # Counts and enums only: no subject lines, no addresses, no payload.
        deps.subscribers[:] = [_todo()]

        await dispatch_to_subscribed_todos(
            GMAIL, None, USER_ID, {"subject": "Invoice 4021", "sender": "a@b.c"}
        )

        assert deps.capture.call_args.args[1] == TodosTriggerFired(
            trigger_name=GMAIL,
            action="execute",
            resolution="account",
            condition_count=0,
            coalesced=False,
            final_fire=False,
        )

    async def test_a_suppressed_fire_is_not_counted(self, deps) -> None:
        # Counting arrivals rather than actions would make every funnel read high.
        deps.redis.redis.set = AsyncMock(return_value=None)
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY)])
        ]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        deps.capture.assert_not_called()

    async def test_a_notify_fire_is_never_counted_as_coalesced(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(trigger_subscriptions=[_subscription(action=SubscriptionAction.NOTIFY)])
        ]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert deps.capture.call_args.args[1].coalesced is False

    async def test_a_held_execute_fire_is_counted_as_coalesced(self, deps) -> None:
        # It will run, with the todo's next run, so it is a fire, marked as held.
        deps.redis.redis.set = AsyncMock(return_value=None)
        deps.subscribers[:] = [_todo()]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert deps.capture.call_args.args[1].coalesced is True

    async def test_a_direct_fire_is_counted_as_not_coalesced(self, deps) -> None:
        subscription = _subscription(action=SubscriptionAction.NOTIFY)

        await fire_subscription(_todo(trigger_subscriptions=[subscription]), subscription, {})

        assert deps.capture.call_args.args[1] == TodosTriggerFired(
            trigger_name=GMAIL,
            action="notify",
            resolution="account",
            condition_count=0,
            coalesced=False,
            final_fire=False,
        )

    async def test_a_non_matching_event_is_not_counted(self, deps) -> None:
        deps.subscribers[:] = [
            _todo(
                trigger_subscriptions=[
                    _subscription(
                        conditions=[
                            SubscriptionCondition(
                                field_name="thread_id",
                                operator=ConditionOperator.EQUALS,
                                value="t-1",
                            )
                        ]
                    )
                ]
            )
        ]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {"thread_id": "t-2"})

        deps.capture.assert_not_called()


class TestDispatchAttribution:
    @staticmethod
    def _recording(seen: list[AnalyticsContext]):
        async def _record(*_args: object) -> bool:
            seen.append(current_analytics_context())
            return False

        return patch(f"{_DISPATCH}._fire_if_matching", _record)

    async def test_the_fan_out_is_integration_triggered_agent_work(self, deps) -> None:
        """Whatever request delivered the webhook, the todos it wakes are the trigger's."""
        seen: list[AnalyticsContext] = []
        deps.subscribers[:] = [_todo()]

        with self._recording(seen):
            await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, {})

        assert seen == [worker_context(Trigger.INTEGRATION_TRIGGER)]

    async def test_an_event_offered_to_one_todo_is_integration_triggered_agent_work(self) -> None:
        seen: list[AnalyticsContext] = []

        with self._recording(seen):
            await dispatch_to_todo(_todo(), GMAIL, None, {})

        assert seen == [worker_context(Trigger.INTEGRATION_TRIGGER)]


CONDITION = "the reply is from Acme about the pilot"
KOLKATA = Timezone.parse("Asia/Kolkata")
# 02:30 on the user's clock in Kolkata; their quiet hours end at 08:00.
NIGHT = datetime(2026, 10, 1, 21, 0, tzinfo=UTC)
MORNING = datetime(2026, 10, 2, 8, 0, tzinfo=KOLKATA.tzinfo)
MEETING = "someone is waiting on you for a meeting happening soon"
_GATE = AuthoredGate(condition=CONDITION, author=GateAuthor.GAIA)
# A first message on its own thread: the only Gmail mail a gate asks JEV about.
_NEW_THREAD: dict[str, object] = {"thread_id": "m-1", "message_id": "m-1", "subject": "Sale!"}


def _gate_answer(not_needed: float) -> dict[str, object]:
    return {
        "type": "choice",
        "choice": "not_needed" if not_needed >= 0.5 else "needed",
        "confidence": max(not_needed, 1 - not_needed),
        "probabilities": {"not_needed": not_needed, "needed": 1 - not_needed},
    }


def _jev_body(not_needed: float) -> dict[str, object]:
    return {"answers": {"gate": _gate_answer(not_needed)}}


@pytest.fixture
def jev_seams() -> Iterator[SimpleNamespace]:
    with trigger_gate_seams(KOLKATA, now=datetime(2026, 10, 2, 9, 0, tzinfo=UTC)) as gate:
        yield gate


@pytest.fixture
def jev(jev_seams: SimpleNamespace) -> respx.Route:
    return jev_seams.jev


class TestTriggerGate:
    async def test_a_skip_runs_nothing_claims_no_window_and_says_why(
        self, deps, jev: respx.Route, jev_seams: SimpleNamespace
    ) -> None:
        jev.mock(return_value=httpx.Response(200, json=_jev_body(0.99)))
        subscription = _subscription(gate=_GATE)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[subscription])]

        async with captured_wide_event() as event:
            fired = await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD))

        assert fired == 0
        deps.enqueue.assert_not_awaited()
        deps.hold.assert_not_awaited()
        # No window slot taken: the next real event must still wake the todo at once.
        deps.redis.redis.set.assert_not_awaited()
        # A skip lands on the gate, never as one more line of activity.md.
        deps.activity.assert_not_awaited()
        (call,) = jev_seams.watch_skips.await_args_list
        assert (call.kwargs["user_id"], call.kwargs["subscription_id"]) == (
            USER_ID,
            subscription.id,
        )
        skip = call.kwargs["skip"]
        assert (skip.event, skip.certainty) == ("Sale!", 0.99)
        assert list(event["trigger_gate"]) == [subscription.id]

    @pytest.mark.parametrize(
        "response",
        [httpx.Response(200, json=_jev_body(0.94)), httpx.Response(503, text="down")],
        ids=["unsure", "jev-down"],
    )
    async def test_an_unsure_or_failing_gate_runs_as_today(
        self, deps, jev: respx.Route, response: httpx.Response
    ) -> None:
        jev.mock(return_value=response)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(gate=_GATE)])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD)) == 1
        deps.enqueue.assert_awaited_once()

    async def test_the_gate_reads_the_todo_as_its_job(self, deps, jev: respx.Route) -> None:
        jev.mock(return_value=httpx.Response(200, json=_jev_body(0.1)))
        deps.subscribers[:] = [
            _todo(
                description="Reply to Acme about the pilot",
                trigger_subscriptions=[_subscription(gate=_GATE)],
            )
        ]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD))

        body = json.loads(jev.calls.last.request.content)
        assert body["state"]["automation"] == "Chase Acme: Reply to Acme about the pilot"

    async def test_conditions_still_decide_first(self, deps, jev: respx.Route) -> None:
        sub = _subscription(
            gate=_GATE,
            conditions=[
                SubscriptionCondition(
                    field_name="thread_id", operator=ConditionOperator.EQUALS, value="t-9"
                )
            ],
        )
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD)) == 0
        assert not jev.called


def _night_body(*, can_wait: float, not_needed: float = 0.1) -> dict[str, object]:
    """Answer both questions; what is not can_wait leans to a meeting."""
    urgent = {"incident": 0.0, "service_down": 0.0, "meeting": 1 - can_wait, "can_wait": can_wait}
    return {
        "answers": {
            "gate": _gate_answer(not_needed),
            "urgent": {"type": "choice", "choice": "can_wait", "probabilities": urgent},
        }
    }


@pytest.fixture
def night(jev: respx.Route) -> Iterator[respx.Route]:
    with time_machine.travel(NIGHT, tick=False):
        yield jev


class TestQuietHours:
    async def test_a_held_event_waits_for_the_morning_and_claims_no_window(
        self, deps, night: respx.Route
    ) -> None:
        night.mock(return_value=httpx.Response(200, json=_night_body(can_wait=1.0)))
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(gate=_GATE)])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD)) == 1

        deps.enqueue.assert_not_awaited()
        deps.redis.redis.set.assert_not_awaited()
        todo_id, origin, until = deps.hold_until.await_args.args
        assert (todo_id, until) == (TODO_ID, MORNING)
        assert origin.payload == _NEW_THREAD
        event, detail = deps.activity.await_args.args[2:]
        assert event is TodoActivityEvent.TRIGGER_FIRED
        assert detail["held"] == "quiet_hours"

    async def test_a_held_event_cancelled_after_buffering_keeps_its_repeat_slot(
        self, deps, night: respx.Route
    ) -> None:
        night.mock(return_value=httpx.Response(200, json=_night_body(can_wait=1.0)))
        watch = _subscription(gate=_GATE, repeat_cooldown=_REPEAT_SLOT)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[watch])]
        deps.hold_until.side_effect = asyncio.CancelledError()
        origin = TriggerOrigin(
            subscription_id=watch.id, trigger_name=GMAIL, payload=dict(_NEW_THREAD)
        )

        with (
            patch(f"{_MOD}.held_todo_trigger_events", AsyncMock(return_value=[origin])) as held,
            pytest.raises(asyncio.CancelledError),
        ):
            await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD))
        await asyncio.sleep(0)

        held.assert_awaited_once_with(TODO_ID)
        deps.repo.release_subscription_repeat.assert_not_awaited()

    async def test_a_held_event_that_cannot_be_kept_runs_rather_than_drop(
        self, deps, night: respx.Route
    ) -> None:
        night.mock(return_value=httpx.Response(200, json=_night_body(can_wait=1.0)))
        deps.hold_until.return_value = False
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(gate=_GATE)])]

        await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD))

        deps.enqueue.assert_awaited_once()

    async def test_an_urgent_event_runs_now_carrying_why(self, deps, night: respx.Route) -> None:
        night.mock(return_value=httpx.Response(200, json=_night_body(can_wait=0.0)))
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(gate=_GATE)])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD)) == 1

        # Not held behind the todo's window: an urgent email runs at once.
        deps.redis.redis.set.assert_not_awaited()
        deps.hold.assert_not_awaited()
        origin = deps.enqueue.await_args.args[3]
        assert isinstance(origin, TriggerOrigin)
        assert origin.quiet_hours_bypass is not None
        assert origin.quiet_hours_bypass.reason == MEETING
        _, detail = deps.activity.await_args.args[2:]
        assert detail["quiet_hours"] == "bypassed"

    async def test_a_confident_skip_at_night_still_skips(self, deps, night: respx.Route) -> None:
        body = _night_body(can_wait=1.0, not_needed=0.99)
        night.mock(return_value=httpx.Response(200, json=body))
        deps.subscribers[:] = [_todo(trigger_subscriptions=[_subscription(gate=_GATE)])]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD)) == 0
        deps.enqueue.assert_not_awaited()
        deps.hold_until.assert_not_awaited()

    async def test_an_ungated_watch_runs_at_night_as_by_day(self, deps, night: respx.Route) -> None:
        deps.subscribers[:] = [_todo()]

        assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, dict(_NEW_THREAD)) == 1

        assert not night.called
        deps.enqueue.assert_awaited_once()
        deps.hold_until.assert_not_awaited()

    @pytest.mark.parametrize(
        ("conditions", "external_ref"),
        [
            (
                [
                    SubscriptionCondition(
                        field_name="thread_id", operator=ConditionOperator.EQUALS, value="t-9"
                    )
                ],
                None,
            ),
            ([], ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-9")),
        ],
        ids=["pinned-by-condition", "the-todos-own-thread"],
    )
    async def test_a_reply_on_a_thread_the_todo_tracks_runs_without_asking(
        self,
        deps,
        jev: respx.Route,
        conditions: list[SubscriptionCondition],
        external_ref: ExternalRef | None,
    ) -> None:
        sub = _subscription(gate=_GATE, conditions=conditions)
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub], external_ref=external_ref)]
        reply: dict[str, object] = {"thread_id": "t-9", "message_id": "m-2", "subject": "Re: pilot"}

        wrote = AsyncMock(return_value=False)
        with patch("app.services.triggers.trigger_gate.user_wrote_in_thread", wrote):
            async with captured_wide_event() as event:
                assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, reply) == 1

        wrote.assert_not_awaited()
        assert not jev.called
        assert event["trigger_gate"][sub.id]["reason"] == "free_run"

    async def test_a_condition_on_another_field_does_not_track_the_thread(
        self, deps, jev: respx.Route
    ) -> None:
        jev.mock(return_value=httpx.Response(200, json=_jev_body(0.99)))
        # Only thread_id equals tracks a thread: not another field holding its id, nor not_equals.
        on_subject = SubscriptionCondition(
            field_name="subject", operator=ConditionOperator.EQUALS, value="t-8"
        )
        not_this_thread = SubscriptionCondition(
            field_name="thread_id", operator=ConditionOperator.NOT_EQUALS, value="t-9"
        )
        sub = _subscription(gate=_GATE, conditions=[on_subject, not_this_thread])
        deps.subscribers[:] = [_todo(trigger_subscriptions=[sub])]
        reply: dict[str, object] = {"thread_id": "t-8", "message_id": "m-2", "subject": "t-8"}

        wrote = AsyncMock(return_value=False)
        with patch("app.services.triggers.trigger_gate.user_wrote_in_thread", wrote):
            assert await dispatch_to_subscribed_todos(GMAIL, None, USER_ID, reply) == 0

        assert jev.called
