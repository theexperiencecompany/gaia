"""Provisioning the app learner: one tracked todo per paying user, watching app connects and hearing the one that provisioned it."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import time_machine

from app.agents.prompts.todo_prompts import APP_LEARNER_DESCRIPTION, APP_LEARNER_RUN_GUIDANCE
from app.constants.todos import (
    APP_LEARNER_EVENT_WINDOW,
    APP_LEARNER_RETRY_MARKER,
    APP_LEARNER_TITLE,
    MAX_NEXT_CHECK_AHEAD,
    WaitingOn,
)
from app.constants.triggers import INTEGRATION_CONNECTED_TRIGGER
from app.constants.workflows import WorkflowDelivery
from app.models.integration_event_models import IntegrationConnectedPayload
from app.models.todo_models import (
    ExternalRef,
    ExternalRefSource,
    TodoDocument,
    TodoResponse,
    TodoRunContext,
    TrackedTodoCreation,
)
from app.models.trigger_subscription_models import (
    RepeatCooldown,
    SubscriptionAction,
    TriggerSubscription,
)
from app.services.canvas_markdown import canvas_problems
from app.services.todos.app_learner import provision_app_learner
from app.services.todos.errors import ExternalRefTakenError
from app.services.todos.open_state import open_state_problems
from app.services.tracked_todo_service import starting_canvas
from app.workers.tasks.todo_run_prompt import external_ref_guidance
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import TodosAppLearnerProvisioned
from tests.helpers import captured_wide_event

MODULE = "app.services.todos.app_learner"
USER_ID = "507f1f77bcf86cd799439011"
LEARNER_ID = "66f838cc8829054e5f10e402"
WINNER_ID = "66f838cc8829054e5f10e499"
LEARNER_REF = ExternalRef(source=ExternalRefSource.APP_LEARNER, id="connected_apps")
NOW = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
CONTEXT = TodoRunContext()
CONNECTED = IntegrationConnectedPayload(
    integration_id="splitwise",
    integration_name="Splitwise",
    account_label="ada@example.com",
    reconnected=False,
)


def _learner(**overrides: object) -> TodoDocument:
    done = {"completed_at": NOW} if overrides.get("completed") else {}
    return TodoDocument.model_validate(
        {
            "id": LEARNER_ID,
            "user_id": USER_ID,
            "title": APP_LEARNER_TITLE,
            "external_ref": LEARNER_REF,
            **done,
            **overrides,
        }
    )


async def _provision() -> dict[str, object]:
    """Provision inside a real wide-event boundary; return its app_learner namespace."""
    async with captured_wide_event() as event:
        await provision_app_learner(USER_ID, CONNECTED)
    return event["app_learner"]


@pytest.fixture
def seams() -> Iterator[SimpleNamespace]:
    """Every call the provisioner makes; the repository holds whatever learner a test puts in it."""
    stored: dict[str, TodoDocument] = {}

    async def _create(*_args: object, **_kwargs: object) -> TrackedTodoCreation:
        stored[LEARNER_ID] = _learner()
        todo = TodoResponse(
            id=LEARNER_ID, user_id=USER_ID, title=APP_LEARNER_TITLE, created_at=NOW, updated_at=NOW
        )
        return TrackedTodoCreation(todo=todo, reopened=False)

    repo = MagicMock()
    repo.find_latest_by_external_ref = AsyncMock(return_value=None)
    repo.get = AsyncMock(side_effect=lambda todo_id, user_id: stored.get(todo_id))
    service = MagicMock()
    service.create_tracked_todo = AsyncMock(side_effect=_create)
    register = AsyncMock(return_value=(MagicMock(), MagicMock(), True))
    with (
        patch(f"{MODULE}.is_paid", AsyncMock(return_value=True)) as paid,
        patch(f"{MODULE}.todo_repository", repo),
        patch(f"{MODULE}.tracked_todo_service", service),
        patch(f"{MODULE}.register_subscription", register),
        patch(f"{MODULE}.dispatch_to_todo", AsyncMock(return_value=1)) as dispatch,
        patch(f"{MODULE}.capture") as capture,
        time_machine.travel(NOW, tick=False),
    ):
        yield SimpleNamespace(
            paid=paid,
            repo=repo,
            stored=stored,
            create=service.create_tracked_todo,
            register=register,
            dispatch=dispatch,
            capture=capture,
        )


class TestProvisionAppLearner:
    async def test_a_free_user_gets_no_learner(self, seams: SimpleNamespace) -> None:
        seams.paid.return_value = False

        assert (await _provision())["outcome"] == "skipped_unpaid"
        seams.paid.assert_awaited_once_with(USER_ID)
        seams.create.assert_not_awaited()
        seams.register.assert_not_awaited()
        seams.dispatch.assert_not_awaited()

    async def test_a_learner_the_user_completed_is_never_revived(
        self, seams: SimpleNamespace
    ) -> None:
        seams.repo.find_latest_by_external_ref.return_value = _learner(completed=True)

        assert (await _provision())["outcome"] == "stopped_by_user"
        seams.create.assert_not_awaited()
        seams.register.assert_not_awaited()
        seams.dispatch.assert_not_awaited()

    async def test_a_first_connect_opens_a_read_only_learner_reporting_to_the_brief(
        self, seams: SimpleNamespace
    ) -> None:
        await _provision()

        seams.repo.find_latest_by_external_ref.assert_awaited_once_with(USER_ID, LEARNER_REF)
        kwargs = seams.create.await_args.kwargs
        assert seams.create.await_args.args == (USER_ID, APP_LEARNER_TITLE)
        assert kwargs["description"] == APP_LEARNER_DESCRIPTION
        assert kwargs["external_ref"] == LEARNER_REF
        assert kwargs["delivery"] is WorkflowDelivery.BRIEF
        assert kwargs["reads_only_from_apps"] is True
        assert kwargs["reopen_completed"] is False
        assert (kwargs["schedule"].waiting_on, kwargs["schedule"].scheduled_at) == (
            WaitingOn.EVENT,
            NOW + MAX_NEXT_CHECK_AHEAD,
        )
        assert kwargs["initial_canvas"] == starting_canvas(APP_LEARNER_TITLE)
        seams.capture.assert_called_once_with(UserId(USER_ID), TodosAppLearnerProvisioned())

    async def test_a_lost_race_to_a_live_learner_uses_the_winners(
        self, seams: SimpleNamespace
    ) -> None:
        winner = _learner(id=WINNER_ID)
        seams.create.side_effect = ExternalRefTakenError(winner)
        seams.repo.get.side_effect = lambda todo_id, user_id: (
            winner if todo_id == WINNER_ID else None
        )

        await _provision()

        assert seams.register.await_args.kwargs["todo_id"] == WINNER_ID
        assert seams.repo.get.await_args.kwargs["user_id"] == USER_ID
        seams.capture.assert_not_called()

    async def test_a_lost_race_to_a_completed_learner_leaves_it_stopped(
        self, seams: SimpleNamespace
    ) -> None:
        seams.create.side_effect = ExternalRefTakenError(_learner(completed=True))

        assert (await _provision())["outcome"] == "stopped_by_user"
        seams.register.assert_not_awaited()
        seams.dispatch.assert_not_awaited()
        seams.capture.assert_not_called()

    async def test_the_first_schedule_is_one_a_tracked_todo_may_be_created_with(
        self, seams: SimpleNamespace
    ) -> None:
        """Regression: a first check due at exactly now was refused as a past next check."""
        await _provision()

        schedule = seams.create.await_args.kwargs["schedule"]
        doc = _learner().model_copy(update=schedule.model_dump(exclude_unset=True))
        assert open_state_problems(doc, NOW) == []

    async def test_the_learner_wakes_on_every_app_account_once_per_five_days(
        self, seams: SimpleNamespace
    ) -> None:
        await _provision()

        kwargs = seams.register.await_args.kwargs
        assert (kwargs["todo_id"], kwargs["user_id"]) == (LEARNER_ID, USER_ID)
        assert kwargs["trigger_name"] == INTEGRATION_CONNECTED_TRIGGER
        assert kwargs["action"] is SubscriptionAction.EXECUTE
        assert kwargs["conditions"] == []
        assert kwargs["repeat_cooldown"] == RepeatCooldown(
            key_fields=["integration_id", "gaia_account_id"],
            seconds=int(timedelta(days=5).total_seconds()),
        )
        assert kwargs["cooldown_seconds"] == int(APP_LEARNER_EVENT_WINDOW.total_seconds())

    async def test_the_connect_that_provisioned_it_is_offered_to_the_learners_watch(
        self, seams: SimpleNamespace
    ) -> None:
        """Regression: a first run scheduled beside the watch ran the learner twice when the connect's own event also reached the watch."""
        await _provision()

        seams.dispatch.assert_awaited_once_with(
            _learner(), INTEGRATION_CONNECTED_TRIGGER, None, CONNECTED.model_dump()
        )

    async def test_a_learner_gone_after_registration_fails_loud(
        self, seams: SimpleNamespace
    ) -> None:
        seams.repo.get.side_effect = [_learner(), None]

        with pytest.raises(LookupError, match=LEARNER_ID):
            await _provision()
        seams.dispatch.assert_not_awaited()

    async def test_a_learner_completed_by_the_reload_is_not_replayed(
        self, seams: SimpleNamespace
    ) -> None:
        """Completion landed while the watch was registering; the replay must not fire it."""
        seams.repo.get.side_effect = [_learner(), _learner(completed=True)]

        assert (await _provision())["outcome"] == "stopped_by_user"
        seams.register.assert_awaited_once()
        seams.dispatch.assert_not_awaited()

    async def test_the_replay_sees_the_watch_registration_just_stored(
        self, seams: SimpleNamespace
    ) -> None:
        """Registration replaces the stored document, so the replay must reload to see the watch."""
        watch = TriggerSubscription.model_validate(
            {
                "trigger_name": INTEGRATION_CONNECTED_TRIGGER,
                "action": SubscriptionAction.EXECUTE,
                "resolution": "account",
            }
        )

        async def _register(**_kwargs: object) -> tuple[object, object, bool]:
            seams.stored[LEARNER_ID] = seams.stored[LEARNER_ID].model_copy(
                update={"trigger_subscriptions": [watch]}
            )
            return watch, object(), True

        seams.register.side_effect = _register

        await _provision()

        dispatched = seams.dispatch.await_args.args[0]
        assert [w.id for w in dispatched.trigger_subscriptions] == [watch.id]

    async def test_an_open_learner_only_has_its_watch_made_sure_of(
        self, seams: SimpleNamespace
    ) -> None:
        seams.repo.find_latest_by_external_ref.return_value = seams.stored[LEARNER_ID] = _learner()

        await _provision()

        seams.create.assert_not_awaited()
        seams.capture.assert_not_called()
        assert seams.register.await_args.kwargs["todo_id"] == LEARNER_ID
        seams.dispatch.assert_awaited_once()

    async def test_a_learner_a_concurrent_provisioning_created_is_the_one_watched(
        self, seams: SimpleNamespace
    ) -> None:
        winner = seams.stored[WINNER_ID] = _learner(id=WINNER_ID)
        seams.create.side_effect = ExternalRefTakenError(winner)

        await _provision()

        seams.capture.assert_not_called()
        assert seams.register.await_args.kwargs["todo_id"] == winner.id

    async def test_a_learner_gone_mid_provisioning_fails_loud(self, seams: SimpleNamespace) -> None:
        seams.repo.get.side_effect = None
        seams.repo.get.return_value = None

        with pytest.raises(LookupError, match=LEARNER_ID):
            await _provision()
        assert seams.repo.get.await_args.kwargs["user_id"] == USER_ID
        seams.dispatch.assert_not_awaited()


def test_the_learners_starting_canvas_is_a_valid_canvas() -> None:
    assert canvas_problems(starting_canvas(APP_LEARNER_TITLE)) == []


def test_every_learner_run_follows_the_learner_contract() -> None:
    guidance = external_ref_guidance(_learner(), CONTEXT)

    assert guidance is not None
    assert APP_LEARNER_RUN_GUIDANCE.format(ref_id=LEARNER_REF.id) in guidance


class TestAnAccountThatCouldNotBeSavedIsReadAgain:
    """A learned-through line only says how far a pass got, so a failed save must say so on the line.

    A stale date alone would wait for a reconnect that may never come, and the periodic
    check would find nothing to do once every account had a line.
    """

    @staticmethod
    def _steps() -> tuple[str, str]:
        guidance = APP_LEARNER_RUN_GUIDANCE.format(ref_id=LEARNER_REF.id)
        learn = guidance.split("2. An account", 1)[0]
        checkpoint = guidance.split("4. Rewrite", 1)[1].split("5. Of all", 1)[0]
        return learn, checkpoint

    def test_the_run_selects_an_account_marked_for_retry(self) -> None:
        learn, _ = self._steps()

        assert f'ends "{APP_LEARNER_RETRY_MARKER}"' in learn

    def test_the_run_marks_the_line_when_a_fact_could_not_be_saved(self) -> None:
        _, checkpoint = self._steps()

        assert f'end the line "{APP_LEARNER_RETRY_MARKER}"' in checkpoint
        # And clears it once everything saved, so a good run stops being retried.
        assert f'drop any "{APP_LEARNER_RETRY_MARKER}"' in checkpoint

    def test_the_periodic_check_re_reads_an_account_whose_line_went_stale(self) -> None:
        learn, _ = self._steps()

        # Without this the 14-day check is a no-op: every account would already have a line.
        assert f"older than {MAX_NEXT_CHECK_AHEAD.days} days" in learn


def test_the_learner_reports_on_its_own_form_and_is_never_listed_as_work() -> None:
    assert ExternalRefSource.APP_LEARNER.owns_report_form
    assert ExternalRefSource.APP_LEARNER.stands_open
