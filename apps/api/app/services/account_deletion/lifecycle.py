"""Asking for an account to be deleted, and taking that back.

A request locks the account in the transaction that records it and owes the rest (ending the
subscription, disconnecting apps, stopping work) to the outbox. A restore only deletes the
record: nothing else was paused, every entry point skips a locked account by asking
is_being_deleted (lock.py), so schedules carry on from their next occurrence.
"""

from datetime import UTC, datetime, timedelta

from app.config.feature_flags import FeatureFlag
from app.constants.account_deletion import DeletionSurface
from app.constants.auth import ACCOUNT_DELETION_GRACE_DAYS, InstanceRole
from app.constants.error_codes import (
    ACCOUNT_DELETION_UNAVAILABLE,
    ACCOUNT_ERASURE_STARTED,
    CANNOT_REMOVE_ADMIN,
)
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.account_deletion_models import AccountDeletionDocument
from app.models.outbox_models import (
    RETIRED_DELETION_TASKS,
    AccountDeletionTask,
    AccountDeletionWork,
    Owed,
)
from app.models.payment_models import PlanType
from app.models.user_models import AuthenticatedUser
from app.services.account_deletion.billing import dodo_subscriptions
from app.services.account_deletion.ends import connected_apps
from app.services.analytics_service import capture
from app.services.feature_flags import is_enabled
from app.services.payments.payment_service import payment_service
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.auth import AccountDeletionRequested, AccountRestored


async def deletion_available(user: AuthenticatedUser) -> bool:
    """Whether this person may delete their account: the feature is on for them and they do not run the instance."""
    if user.role is InstanceRole.ADMIN:
        return False
    return await is_enabled(FeatureFlag.ACCOUNT_DELETION, user.user_id)


async def request_deletion(user: AuthenticatedUser, surface: DeletionSurface) -> datetime:
    """Lock the account and return when it is erased; asking again keeps the first date."""
    if user.deletion is not None:
        return user.deletion.erase_after
    if user.role is InstanceRole.ADMIN:
        raise AppError(
            message="The administrator's account can't be deleted",
            why="This GAIA would have nobody left to run it",
            status_code=409,
            code=CANNOT_REMOVE_ADMIN,
        )
    if not await deletion_available(user):
        raise AppError(
            message="Account deletion isn't available yet",
            status_code=404,
            code=ACCOUNT_DELETION_UNAVAILABLE,
        )
    status = await payment_service.get_user_subscription_status(user.user_id)
    return await _open_deletion(user.user_id, surface, status.plan_type or PlanType.FREE)


@unit_of_work
async def _open_deletion(user_id: str, surface: DeletionSurface, plan: PlanType) -> datetime:
    now = datetime.now(UTC)
    deletion = AccountDeletionDocument(
        user_id=user_id,
        requested_at=now,
        erase_after=now + timedelta(days=ACCOUNT_DELETION_GRACE_DAYS),
        surface=surface,
        plan=plan,
        had_subscription=bool(await dodo_subscriptions(user_id)),
        connected_apps=[app.integration_id for app in await connected_apps(user_id)],
    )
    if not await account_deletion_repository.open(deletion):
        waiting = await account_deletion_repository.get(user_id)
        if waiting is None:
            raise RuntimeError("a deletion that blocked this one is gone")  # pragma: no mutate
        return waiting.erase_after
    await outbox_repository.add(
        [
            Owed(
                payload=AccountDeletionWork(user_id=user_id, requested_at=now, task=task),
                key=f"{user_id}:{now.isoformat()}:{task.value}",
            )
            for task in AccountDeletionTask
            if task not in RETIRED_DELETION_TASKS
        ],
        user_id=user_id,
    )
    await user_repository.refresh(user_id)

    async def captured() -> None:
        capture(UserId(user_id), AccountDeletionRequested(asked_on=surface.value, plan=plan.value))

    current_unit().after_commit(captured)
    return deletion.erase_after


@unit_of_work
async def restore_account(user_id: str) -> None:
    """Unlock the account; harmless when it is not waiting. 409 once erasing has started, or finished."""
    # Held against the erasure's last transaction, so a restore never reports an account that is gone.
    if not await user_repository.lock(user_id):
        raise _too_late()
    if await account_deletion_repository.withdraw(user_id):
        await user_repository.refresh(user_id)

        async def captured() -> None:
            capture(UserId(user_id), AccountRestored())

        current_unit().after_commit(captured)
        return
    if await account_deletion_repository.get(user_id) is not None:
        raise _too_late()


def _too_late() -> AppError:
    return AppError(
        message="It's too late to restore this account",
        why="We have already started deleting it",
        status_code=409,
        code=ACCOUNT_ERASURE_STARTED,
    )
