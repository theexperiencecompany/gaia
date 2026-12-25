"""A person deleting their own account, and taking that back while the 14 days last."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.v1.dependencies.oauth_dependencies import get_account_holder
from app.api.v1.middleware.client_type import request_client_source
from app.constants.account_deletion import DeletionSurface
from app.constants.auth import ACCOUNT_DELETION_GRACE_DAYS
from app.constants.chat import ConversationSource
from app.models.user_models import AuthenticatedUser
from app.schemas.account_deletion import (
    AccountDeletionStarted,
    AccountDeletionStatus,
    DeleteAccountRequest,
)
from app.schemas.errors import error_responses
from app.services.account_deletion.ends import deletion_ends
from app.services.account_deletion.lifecycle import (
    deletion_available,
    request_deletion,
    restore_account,
)
from shared.py.wide_events import log

router = APIRouter(prefix="/deletion")


# evlog-map-disable-next-line audit -- read-only: whether this account may be deleted
@router.get("")
async def get_account_deletion(
    user: Annotated[AuthenticatedUser, Depends(get_account_holder)],
) -> AccountDeletionStatus:
    """Whether the caller may delete their account, and when it is erased if they already did."""
    log.set(user={"id": user.user_id}, operation="account_deletion_status")
    return AccountDeletionStatus(
        available=user.deletion is None and await deletion_available(user),
        grace_days=ACCOUNT_DELETION_GRACE_DAYS,
        ends=await deletion_ends(user.user_id),
        erase_after=user.deletion.erase_after if user.deletion else None,
    )


@router.post(
    "",
    responses=error_responses(
        {
            404: "Account deletion is switched off for this user",
            409: "The administrator's account can't be deleted",
        }
    ),
)
async def delete_account(
    _body: DeleteAccountRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_account_holder)],
) -> AccountDeletionStarted:
    """Lock the caller's account and erase it in 14 days; asking again answers the same date."""
    log.set(user={"id": user.user_id}, operation="delete_account")
    on_phone = request_client_source(request) is ConversationSource.MOBILE
    erase_after = await request_deletion(
        user, DeletionSurface.PHONE if on_phone else DeletionSurface.WEB
    )
    log.audit("account deletion requested", actor=user.user_id, erase_after=erase_after.isoformat())
    return AccountDeletionStarted(erase_after=erase_after)


@router.delete(
    "",
    status_code=204,
    responses=error_responses({409: "Erasing has started, so it is too late to restore"}),
)
async def restore_deleted_account(
    user: Annotated[AuthenticatedUser, Depends(get_account_holder)],
) -> None:
    """Take the deletion back and unlock the account; 409 once erasing has started."""
    log.set(user={"id": user.user_id}, operation="restore_account")
    await restore_account(user.user_id)
    log.audit("account restored", actor=user.user_id)
