"""Asking for a deletion and taking it back: who may, what is recorded, owed and announced."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
import time_machine

from app.config.feature_flags import FeatureFlag
from app.constants.account_deletion import DeletionSurface
from app.constants.auth import InstanceRole
from app.models.account_deletion_models import AccountDeletionDocument
from app.models.outbox_models import AccountDeletionTask, AccountDeletionWork, Owed
from app.models.payment_models import PlanType, UserSubscriptionStatus
from app.models.user_models import AccountDeletionState
from app.services.account_deletion import lifecycle
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.auth import AccountDeletionRequested, AccountRestored
from tests.conftest import FAKE_USER
from tests.helpers import last_await

UID = FAKE_USER.user_id
NOW = datetime(2026, 12, 24, 9, tzinfo=UTC)
ERASED = NOW + timedelta(days=14)

pytestmark = pytest.mark.unit


@pytest.fixture
def seams() -> Iterator[SimpleNamespace]:
    plan = UserSubscriptionStatus(user_id=UID, plan_type=PlanType.PRO)
    deletions = SimpleNamespace(
        open=AsyncMock(return_value=True),
        get=AsyncMock(return_value=None),
        withdraw=AsyncMock(return_value=True),
    )
    users = SimpleNamespace(lock=AsyncMock(return_value=True), refresh=AsyncMock())
    outbox = SimpleNamespace(add=AsyncMock())
    with (
        patch.object(lifecycle, "account_deletion_repository", deletions),
        patch.object(lifecycle, "user_repository", users),
        patch.object(lifecycle, "outbox_repository", outbox),
        patch.object(lifecycle, "is_enabled", AsyncMock(return_value=True)) as flag,
        patch.object(
            lifecycle.payment_service, "get_user_subscription_status", AsyncMock(return_value=plan)
        ) as status,
        patch.object(lifecycle, "dodo_subscriptions", AsyncMock(return_value=["sub"])) as billed,
        patch.object(
            lifecycle,
            "connected_apps",
            AsyncMock(return_value=[SimpleNamespace(integration_id="gmail")]),
        ) as apps,
        patch.object(lifecycle, "capture", MagicMock()) as capture,
        time_machine.travel(NOW, tick=False),
    ):
        yield SimpleNamespace(
            deletions=deletions,
            users=users,
            outbox=outbox,
            flag=flag,
            status=status,
            billed=billed,
            apps=apps,
            capture=capture,
        )


async def test_asking_records_what_the_account_had_and_owes_every_task(
    seams: SimpleNamespace,
) -> None:
    assert await lifecycle.request_deletion(FAKE_USER, DeletionSurface.PHONE) == ERASED

    seams.flag.assert_awaited_once_with(FeatureFlag.ACCOUNT_DELETION, UID)
    for read in (seams.status, seams.billed, seams.apps):
        read.assert_awaited_once_with(UID)
    assert last_await(seams.deletions.open).args[0] == AccountDeletionDocument(
        user_id=UID,
        requested_at=NOW,
        erase_after=ERASED,
        surface=DeletionSurface.PHONE,
        plan=PlanType.PRO,
        had_subscription=True,
        connected_apps=["gmail"],
    )
    assert seams.outbox.add.await_args == call(
        [
            Owed(
                payload=AccountDeletionWork(user_id=UID, requested_at=NOW, task=task),
                key=f"{UID}:{NOW.isoformat()}:{task.value}",
            )
            for task in AccountDeletionTask
            if task is not AccountDeletionTask.LEAVE_MARKETING
        ],
        user_id=UID,
    )
    seams.users.refresh.assert_awaited_once_with(UID)
    seams.capture.assert_called_once_with(
        UserId(UID), AccountDeletionRequested(asked_on="phone", plan="pro")
    )


async def test_a_person_with_no_plan_leaves_as_free(seams: SimpleNamespace) -> None:
    seams.status.return_value = UserSubscriptionStatus(user_id=UID, plan_type=None)
    await lifecycle.request_deletion(FAKE_USER, DeletionSurface.WEB)
    assert last_await(seams.deletions.open).args[0].plan is PlanType.FREE


async def test_a_request_that_loses_to_another_answers_its_date_and_owes_nothing(
    seams: SimpleNamespace,
) -> None:
    first = NOW + timedelta(days=13)
    seams.deletions.open.return_value = False
    seams.deletions.get.return_value = SimpleNamespace(erase_after=first)

    assert await lifecycle.request_deletion(FAKE_USER, DeletionSurface.WEB) == first

    seams.deletions.get.assert_awaited_once_with(UID)
    seams.outbox.add.assert_not_awaited()
    seams.capture.assert_not_called()


async def test_a_locked_account_asking_again_changes_nothing(seams: SimpleNamespace) -> None:
    locked = FAKE_USER.model_copy(update={"deletion": AccountDeletionState(erase_after=ERASED)})
    assert await lifecycle.request_deletion(locked, DeletionSurface.WEB) == ERASED
    seams.deletions.open.assert_not_awaited()


async def test_the_administrator_is_refused_and_never_offered_it(seams: SimpleNamespace) -> None:
    admin = FAKE_USER.model_copy(update={"role": InstanceRole.ADMIN})
    assert await lifecycle.deletion_available(admin) is False
    with pytest.raises(AppError) as refused:
        await lifecycle.request_deletion(admin, DeletionSurface.WEB)
    assert refused.value.to_dict() == {
        "message": "The administrator's account can't be deleted",
        "why": "This GAIA would have nobody left to run it",
        "code": "cannot_remove_admin",
    }
    assert refused.value.status_code == 409
    seams.deletions.open.assert_not_awaited()


async def test_switched_off_nothing_is_recorded(seams: SimpleNamespace) -> None:
    seams.flag.return_value = False
    with pytest.raises(AppError) as refused:
        await lifecycle.request_deletion(FAKE_USER, DeletionSurface.WEB)
    assert refused.value.to_dict() == {
        "message": "Account deletion isn't available yet",
        "code": "account_deletion_unavailable",
    }
    assert refused.value.status_code == 404
    seams.deletions.open.assert_not_awaited()


async def test_restoring_unlocks_and_says_so_once(seams: SimpleNamespace) -> None:
    await lifecycle.restore_account(UID)

    for asked in (seams.users.lock, seams.deletions.withdraw, seams.users.refresh):
        asked.assert_awaited_once_with(UID)
    seams.capture.assert_called_once_with(UserId(UID), AccountRestored())


async def test_restoring_an_account_that_is_not_waiting_is_harmless(seams: SimpleNamespace) -> None:
    seams.deletions.withdraw.return_value = False
    await lifecycle.restore_account(UID)
    seams.deletions.get.assert_awaited_once_with(UID)
    seams.users.refresh.assert_not_awaited()
    seams.capture.assert_not_called()


@pytest.mark.parametrize("gone", [True, False], ids=["already erased", "being erased"])
async def test_too_late_to_restore(gone: bool, seams: SimpleNamespace) -> None:
    seams.users.lock.return_value = not gone
    seams.deletions.withdraw.return_value = False
    seams.deletions.get.return_value = SimpleNamespace(erase_after=NOW)

    with pytest.raises(AppError) as refused:
        await lifecycle.restore_account(UID)

    assert refused.value.to_dict() == {
        "message": "It's too late to restore this account",
        "why": "We have already started deleting it",
        "code": "account_erasure_started",
    }
    assert refused.value.status_code == 409
    seams.capture.assert_not_called()
