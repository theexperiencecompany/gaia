"""Registration and teardown of a todo's trigger subscriptions.

The two registration shapes are the point: Gmail is account-level and returns no
Composio instance id, which is success; a per-resource trigger returning none
registered nothing and would be a watch that silently never fires. The real
handler registry is used rather than a mock, because which shape a trigger has is
exactly what these tests are asserting.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

import pytest
import time_machine

from app.constants.todos import BLOCKING_LABEL, FUTURE_TIME_FORMAT_HINT, TodoActivityEvent
from app.constants.trigger_gates import GateAuthor, SystemGatePreset
from app.constants.triggers import INTEGRATION_CONNECTED_TRIGGER
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument
from app.models.trigger_configs import CalendarEventStartingSoonConfig
from app.models.trigger_gate_models import AuthoredGate, SystemGate
from app.models.trigger_subscription_models import (
    ConditionMatch,
    ConditionOperator,
    RepeatCooldown,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)
from app.services.triggers.subscription_service import (
    AccountScope,
    SubscriptionError,
    build_trigger_config,
    pause_subscriptions_for_trigger_names,
    register_subscription,
    remove_subscriptions_for_account,
    reregister_active_subscriptions,
    resync_subscriptions_for_trigger_names,
    teardown_subscriptions,
    unregister_subscription,
)
from app.services.triggers.subscription_validation import (
    validate_conditions,
    validate_repeat_cooldown,
)
from app.services.workflow.trigger_service import ResyncOutcome
from app.utils.exceptions import TriggerRegistrationError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import (
    TodosSubscriptionFailed,
    TodosSubscriptionRegistered,
)
from tests.e2e._harness.fake_todos import with_watch
from tests.helpers import captured_wide_event, last_await, present

pytestmark = pytest.mark.unit

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
TODO_ID = "d7071d09ca908f903e13d1b4"
ACCOUNT_TRIGGER = "gmail_new_message"
INSTANCE_TRIGGER = "slack_new_message"


@pytest.fixture(autouse=True)
def activity() -> Iterator[AsyncMock]:
    """Capture the todo timeline entries the subscription lifecycle records."""
    with patch(
        "app.services.triggers.subscription_service.record_todo_activity", new_callable=AsyncMock
    ) as recorded:
        yield recorded


def _todo(**overrides: object) -> TodoDocument:
    return TodoDocument.model_validate(
        {"id": TODO_ID, "user_id": USER_ID, "title": "Chase Acme", **overrides}
    )


def _subscription(**overrides: object) -> TriggerSubscription:
    return TriggerSubscription.model_validate(
        {
            "trigger_name": INSTANCE_TRIGGER,
            "action": SubscriptionAction.EXECUTE,
            "resolution": SubscriptionResolution.TRIGGER_ID,
            "composio_trigger_ids": ["ti_1"],
            **overrides,
        }
    )


class _Harness:
    """Patches the two collaborators registration touches, and records the write."""

    def __init__(self, todo: TodoDocument | None, trigger_ids: list[str] | Exception):
        self.todo = todo
        self.trigger_ids = trigger_ids
        self.get = AsyncMock(return_value=todo)
        self.register = AsyncMock()
        self.unregister = AsyncMock(return_value=True)
        self.add = AsyncMock(side_effect=self._appended)
        self.clear = AsyncMock(
            return_value=todo if todo is not None and todo.trigger_subscriptions else None
        )
        self.capture = Mock()
        self.arm_expiry = AsyncMock()

    def _appended(
        self, _todo_id: str, *, user_id: str, subscription: TriggerSubscription
    ) -> TodoDocument:
        assert self.todo is not None
        return with_watch(self.todo, subscription)

    def __enter__(self) -> "_Harness":
        if isinstance(self.trigger_ids, Exception):
            self.register.side_effect = self.trigger_ids
        else:
            self.register.return_value = self.trigger_ids
        self._repo = patch(
            "app.services.triggers.subscription_service.todo_repository",
            get=self.get,
            add_trigger_subscription=self.add,
            clear_trigger_subscriptions=self.clear,
        )
        self._svc = patch(
            "app.services.triggers.subscription_service.TriggerService",
            register_triggers=self.register,
            unregister_triggers=self.unregister,
        )
        self._analytics = patch("app.services.triggers.subscription_service.capture", self.capture)
        self._expiry = patch(
            "app.services.triggers.subscription_service.schedule_expiry", self.arm_expiry
        )
        self._repo.start()
        self._svc.start()
        self._analytics.start()
        self._expiry.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._expiry.stop()
        self._analytics.stop()
        self._svc.stop()
        self._repo.stop()

    @property
    def added(self) -> TriggerSubscription:
        return last_await(self.add).kwargs["subscription"]


class TestRegisterSubscription:
    async def test_account_level_trigger_stores_with_no_instance_ids(self) -> None:
        # Gmail's register() returns [] by design. Treating that as a failure
        # would make the whole reply-watching flow impossible.
        with _Harness(_todo(), []) as h:
            subscription, outcome, _ = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[
                    SubscriptionCondition(
                        field_name="thread_id", operator=ConditionOperator.EQUALS, value="t-1"
                    )
                ],
                action=SubscriptionAction.EXECUTE,
            )

        assert outcome.ok
        assert subscription.resolution is SubscriptionResolution.ACCOUNT
        assert subscription.composio_trigger_ids == []
        assert h.added == subscription

    @pytest.mark.parametrize(
        "gate", [SystemGate(preset=SystemGatePreset.INBOX_DESK), None], ids=["gated", "ungated"]
    )
    async def test_the_watch_is_stored_with_the_gate_it_was_given(
        self, gate: SystemGate | None
    ) -> None:
        with _Harness(_todo(), []) as h:
            subscription, _, _ = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[],
                action=SubscriptionAction.EXECUTE,
                gate=gate,
            )

        assert h.added.gate == gate
        assert subscription.gate == gate

    async def test_a_watch_on_one_account_is_stored_on_that_account(self) -> None:
        with _Harness(_todo(), []) as h:
            await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[],
                action=SubscriptionAction.EXECUTE,
                account_id="acct_work",
            )

        assert h.added.account_id == "acct_work"

    @pytest.mark.parametrize(
        "action",
        [SubscriptionAction.NOTIFY, SubscriptionAction.COMPLETE, SubscriptionAction.UNBLOCK],
    )
    async def test_a_gate_on_a_watch_that_starts_no_run_is_refused_before_composio(
        self, action: SubscriptionAction
    ) -> None:
        with _Harness(_todo(), ["ti_9"]) as h:
            with pytest.raises(SubscriptionError, match="a gate needs action execute"):
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=INSTANCE_TRIGGER,
                    conditions=[],
                    action=action,
                    gate=AuthoredGate(
                        condition="the message asks me something", author=GateAuthor.GAIA
                    ),
                )

        h.register.assert_not_awaited()
        h.add.assert_not_awaited()
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(trigger_name=INSTANCE_TRIGGER, reason="invalid_subscription"),
        )

    async def test_a_new_watch_is_on_the_todos_timeline(self, activity: AsyncMock) -> None:
        with _Harness(_todo(), []):
            await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[
                    SubscriptionCondition(
                        field_name="thread_id", operator=ConditionOperator.EQUALS, value="t-1"
                    )
                ],
                action=SubscriptionAction.EXECUTE,
            )

        activity.assert_awaited_once_with(
            TODO_ID,
            USER_ID,
            TodoActivityEvent.WATCH_ADDED,
            {"trigger": ACCOUNT_TRIGGER, "conditions": 1, "action": "execute"},
        )

    async def test_a_thread_can_be_watched_for_the_users_own_reply(self) -> None:
        # The inbox trigger never sees SENT mail; this is the only way a thread
        # todo learns the user already replied from Gmail.
        with _Harness(_todo(), []) as h:
            subscription, outcome, _ = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name="gmail_email_sent",
                conditions=[
                    SubscriptionCondition(
                        field_name="thread_id", operator=ConditionOperator.EQUALS, value="t-1"
                    )
                ],
                action=SubscriptionAction.EXECUTE,
            )

        assert outcome.ok
        assert subscription.resolution is SubscriptionResolution.ACCOUNT
        assert subscription.composio_trigger_ids == []
        assert h.added == subscription

    @pytest.mark.regression
    async def test_a_second_watch_on_a_thread_todos_own_thread_is_refused(self) -> None:
        """Regression: a desk run added a gated, account-less watch beside the thread's own one."""
        thread = ExternalRef(
            source=ExternalRefSource.GMAIL_THREAD, id="1a22fe57d29a9be1", account="acct_d5"
        )
        on_thread = SubscriptionCondition(
            field_name="thread_id", operator=ConditionOperator.EQUALS, value="1a22fe57d29a9be1"
        )
        with _Harness(_todo(external_ref=thread), []) as h:
            with pytest.raises(SubscriptionError) as refused:
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=ACCOUNT_TRIGGER,
                    conditions=[on_thread],
                    action=SubscriptionAction.EXECUTE,
                    gate=AuthoredGate(condition="The reports arrive.", author=GateAuthor.GAIA),
                )

        assert str(refused.value) == (
            f"Todo {TODO_ID} owns gmail_thread 1a22fe57d29a9be1 and GAIA already watches it "
            "for this todo, waking it on every message there; nothing new was stored."
        )
        h.register.assert_not_awaited()
        h.add.assert_not_awaited()

    async def test_the_thread_todos_own_watch_still_registers(self) -> None:
        thread = ExternalRef(
            source=ExternalRefSource.GMAIL_THREAD, id="1a22fe57d29a9be1", account="acct_d5"
        )
        on_thread = SubscriptionCondition(
            field_name="thread_id", operator=ConditionOperator.EQUALS, value="1a22fe57d29a9be1"
        )
        with _Harness(_todo(external_ref=thread), []) as h:
            await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[on_thread],
                action=SubscriptionAction.EXECUTE,
                account_id="acct_d5",
            )

        assert h.added.account_id == "acct_d5"

    async def test_a_thread_todo_may_still_watch_something_other_than_its_thread(self) -> None:
        thread = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="1a22fe57d29a9be1")
        from_sender = SubscriptionCondition(
            field_name="sender", operator=ConditionOperator.EQUALS, value="ops@tansi.in"
        )
        with _Harness(_todo(external_ref=thread), []) as h:
            await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[from_sender],
                action=SubscriptionAction.EXECUTE,
            )

        assert h.added.conditions == [from_sender]

    async def test_per_resource_trigger_stores_its_instance_ids(self) -> None:
        with _Harness(_todo(), ["ti_9"]) as h:
            subscription, _, _ = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=INSTANCE_TRIGGER,
                conditions=[],
                action=SubscriptionAction.NOTIFY,
            )

        assert subscription.resolution is SubscriptionResolution.TRIGGER_ID
        assert subscription.composio_trigger_ids == ["ti_9"]
        assert h.added.action is SubscriptionAction.NOTIFY

    async def test_a_newly_stored_watch_is_created_and_keeps_its_instance(self) -> None:
        with _Harness(_todo(), ["ti_9"]) as h:
            subscription, _, created = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=INSTANCE_TRIGGER,
                conditions=[],
                action=SubscriptionAction.EXECUTE,
            )

        assert created is True
        assert subscription == h.added
        h.unregister.assert_not_awaited()

    async def test_per_resource_trigger_with_no_instance_is_rejected(self) -> None:
        # Nothing was registered, so the subscription could never fire. Storing it
        # would be a watch that does nothing, forever, silently.
        with _Harness(_todo(), []) as h:
            with pytest.raises(SubscriptionError) as excinfo:
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=INSTANCE_TRIGGER,
                    conditions=[],
                    action=SubscriptionAction.EXECUTE,
                )
        assert str(excinfo.value) == (
            f"Registering '{INSTANCE_TRIGGER}' returned no trigger instance, so the "
            "subscription would never fire. Check the trigger configuration."
        )
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(trigger_name=INSTANCE_TRIGGER, reason="no_trigger_instance"),
        )

    async def test_conditions_are_stored_repaired(self) -> None:
        with _Harness(_todo(), []) as h:
            await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[
                    SubscriptionCondition(
                        field_name="threadId", operator=ConditionOperator.EQUALS, value="t-1"
                    )
                ],
                action=SubscriptionAction.EXECUTE,
            )

        assert h.added.conditions[0].field_name == "thread_id"

    @pytest.mark.regression
    async def test_a_concurrent_write_of_the_same_watch_returns_the_stored_row(self) -> None:
        """Two Gmail connects provision one desk at once; the desk ends with one watch, not two."""
        first = _subscription(composio_trigger_ids=["winner-id"])
        with _Harness(_todo(), ["loser-id"]) as h:
            # The other writer's identical watch was already on the todo, so nothing was appended.
            h.add.side_effect = None
            h.add.return_value = _todo(trigger_subscriptions=[first])

            subscription, _outcome, created = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=INSTANCE_TRIGGER,
                conditions=[],
                action=SubscriptionAction.EXECUTE,
            )

        assert subscription.id == first.id
        assert created is False
        # The loser's instance is released with the winner's reference still counting.
        h.unregister.assert_awaited_once_with(USER_ID, INSTANCE_TRIGGER, ["loser-id"])

    @pytest.mark.regression
    async def test_duplicate_cleanup_failure_is_recorded_and_keeps_the_winning_watch(
        self,
    ) -> None:
        winner = _subscription(composio_trigger_ids=["winner-id"])
        with _Harness(_todo(), ["loser-id"]) as h:
            h.add.side_effect = None
            h.add.return_value = _todo(trigger_subscriptions=[winner])
            h.unregister.side_effect = RuntimeError("composio down")

            async with captured_wide_event() as event:
                stored, _outcome, created = await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=INSTANCE_TRIGGER,
                    conditions=[],
                    action=SubscriptionAction.EXECUTE,
                )

        assert stored.id == winner.id
        assert created is False
        (error,) = event["errors"]
        assert error["msg"] == "todo_subscription.unregister_failed"
        assert error["todo_id"] == TODO_ID
        assert error["subscription_id"]
        assert error["error"] == "composio down"
        assert error["error_type"] == "RuntimeError"

    async def test_a_todo_deleted_before_the_watch_is_stored_releases_its_instance(self) -> None:
        with _Harness(_todo(), ["ti_9"]) as h:
            h.add.side_effect = None
            h.add.return_value = None  # the todo was deleted after it was read
            h.unregister.side_effect = RuntimeError("composio down")

            async with captured_wide_event() as event:
                with pytest.raises(SubscriptionError, match="was not found"):
                    await register_subscription(
                        todo_id=TODO_ID,
                        user_id=USER_ID,
                        trigger_name=INSTANCE_TRIGGER,
                        conditions=[],
                        action=SubscriptionAction.EXECUTE,
                    )

        # The instance registered for the watch that never stored is released rather
        # than left orphaned upstream, and the failed release names the todo it
        # belongs to rather than an empty id.
        h.unregister.assert_awaited_once_with(USER_ID, INSTANCE_TRIGGER, ["ti_9"])
        (error,) = event["errors"]
        assert error["msg"] == "todo_subscription.unregister_failed"
        assert error["todo_id"] == TODO_ID
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(trigger_name=INSTANCE_TRIGGER, reason="todo_not_found"),
        )

    async def test_register_stamps_the_wide_event(self) -> None:
        # A watch registered under the wrong operation/component/ids cannot be
        # found in the wide event when it later misbehaves.
        with _Harness(_todo(), ["ti_9"]):
            async with captured_wide_event() as event:
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=INSTANCE_TRIGGER,
                    conditions=[],
                    action=SubscriptionAction.EXECUTE,
                )

        assert event["component"] == "trigger_subscription"
        assert event["operation"] == "register"
        assert event["user_id"] == USER_ID
        assert event["todo_id"] == TODO_ID
        assert event["trigger_name"] == INSTANCE_TRIGGER

    async def test_register_captures_the_registered_analytics_event(self) -> None:
        # A camelCased field is repaired, so repaired must read True; the funnel
        # needs the real action/resolution/cooldown, not a fresh anonymous event.
        with _Harness(_todo(), []) as h:
            await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[
                    SubscriptionCondition(
                        field_name="threadId", operator=ConditionOperator.EQUALS, value="t-1"
                    )
                ],
                action=SubscriptionAction.NOTIFY,
                cooldown_seconds=1234,
            )

        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionRegistered(
                trigger_name=ACCOUNT_TRIGGER,
                action="notify",
                resolution="account",
                condition_count=1,
                repaired=True,
                cooldown_seconds=1234,
                max_fires=None,
                lifetime_seconds=None,
            ),
        )

    async def test_register_calls_composio_with_the_todos_identity(self) -> None:
        with _Harness(_todo(), ["ti_9"]) as h:
            await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=INSTANCE_TRIGGER,
                conditions=[],
                action=SubscriptionAction.EXECUTE,
            )

        # The todo is read for THIS user, and Composio is told whose todo and which
        # trigger to register — a swapped arg registers the wrong watch.
        h.get.assert_awaited_once_with(TODO_ID, user_id=USER_ID)
        args = last_await(h.register).args
        assert args[0] == USER_ID
        assert args[1] == TODO_ID
        assert args[2] == INSTANCE_TRIGGER
        # The subscription is persisted against THIS todo and user — a swapped id
        # writes the watch onto the wrong document.
        assert last_await(h.add).args == (TODO_ID,)
        assert last_await(h.add).kwargs["user_id"] == USER_ID

    async def test_match_and_cooldown_are_stored_on_the_subscription(self) -> None:
        # Both are registration-time knobs the payload cannot express; dropping
        # either silently falls back to the ALL/default watch the user did not ask
        # for.
        with _Harness(_todo(), ["ti_9"]) as h:
            await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=INSTANCE_TRIGGER,
                conditions=[],
                action=SubscriptionAction.NOTIFY,
                match=ConditionMatch.ANY,
                cooldown_seconds=1234,
            )

        stored = h.added
        assert stored.match is ConditionMatch.ANY
        assert stored.cooldown_seconds == 1234

    async def test_invalid_condition_rejects_before_registering(self) -> None:
        with _Harness(_todo(), []) as h:
            with pytest.raises(SubscriptionError, match="not a matchable field"):
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=ACCOUNT_TRIGGER,
                    conditions=[
                        SubscriptionCondition(
                            field_name="nope", operator=ConditionOperator.EQUALS, value="x"
                        )
                    ],
                    action=SubscriptionAction.EXECUTE,
                )
            # Registering upstream state we then refuse to store would orphan it.
            h.register.assert_not_awaited()
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(trigger_name=ACCOUNT_TRIGGER, reason="invalid_conditions"),
        )

    async def test_multiple_condition_errors_are_joined_with_spaces(self) -> None:
        # Two bad fields, two error sentences. Joined by " ", the SubscriptionError
        # message stays one readable string; drop the separator and the sentences
        # run together into an unreadable blob the agent cannot parse.
        conditions = [
            SubscriptionCondition(field_name="nope", operator=ConditionOperator.EQUALS, value="x"),
            SubscriptionCondition(field_name="zilch", operator=ConditionOperator.EQUALS, value="y"),
        ]
        expected = " ".join(validate_conditions(ACCOUNT_TRIGGER, conditions).errors)
        with _Harness(_todo(), []):
            with pytest.raises(SubscriptionError) as excinfo:
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=ACCOUNT_TRIGGER,
                    conditions=conditions,
                    action=SubscriptionAction.EXECUTE,
                )
        assert str(excinfo.value) == expected
        assert "'nope'" in expected and "'zilch'" in expected

    async def test_missing_todo_rejects_before_registering(self) -> None:
        with _Harness(None, []) as h:
            with pytest.raises(SubscriptionError, match="was not found"):
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=ACCOUNT_TRIGGER,
                    conditions=[],
                    action=SubscriptionAction.EXECUTE,
                )
            h.register.assert_not_awaited()
        # The todo was resolved for THIS user, or a leak reads another user's doc.
        h.get.assert_awaited_once_with(TODO_ID, user_id=USER_ID)
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(trigger_name=ACCOUNT_TRIGGER, reason="todo_not_found"),
        )

    async def test_unknown_trigger_rejects(self) -> None:
        with _Harness(_todo(), []) as h:
            with pytest.raises(SubscriptionError, match="no trigger handler"):
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name="not_a_trigger",
                    conditions=[],
                    action=SubscriptionAction.EXECUTE,
                )
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(trigger_name="not_a_trigger", reason="unknown_trigger"),
        )

    async def test_registration_failure_surfaces_as_subscription_error(self) -> None:
        failure = TriggerRegistrationError("composio said no", INSTANCE_TRIGGER)
        with _Harness(_todo(), failure) as h:
            with pytest.raises(SubscriptionError, match="composio said no"):
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=INSTANCE_TRIGGER,
                    conditions=[],
                    action=SubscriptionAction.EXECUTE,
                )
            h.add.assert_not_awaited()
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(trigger_name=INSTANCE_TRIGGER, reason="registration_failed"),
        )


class TestRegisterAGaiaEvent:
    """An event GAIA emits itself has no Composio side: nothing registers, and it resolves by user."""

    _REPEAT = RepeatCooldown(key_fields=["integration_id", "account_label"], seconds=432_000)

    async def test_it_registers_nothing_upstream_and_stores_the_watch_by_account(self) -> None:
        with _Harness(_todo(), []) as h:
            subscription, outcome, created = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=INTEGRATION_CONNECTED_TRIGGER,
                conditions=[
                    SubscriptionCondition(
                        field_name="integration_id",
                        operator=ConditionOperator.NOT_EQUALS,
                        value="gmail",
                    )
                ],
                action=SubscriptionAction.EXECUTE,
                repeat_cooldown=self._REPEAT,
            )
            h.register.assert_not_awaited()

        assert outcome.ok and created
        assert subscription.resolution is SubscriptionResolution.ACCOUNT
        assert subscription.composio_trigger_ids == []
        assert h.added.repeat_cooldown == self._REPEAT

    async def test_every_bad_repeat_field_is_named_one_after_another(self) -> None:
        """Two unknown fields are two sentences: the join between them is a single space."""
        repeat = RepeatCooldown(key_fields=["bogus_a", "bogus_b"], seconds=60)
        expected = validate_repeat_cooldown(INTEGRATION_CONNECTED_TRIGGER, repeat)
        assert len(expected) == 2

        with _Harness(_todo(), []) as h:
            with pytest.raises(SubscriptionError) as failed:
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=INTEGRATION_CONNECTED_TRIGGER,
                    conditions=[],
                    action=SubscriptionAction.EXECUTE,
                    repeat_cooldown=repeat,
                )
            h.add.assert_not_awaited()

        assert " ".join(expected) in str(failed.value)

    async def test_a_repeat_cooldown_on_a_field_the_event_lacks_is_refused(self) -> None:
        with _Harness(_todo(), []) as h:
            with pytest.raises(SubscriptionError, match="'thread_id' is not a field"):
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name=INTEGRATION_CONNECTED_TRIGGER,
                    conditions=[],
                    action=SubscriptionAction.EXECUTE,
                    repeat_cooldown=RepeatCooldown(key_fields=["thread_id"], seconds=60),
                )
            h.add.assert_not_awaited()


class TestRegisterALifetime:
    """A watch that ends after max_fires or at expires_at: refused when spent before it starts."""

    async def _register(
        self, *, max_fires: int | None = None, expires_at: datetime | None = None
    ) -> TriggerSubscription:
        subscription, _, _ = await register_subscription(
            todo_id=TODO_ID,
            user_id=USER_ID,
            trigger_name=ACCOUNT_TRIGGER,
            conditions=[],
            action=SubscriptionAction.EXECUTE,
            max_fires=max_fires,
            expires_at=expires_at,
        )
        return subscription

    @time_machine.travel(datetime(2026, 12, 2, 12, tzinfo=UTC), tick=False)
    async def test_the_lifetime_is_stored_and_its_deadline_armed(self) -> None:
        deadline = datetime(2026, 12, 2, 23, 0, 0, 500_000, tzinfo=ZoneInfo("Asia/Kolkata"))
        with _Harness(_todo(), []) as h:
            subscription = await self._register(max_fires=1, expires_at=deadline)

        assert h.added.max_fires == 1
        assert h.added.fire_count == 0
        assert h.added.expires_at == datetime(2026, 12, 2, 17, 30, tzinfo=UTC)
        h.arm_expiry.assert_awaited_once_with(TODO_ID, subscription)
        registered = h.capture.call_args.args[1]
        assert (registered.max_fires, registered.lifetime_seconds) == (1, 5 * 3600 + 30 * 60)

    @time_machine.travel(datetime(2026, 12, 2, 12, tzinfo=UTC), tick=False)
    async def test_a_deadline_already_past_is_refused_before_composio(self) -> None:
        with _Harness(_todo(), []) as h, pytest.raises(SubscriptionError) as refused:
            await self._register(expires_at=datetime(2026, 12, 2, 12, tzinfo=UTC))

        assert str(refused.value) == (
            f"expires_at 2026-12-02T12:00:00Z has already passed. {FUTURE_TIME_FORMAT_HINT}"
        )

        h.register.assert_not_awaited()
        h.add.assert_not_awaited()
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(trigger_name=ACCOUNT_TRIGGER, reason="expired_lifetime"),
        )

    async def test_a_cap_below_one_is_refused_before_composio(self) -> None:
        with _Harness(_todo(), []) as h, pytest.raises(SubscriptionError):
            await self._register(max_fires=0)

        h.register.assert_not_awaited()

    async def test_a_deadline_without_a_timezone_is_refused(self) -> None:
        with _Harness(_todo(), []) as h, pytest.raises(SubscriptionError):
            await self._register(expires_at=datetime(2030, 1, 1, 23))

        h.register.assert_not_awaited()

    async def test_a_retry_whose_deadline_moved_returns_and_re_arms_the_stored_watch(self) -> None:
        deadline = datetime(2030, 1, 1, 23, tzinfo=UTC)
        existing = _subscription(
            trigger_name=ACCOUNT_TRIGGER,
            resolution=SubscriptionResolution.ACCOUNT,
            composio_trigger_ids=[],
            expires_at=deadline,
        )
        with _Harness(_todo(trigger_subscriptions=[existing]), []) as h:
            h.add.side_effect = None
            h.add.return_value = _todo(trigger_subscriptions=[existing])
            subscription, _, created = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name=ACCOUNT_TRIGGER,
                conditions=[],
                action=SubscriptionAction.EXECUTE,
                expires_at=deadline + timedelta(seconds=4),
            )

        assert created is False
        assert subscription.id == existing.id
        h.arm_expiry.assert_awaited_once_with(TODO_ID, existing)


class TestUnregisterSubscription:
    async def test_removes_the_watch_for_its_owner_and_releases_its_instance(
        self, activity: AsyncMock
    ) -> None:
        gone = _subscription(composio_trigger_ids=["ti_1"])
        before = _todo(trigger_subscriptions=[_subscription(), gone])
        remove = AsyncMock(return_value=before)
        unregister = AsyncMock(return_value=True)
        with (
            patch(
                "app.services.triggers.subscription_service.todo_repository",
                remove_trigger_subscriptions=remove,
            ),
            patch(
                "app.services.triggers.subscription_service.TriggerService",
                unregister_triggers=unregister,
            ),
        ):
            removed = await unregister_subscription(TODO_ID, USER_ID, gone.id)
            await unregister_subscription(TODO_ID, USER_ID, gone.id, reason="expired")

        assert removed == gone
        remove.assert_awaited_with(TODO_ID, user_id=USER_ID, subscription_ids=[gone.id])
        unregister.assert_awaited_with(USER_ID, INSTANCE_TRIGGER, ["ti_1"], todo_id=TODO_ID)
        assert [c.args for c in activity.await_args_list] == [
            (TODO_ID, USER_ID, TodoActivityEvent.WATCH_REMOVED, {"trigger": INSTANCE_TRIGGER}),
            (
                TODO_ID,
                USER_ID,
                TodoActivityEvent.WATCH_REMOVED,
                {"trigger": INSTANCE_TRIGGER, "reason": "expired"},
            ),
        ]

    async def test_a_watch_the_todo_does_not_hold_is_a_no_op(self, activity: AsyncMock) -> None:
        unregister = AsyncMock(return_value=True)
        with (
            patch(
                "app.services.triggers.subscription_service.todo_repository",
                remove_trigger_subscriptions=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.triggers.subscription_service.TriggerService",
                unregister_triggers=unregister,
            ),
        ):
            assert await unregister_subscription(TODO_ID, USER_ID, "absent") is None

        unregister.assert_not_awaited()
        activity.assert_not_awaited()


class TestTeardown:
    async def test_unregisters_each_subscription_excluding_this_todo(self) -> None:
        todo = _todo(trigger_subscriptions=[_subscription(composio_trigger_ids=["ti_1", "ti_2"])])
        with _Harness(todo, []) as h:
            count = await teardown_subscriptions(TODO_ID, USER_ID, reason="completed")

        assert count == 1
        # The todo is cleared for THIS user — a swapped id tears down (or fails to)
        # the wrong person's watches.
        h.clear.assert_awaited_once_with(TODO_ID, user_id=USER_ID)
        h.unregister.assert_awaited_once()
        args, kwargs = present(h.unregister.await_args)
        assert args[0] == USER_ID
        assert args[1] == INSTANCE_TRIGGER
        assert args[2] == ["ti_1", "ti_2"]
        # Excluded from its own refcount, or the last reference never releases.
        assert kwargs["todo_id"] == TODO_ID

    async def test_teardown_stamps_the_wide_event(self) -> None:
        todo = _todo(trigger_subscriptions=[_subscription()])
        with _Harness(todo, []):
            async with captured_wide_event() as event:
                await teardown_subscriptions(TODO_ID, USER_ID, reason="completed")

        assert event["component"] == "trigger_subscription"
        assert event["operation"] == "teardown"
        assert event["todo_id"] == TODO_ID

    async def test_a_stuck_unregister_is_recorded_on_the_wide_event(self) -> None:
        # A stuck trigger is a real leak; swallowing it silently is the failure.
        # It must land on the event's errors[] with the ids to find it by.
        sub = _subscription(composio_trigger_ids=["ti_1"])
        todo = _todo(trigger_subscriptions=[sub])
        with _Harness(todo, []) as h:
            h.unregister.side_effect = RuntimeError("composio down")
            async with captured_wide_event() as event:
                await teardown_subscriptions(TODO_ID, USER_ID, reason="completed")

        (error,) = event["errors"]
        assert error["msg"] == "todo_subscription.teardown_failed"
        assert error["todo_id"] == TODO_ID
        assert error["subscription_id"] == sub.id
        assert error["trigger_name"] == INSTANCE_TRIGGER
        assert error["error"] == "composio down"
        assert error["error_type"] == "RuntimeError"

    async def test_an_account_level_subscription_is_skipped_but_later_ones_run(self) -> None:
        # The account-level sub has no ids and must be skipped with `continue`, not
        # `break` — a break would strand every watch registered after it.
        account = _subscription(
            trigger_name=ACCOUNT_TRIGGER,
            resolution=SubscriptionResolution.ACCOUNT,
            composio_trigger_ids=[],
        )
        per_resource = _subscription(composio_trigger_ids=["ti_9"])
        todo = _todo(trigger_subscriptions=[account, per_resource])
        with _Harness(todo, []) as h:
            count = await teardown_subscriptions(TODO_ID, USER_ID, reason="deleted")

        assert count == 2
        h.unregister.assert_awaited_once()
        assert last_await(h.unregister).args[2] == ["ti_9"]

    async def test_stopping_every_watch_is_on_the_timeline_with_the_reason(
        self, activity: AsyncMock
    ) -> None:
        todo = _todo(trigger_subscriptions=[_subscription()])
        with _Harness(todo, []):
            await teardown_subscriptions(TODO_ID, USER_ID, reason="failed")

        activity.assert_awaited_once_with(
            TODO_ID,
            USER_ID,
            TodoActivityEvent.WATCH_REMOVED,
            {"triggers": INSTANCE_TRIGGER, "reason": "failed"},
        )

    async def test_every_watched_trigger_is_named_once_in_order(self, activity: AsyncMock) -> None:
        todo = _todo(
            trigger_subscriptions=[
                _subscription(),
                _subscription(trigger_name=ACCOUNT_TRIGGER, composio_trigger_ids=[]),
                _subscription(composio_trigger_ids=["ti_2"]),
            ]
        )
        with _Harness(todo, []):
            await teardown_subscriptions(TODO_ID, USER_ID, reason="completed")

        assert last_await(activity).args[3] == {
            "triggers": f"{ACCOUNT_TRIGGER},{INSTANCE_TRIGGER}",
            "reason": "completed",
        }

    async def test_clears_the_subscriptions_from_the_document(self) -> None:
        todo = _todo(trigger_subscriptions=[_subscription()])
        with _Harness(todo, []) as h:
            await teardown_subscriptions(TODO_ID, USER_ID, reason="completed")

        h.clear.assert_awaited_once_with(TODO_ID, user_id=USER_ID)

    async def test_account_level_subscription_needs_no_unregister(self) -> None:
        todo = _todo(
            trigger_subscriptions=[
                _subscription(
                    trigger_name=ACCOUNT_TRIGGER,
                    resolution=SubscriptionResolution.ACCOUNT,
                    composio_trigger_ids=[],
                )
            ]
        )
        with _Harness(todo, []) as h:
            count = await teardown_subscriptions(TODO_ID, USER_ID, reason="deleted")

        assert count == 1
        h.unregister.assert_not_awaited()
        h.clear.assert_awaited_once_with(TODO_ID, user_id=USER_ID)

    async def test_a_stuck_unregister_still_clears_the_rest(self) -> None:
        todo = _todo(
            trigger_subscriptions=[
                _subscription(composio_trigger_ids=["ti_1"]),
                _subscription(composio_trigger_ids=["ti_2"]),
            ]
        )
        with _Harness(todo, []) as h:
            h.unregister.side_effect = [Exception("composio down"), True]
            count = await teardown_subscriptions(TODO_ID, USER_ID, reason="completed")

        assert count == 2
        assert h.unregister.await_count == 2
        h.clear.assert_awaited_once_with(TODO_ID, user_id=USER_ID)

    async def test_paused_subscriptions_are_torn_down_too(self) -> None:
        todo = _todo(trigger_subscriptions=[_subscription(status=TriggerSubscriptionStatus.PAUSED)])
        with _Harness(todo, []) as h:
            assert await teardown_subscriptions(TODO_ID, USER_ID, reason="deleted") == 1
            h.unregister.assert_awaited_once()

    async def test_no_subscriptions_is_a_no_op(self) -> None:
        with _Harness(_todo(), []) as h:
            assert await teardown_subscriptions(TODO_ID, USER_ID, reason="completed") == 0
            h.unregister.assert_not_awaited()

    async def test_missing_todo_is_a_no_op(self) -> None:
        with _Harness(None, []) as h:
            assert await teardown_subscriptions(TODO_ID, USER_ID, reason="deleted") == 0
            h.unregister.assert_not_awaited()


class TestBuildTriggerConfig:
    def test_registration_knobs_reach_the_handler_config(self) -> None:
        # A calendar reminder window is registration config, not a payload
        # condition — it has to survive into trigger_data or the reminder fires
        # at the default 10 minutes instead of the hour the user asked for.
        config = build_trigger_config("calendar_event_starting_soon", {"minutes_before_start": 60})

        assert config.trigger_name == "calendar_event_starting_soon"
        assert isinstance(config.trigger_data, CalendarEventStartingSoonConfig)
        assert config.trigger_data.minutes_before_start == 60

    def test_absent_trigger_data_still_builds_a_valid_config(self) -> None:
        config = build_trigger_config(ACCOUNT_TRIGGER, None)

        assert config.trigger_name == ACCOUNT_TRIGGER
        assert config.trigger_data is not None

    def test_an_omitted_window_falls_back_to_the_trigger_default(self) -> None:
        config = build_trigger_config("calendar_event_starting_soon", None)

        assert isinstance(config.trigger_data, CalendarEventStartingSoonConfig)
        assert config.trigger_data.minutes_before_start == 10


class TestCalendarReminders:
    """The reminder window is registration config, not a payload condition.

    Distinct windows are therefore distinct Composio trigger instances, and two
    todos wanting the same window share one — which is exactly the sharing the
    todo refcount protects.
    """

    async def test_a_window_reaches_the_handler_config(self) -> None:
        with _Harness(_todo(), ["ti_cal"]) as h:
            subscription, _, _ = await register_subscription(
                todo_id=TODO_ID,
                user_id=USER_ID,
                trigger_name="calendar_event_starting_soon",
                conditions=[
                    SubscriptionCondition(
                        field_name="event_id", operator=ConditionOperator.EQUALS, value="evt-1"
                    )
                ],
                action=SubscriptionAction.NOTIFY,
                trigger_data={"minutes_before_start": 60},
            )

        registered_config = last_await(h.register).args[3]
        assert registered_config.trigger_data.minutes_before_start == 60
        assert subscription.resolution is SubscriptionResolution.TRIGGER_ID
        # The window is persisted on the subscription so a later resync can replay
        # it instead of resetting to the trigger's default window.
        assert subscription.trigger_data == {"minutes_before_start": 60}

    async def test_resync_replays_the_persisted_window_not_the_default(self) -> None:
        # A reconnect re-registers the trigger; the user's custom window must
        # survive rather than resetting to the 10-minute default.
        paused = _subscription(
            trigger_name="calendar_event_starting_soon",
            action=SubscriptionAction.NOTIFY,
            composio_trigger_ids=["ti_old"],
            trigger_data={"minutes_before_start": 60},
            status=TriggerSubscriptionStatus.PAUSED,
        )
        todo = _todo(trigger_subscriptions=[paused])
        register = AsyncMock(return_value=["ti_new"])
        with (
            patch(
                "app.services.triggers.subscription_service.todo_repository",
                find_paused_by_user_and_trigger=AsyncMock(return_value=[todo]),
                resume_trigger_subscriptions=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.triggers.subscription_service.TriggerService",
                register_triggers=register,
                unregister_triggers=AsyncMock(return_value=True),
            ),
        ):
            resynced = await resync_subscriptions_for_trigger_names(
                USER_ID, {"calendar_event_starting_soon"}, EVERY_ACCOUNT
            )

        assert resynced == 1
        replayed_config = last_await(register).args[3]
        assert replayed_config.trigger_data.minutes_before_start == 60

    async def test_two_windows_are_two_subscriptions(self) -> None:
        # One subscription cannot carry two windows: the window decides which
        # Composio trigger gets registered.
        todo = _todo()
        windows = []
        for minutes in (60, 10):
            with _Harness(todo, [f"ti_{minutes}"]) as h:
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name="calendar_event_starting_soon",
                    conditions=[],
                    action=SubscriptionAction.NOTIFY,
                    trigger_data={"minutes_before_start": minutes},
                )
                windows.append(h.added)

        assert [w.composio_trigger_ids for w in windows] == [["ti_60"], ["ti_10"]]

    async def test_an_out_of_range_window_is_refused_with_a_readable_reason(self) -> None:
        # A raw pydantic traceback is not something the agent can correct from.
        with _Harness(_todo(), ["ti_cal"]) as h:
            with pytest.raises(SubscriptionError, match="Invalid configuration"):
                await register_subscription(
                    todo_id=TODO_ID,
                    user_id=USER_ID,
                    trigger_name="calendar_event_starting_soon",
                    conditions=[],
                    action=SubscriptionAction.NOTIFY,
                    trigger_data={"minutes_before_start": 5000},
                )
            h.register.assert_not_awaited()
        h.capture.assert_called_once_with(
            UserId(USER_ID),
            TodosSubscriptionFailed(
                trigger_name="calendar_event_starting_soon", reason="invalid_config"
            ),
        )


class _ResyncHarness:
    """Patches the repo + Composio seams a resync sweep touches, and records writes."""

    def __init__(self, todos: list[TodoDocument], register: list[str] | Exception):
        self.todos = todos
        self.register_result = register
        self.find_paused = AsyncMock(return_value=todos)
        self.find_active = AsyncMock(return_value=todos)
        self.register = AsyncMock()
        self.unregister = AsyncMock(return_value=True)
        self.resume = AsyncMock(return_value=None)

    def __enter__(self) -> "_ResyncHarness":
        if isinstance(self.register_result, Exception):
            self.register.side_effect = self.register_result
        else:
            self.register.return_value = self.register_result
        self._repo = patch(
            "app.services.triggers.subscription_service.todo_repository",
            find_paused_by_user_and_trigger=self.find_paused,
            find_active_by_user_and_trigger=self.find_active,
            resume_trigger_subscriptions=self.resume,
        )
        self._svc = patch(
            "app.services.triggers.subscription_service.TriggerService",
            register_triggers=self.register,
            unregister_triggers=self.unregister,
        )
        self._repo.start()
        self._svc.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._svc.stop()
        self._repo.stop()


# A reconnect of an account no watch here is limited to: it reaches the watches on every account.
EVERY_ACCOUNT = AccountScope(account_id=None, every_account=True)


def _paused_sub(**overrides: object) -> TriggerSubscription:
    return _subscription(status=TriggerSubscriptionStatus.PAUSED, **overrides)


class TestOneAccountsWatches:
    """An account's death or return reaches the watches limited to it, not another account's."""

    @staticmethod
    def _todo_watching(*subscriptions: TriggerSubscription) -> TodoDocument:
        return _todo(
            id="58afedd7697690e5ee20c00c", labels=[], trigger_subscriptions=list(subscriptions)
        )

    async def test_an_account_dying_pauses_only_its_own_watches_while_others_live(self) -> None:
        on_work = _subscription(id="s-work", account_id="acct_work")
        on_home = _subscription(id="s-home", account_id="acct_home")
        on_every = _subscription(id="s-any")
        pause = AsyncMock(return_value=None)
        with (
            patch(
                "app.services.triggers.subscription_service.todo_repository.find_active_by_user_and_trigger",
                AsyncMock(return_value=[self._todo_watching(on_work, on_home, on_every)]),
            ),
            patch(
                "app.services.triggers.subscription_service.todo_repository.pause_trigger_subscriptions",
                pause,
            ),
            patch(
                "app.services.triggers.subscription_service.record_todo_activity", AsyncMock()
            ) as activity,
        ):
            paused = await pause_subscriptions_for_trigger_names(
                USER_ID,
                {INSTANCE_TRIGGER},
                AccountScope(account_id="acct_work", every_account=False),
            )

        assert paused == 1
        pause.assert_awaited_once_with(
            "58afedd7697690e5ee20c00c", user_id=USER_ID, subscription_ids={"s-work"}
        )
        activity.assert_awaited_once_with(
            "58afedd7697690e5ee20c00c",
            USER_ID,
            TodoActivityEvent.WATCH_PAUSED,
            {"trigger": INSTANCE_TRIGGER, "reason": "account_disconnected"},
        )

    async def test_an_account_removed_for_good_ends_its_watches_on_active_and_paused_todos(
        self,
    ) -> None:
        active = self._todo_watching(
            _subscription(id="s-work", account_id="acct_work"),
            _subscription(id="s-home", account_id="acct_home"),
            _subscription(
                id="s-other-trigger", account_id="acct_work", trigger_name=ACCOUNT_TRIGGER
            ),
        )
        paused = _todo(
            id="3dc5a52edb221d081629862d",
            trigger_subscriptions=[_subscription(id="s-paused", account_id="acct_work")],
        )
        untouched = _todo(
            id="9f1c7a2b4d6e8a0c1b3d5f70",
            trigger_subscriptions=[_subscription(id="s-any")],
        )
        unregister = AsyncMock()
        with (
            patch(
                "app.services.triggers.subscription_service.todo_repository.find_active_by_user_and_trigger",
                AsyncMock(return_value=[active, untouched]),
            ) as find_active,
            patch(
                "app.services.triggers.subscription_service.todo_repository.find_paused_by_user_and_trigger",
                AsyncMock(return_value=[paused]),
            ) as find_paused,
            patch("app.services.triggers.subscription_service.unregister_subscription", unregister),
        ):
            ended = await remove_subscriptions_for_account(USER_ID, {INSTANCE_TRIGGER}, "acct_work")

        assert ended == 2
        find_active.assert_awaited_once_with(USER_ID, INSTANCE_TRIGGER)
        find_paused.assert_awaited_once_with(USER_ID, INSTANCE_TRIGGER)
        assert sorted((call.args, call.kwargs) for call in unregister.await_args_list) == sorted(
            [
                (
                    ("58afedd7697690e5ee20c00c", USER_ID, "s-work"),
                    {"reason": "the account it watched was removed"},
                ),
                (
                    ("3dc5a52edb221d081629862d", USER_ID, "s-paused"),
                    {"reason": "the account it watched was removed"},
                ),
            ]
        )

    async def test_an_account_nothing_watches_ends_no_todos(self) -> None:
        unregister = AsyncMock()
        with (
            patch(
                "app.services.triggers.subscription_service.todo_repository.find_active_by_user_and_trigger",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.triggers.subscription_service.todo_repository.find_paused_by_user_and_trigger",
                AsyncMock(return_value=[]),
            ),
            patch("app.services.triggers.subscription_service.unregister_subscription", unregister),
        ):
            ended = await remove_subscriptions_for_account(USER_ID, {INSTANCE_TRIGGER}, "acct_x")

        assert ended == 0
        unregister.assert_not_awaited()

    async def test_the_whole_integration_dying_pauses_the_watches_on_every_account(self) -> None:
        pause = AsyncMock(return_value=None)
        with (
            patch(
                "app.services.triggers.subscription_service.todo_repository.find_active_by_user_and_trigger",
                AsyncMock(
                    return_value=[
                        _todo(
                            id="58afedd7697690e5ee20c00c",
                            trigger_subscriptions=[_subscription(id="s-a")],
                        ),
                        _todo(
                            id="3dc5a52edb221d081629862d",
                            trigger_subscriptions=[_subscription(id="s-b", account_id="acct_work")],
                        ),
                    ]
                ),
            ),
            patch(
                "app.services.triggers.subscription_service.todo_repository.pause_trigger_subscriptions",
                pause,
            ),
            patch("app.services.triggers.subscription_service.record_todo_activity", AsyncMock()),
        ):
            paused = await pause_subscriptions_for_trigger_names(
                USER_ID,
                {INSTANCE_TRIGGER},
                AccountScope(account_id="acct_work", every_account=True),
            )

        assert paused == 2
        assert [(c.args[0], c.kwargs["subscription_ids"]) for c in pause.await_args_list] == [
            ("58afedd7697690e5ee20c00c", {"s-a"}),
            ("3dc5a52edb221d081629862d", {"s-b"}),
        ]

    async def test_a_watch_on_another_account_stays_paused_and_keeps_the_block(self) -> None:
        todo = _todo(
            id="58afedd7697690e5ee20c00c",
            labels=[BLOCKING_LABEL],
            trigger_subscriptions=[
                _paused_sub(id="s-work", account_id="acct_work"),
                _paused_sub(id="s-home", account_id="acct_home"),
            ],
        )
        with _ResyncHarness([todo], ["ti_new"]) as h:
            resynced = await resync_subscriptions_for_trigger_names(
                USER_ID,
                {INSTANCE_TRIGGER},
                AccountScope(account_id="acct_work", every_account=True),
            )

        assert resynced == 1
        # Only the returning account's watch resumes; whether the block lifts is the repository's call.
        h.resume.assert_awaited_once_with(
            "58afedd7697690e5ee20c00c", user_id=USER_ID, trigger_ids={"s-work": ["ti_new"]}
        )

    async def test_a_todo_without_the_dying_accounts_watch_does_not_end_the_pause(self) -> None:
        home_only = _todo(
            id="af26307a77ecab915a700065",
            labels=[],
            trigger_subscriptions=[_subscription(id="s-home", account_id="acct_home")],
        )
        work = _todo(
            id="d8f3e6e43aa16dc7af7dd3cc",
            labels=[],
            trigger_subscriptions=[_subscription(id="s-work", account_id="acct_work")],
        )
        pause = AsyncMock(return_value=None)
        with (
            patch(
                "app.services.triggers.subscription_service.todo_repository.find_active_by_user_and_trigger",
                AsyncMock(return_value=[home_only, work]),
            ),
            patch(
                "app.services.triggers.subscription_service.todo_repository.pause_trigger_subscriptions",
                pause,
            ),
            patch("app.services.triggers.subscription_service.record_todo_activity", AsyncMock()),
        ):
            paused = await pause_subscriptions_for_trigger_names(
                USER_ID,
                {INSTANCE_TRIGGER},
                AccountScope(account_id="acct_work", every_account=False),
            )

        assert paused == 1
        assert [c.args[0] for c in pause.await_args_list] == ["d8f3e6e43aa16dc7af7dd3cc"]

    async def test_a_todo_without_the_returning_accounts_watch_does_not_end_the_resume(
        self,
    ) -> None:
        home_only = _todo(
            id="af26307a77ecab915a700065",
            labels=[BLOCKING_LABEL],
            trigger_subscriptions=[_paused_sub(id="s-home", account_id="acct_home")],
        )
        work = _todo(
            id="d8f3e6e43aa16dc7af7dd3cc",
            labels=[BLOCKING_LABEL],
            trigger_subscriptions=[_paused_sub(id="s-work", account_id="acct_work")],
        )
        with _ResyncHarness([home_only, work], ["ti_new"]) as h:
            resynced = await resync_subscriptions_for_trigger_names(
                USER_ID,
                {INSTANCE_TRIGGER},
                AccountScope(account_id="acct_work", every_account=False),
            )

        assert resynced == 1
        assert [c.args[0] for c in h.resume.await_args_list] == ["d8f3e6e43aa16dc7af7dd3cc"]


class TestResyncSubscriptions:
    async def test_each_resumed_watch_is_on_its_todos_timeline(self, activity: AsyncMock) -> None:
        todos = [
            _todo(
                id="58afedd7697690e5ee20c00c",
                trigger_subscriptions=[_paused_sub(composio_trigger_ids=["a"])],
            ),
            _todo(
                id="3dc5a52edb221d081629862d",
                trigger_subscriptions=[_paused_sub(composio_trigger_ids=["b"])],
            ),
        ]
        with _ResyncHarness(todos, ["ti_new"]):
            await resync_subscriptions_for_trigger_names(USER_ID, {INSTANCE_TRIGGER}, EVERY_ACCOUNT)

        resumed = {"trigger": INSTANCE_TRIGGER, "reason": "account_reconnected"}
        assert [c.args for c in activity.await_args_list] == [
            ("58afedd7697690e5ee20c00c", USER_ID, TodoActivityEvent.WATCH_RESUMED, resumed),
            ("3dc5a52edb221d081629862d", USER_ID, TodoActivityEvent.WATCH_RESUMED, resumed),
        ]

    async def test_resyncs_each_paused_todo_and_repoints_its_ids(self) -> None:
        # A reconnect makes the old Composio instance ids stale. Every paused todo
        # on the trigger is re-registered, unblocked, and its stored ids repointed.
        todo_a = _todo(
            id="58afedd7697690e5ee20c00c",
            labels=[BLOCKING_LABEL, "keepme"],
            trigger_subscriptions=[_paused_sub(composio_trigger_ids=["ti_a_old"])],
        )
        todo_b = _todo(
            id="3dc5a52edb221d081629862d",
            labels=[BLOCKING_LABEL],
            trigger_subscriptions=[_paused_sub(composio_trigger_ids=["ti_b_old"])],
        )
        with _ResyncHarness([todo_a, todo_b], ["ti_new"]) as h:
            resynced = await resync_subscriptions_for_trigger_names(
                USER_ID, {INSTANCE_TRIGGER}, EVERY_ACCOUNT
            )

        assert resynced == 2
        # Paused todos were looked up for THIS user on THIS trigger — a swapped arg
        # resyncs the wrong person or the wrong trigger.
        assert last_await(h.find_paused).args == (USER_ID, INSTANCE_TRIGGER)

        # Both todos were resumed, each under its own id and user, on the new instance.
        assert [c.args for c in h.resume.await_args_list] == [
            ("58afedd7697690e5ee20c00c",),
            ("3dc5a52edb221d081629862d",),
        ]
        for call, todo in zip(h.resume.await_args_list, (todo_a, todo_b), strict=True):
            assert call.kwargs["user_id"] == USER_ID
            assert call.kwargs["trigger_ids"] == {todo.trigger_subscriptions[0].id: ["ti_new"]}

        # Re-registration is for THIS todo's identity.
        assert h.register.await_count == 2
        reg = h.register.await_args_list[0]
        assert reg.args[0] == USER_ID
        assert reg.args[1] == "58afedd7697690e5ee20c00c"
        assert reg.args[2] == INSTANCE_TRIGGER

        # The now-stale old id is released, excluded from its own refcount via todo_id.
        un = h.unregister.await_args_list[0]
        assert un.args[0] == USER_ID
        assert un.args[1] == INSTANCE_TRIGGER
        assert un.args[2] == ["ti_a_old"]
        assert un.kwargs["todo_id"] == "58afedd7697690e5ee20c00c"

    async def test_a_trigger_with_no_handler_is_skipped(self) -> None:
        # An unknown trigger name has no handler; the sweep must skip it rather than
        # query for paused todos and try to re-register a watch nothing can service.
        with _ResyncHarness([_todo(id="1469f7a6a58af892925517a6")], ["ti_new"]) as h:
            resynced = await resync_subscriptions_for_trigger_names(
                USER_ID, {"not_a_trigger"}, EVERY_ACCOUNT
            )

        assert resynced == 0
        h.find_paused.assert_not_awaited()
        h.register.assert_not_awaited()
        h.resume.assert_not_awaited()

    async def test_a_trigger_with_no_handler_does_not_end_the_sweep(self) -> None:
        # Set order is per-process, so the first trigger looked up is the handlerless one and
        # the second must still have its paused todo resynced (continue, not break).
        def paused_on(_user_id: str, trigger_name: str) -> list[TodoDocument]:
            sub = _paused_sub(trigger_name=trigger_name)
            return [
                _todo(
                    id="d2a7f86159077c84cd5a0bc4",
                    labels=[BLOCKING_LABEL],
                    trigger_subscriptions=[sub],
                )
            ]

        with (
            _ResyncHarness([], ["ti_new"]) as h,
            patch(
                "app.services.triggers.subscription_service.get_handler_by_name",
                side_effect=[None, Mock()],
            ),
        ):
            h.find_paused.side_effect = paused_on
            resynced = await resync_subscriptions_for_trigger_names(
                USER_ID, {ACCOUNT_TRIGGER, INSTANCE_TRIGGER}, EVERY_ACCOUNT
            )

        assert resynced == 1
        h.resume.assert_awaited_once()
        assert last_await(h.resume).args[0] == "d2a7f86159077c84cd5a0bc4"

    async def test_one_todos_failure_is_logged_and_the_rest_still_resync(self) -> None:
        # One broken re-register must not strand the others or the OAuth flow behind
        # them. The failure lands on the wide event with everything needed to find it.
        failing = _todo(id="ecc212cdfed2d9e95dd351b2", trigger_subscriptions=[_paused_sub()])
        surviving = _todo(
            id="d2a7f86159077c84cd5a0bc4",
            labels=[BLOCKING_LABEL],
            trigger_subscriptions=[_paused_sub()],
        )
        with _ResyncHarness([failing, surviving], ["ti_new"]) as h:
            h.register.side_effect = [RuntimeError("composio exploded"), ["ti_new"]]
            async with captured_wide_event() as event:
                resynced = await resync_subscriptions_for_trigger_names(
                    USER_ID, {INSTANCE_TRIGGER}, EVERY_ACCOUNT
                )

        assert resynced == 1
        # The failed todo was NOT resumed; only the surviving one was.
        h.resume.assert_awaited_once()
        assert last_await(h.resume).args[0] == "d2a7f86159077c84cd5a0bc4"

        (error,) = event["errors"]
        assert error["msg"] == "todo_subscription.resync_failed"
        assert error["todo_id"] == "ecc212cdfed2d9e95dd351b2"
        assert error["trigger_name"] == INSTANCE_TRIGGER
        assert error["error"] == "composio exploded"
        assert error["error_type"] == "RuntimeError"

    async def test_only_subscriptions_on_the_reconnected_trigger_are_touched(self) -> None:
        # A todo can watch several triggers. A reconnect of one must repoint only that
        # trigger's subscription and pass every other through byte-for-byte.
        other = _paused_sub(
            trigger_name=ACCOUNT_TRIGGER,
            resolution=SubscriptionResolution.ACCOUNT,
            composio_trigger_ids=[],
        )
        target = _paused_sub(trigger_name=INSTANCE_TRIGGER, composio_trigger_ids=["ti_old"])
        todo = _todo(
            id="33df1e3074c3e57588fc7d94",
            labels=[BLOCKING_LABEL],
            trigger_subscriptions=[other, target],
        )
        with _ResyncHarness([todo], ["ti_new"]) as h:
            resynced = await resync_subscriptions_for_trigger_names(
                USER_ID, {INSTANCE_TRIGGER}, EVERY_ACCOUNT
            )

        assert resynced == 1
        # Only the reconnected trigger's watch resumes; the other stays as it is.
        assert last_await(h.resume).kwargs["trigger_ids"] == {target.id: ["ti_new"]}
        # Only the reconnected trigger was re-registered.
        h.register.assert_awaited_once()
        assert last_await(h.register).args[2] == INSTANCE_TRIGGER

    async def test_nothing_paused_writes_nothing(self) -> None:
        with _ResyncHarness([], ["ti_new"]) as h:
            resynced = await resync_subscriptions_for_trigger_names(
                USER_ID, {INSTANCE_TRIGGER}, EVERY_ACCOUNT
            )

        assert resynced == 0
        h.register.assert_not_awaited()
        h.resume.assert_not_awaited()


class TestReregisterActiveSubscriptions:
    async def test_only_the_active_watches_on_the_trigger_are_rebuilt_and_repointed(self) -> None:
        active = _subscription(id="s-active", composio_trigger_ids=["ti_old"])
        paused = _paused_sub(id="s-paused", composio_trigger_ids=["ti_paused"])
        other = _subscription(id="s-other", trigger_name="github_pr_event")
        todo = _todo(id="58afedd7697690e5ee20c00c", trigger_subscriptions=[active, paused, other])
        second = _todo(
            id="3dc5a52edb221d081629862d", trigger_subscriptions=[_subscription(id="s-b")]
        )
        with _ResyncHarness([todo, second], ["ti_new"]) as h:
            outcome = await reregister_active_subscriptions(USER_ID, INSTANCE_TRIGGER)

        assert outcome == ResyncOutcome(
            moved=["58afedd7697690e5ee20c00c", "3dc5a52edb221d081629862d"]
        )
        assert last_await(h.find_active).args == (USER_ID, INSTANCE_TRIGGER)
        assert h.register.await_count == 2
        assert h.register.await_args_list[0].args[:3] == (
            USER_ID,
            "58afedd7697690e5ee20c00c",
            INSTANCE_TRIGGER,
        )
        assert h.resume.await_args_list[0].args == ("58afedd7697690e5ee20c00c",)
        assert h.resume.await_args_list[0].kwargs == {
            "user_id": USER_ID,
            "trigger_ids": {"s-active": ["ti_new"]},
        }
        assert h.unregister.await_args_list[0].args[:3] == (USER_ID, INSTANCE_TRIGGER, ["ti_old"])

    async def test_a_failed_store_is_reported_and_keeps_the_old_instance(self) -> None:
        failing = _todo(
            id="58afedd7697690e5ee20c00c",
            trigger_subscriptions=[_subscription(composio_trigger_ids=["ti_old"])],
        )
        fine = _todo(
            id="3dc5a52edb221d081629862d",
            trigger_subscriptions=[_subscription(composio_trigger_ids=["ti_b"])],
        )
        with _ResyncHarness([failing, fine], ["ti_new"]) as h:
            h.resume.side_effect = [RuntimeError("db down"), None]
            outcome = await reregister_active_subscriptions(USER_ID, INSTANCE_TRIGGER)

        assert outcome == ResyncOutcome(
            moved=["3dc5a52edb221d081629862d"], failed=["58afedd7697690e5ee20c00c"]
        )
        assert [c.args[2] for c in h.unregister.await_args_list] == [["ti_b"]]

    async def test_an_unchanged_instance_is_kept(self) -> None:
        todo = _todo(
            id="58afedd7697690e5ee20c00c",
            trigger_subscriptions=[_subscription(composio_trigger_ids=["ti_same"])],
        )
        with _ResyncHarness([todo], ["ti_same"]) as h:
            outcome = await reregister_active_subscriptions(USER_ID, INSTANCE_TRIGGER)

        assert outcome == ResyncOutcome(unchanged=["58afedd7697690e5ee20c00c"])
        h.unregister.assert_not_awaited()
