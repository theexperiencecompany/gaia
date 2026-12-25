"""Request and response bodies of a person deleting their own account."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ResponseModel


class DeleteAccountRequest(BaseModel):
    """The deliberate word, so no stray or replayed call deletes an account."""

    confirm: Literal["DELETE"] = Field(..., description="Always DELETE")


class AccountDeletionStarted(ResponseModel):
    """The account is locked; this is when it is erased."""

    erase_after: datetime = Field(..., description="When the account is erased for good")


class DeletionEnds(ResponseModel):
    """What of this person's a deletion ends, and what of it restoring brings back."""

    subscription: bool = Field(
        ..., description="Whether it stops a subscription GAIA can cancel from renewing"
    )
    pro_until: datetime | None = Field(
        None,
        description="When the days already paid for run out: restoring brings Pro back until then. "
        "Null when none are left",
    )
    apps: bool = Field(..., description="Whether it disconnects any app")
    apple_subscription: bool = Field(
        False, description="Whether Apple keeps charging until the person cancels it with Apple"
    )


class AccountDeletionStatus(ResponseModel):
    """What Settings needs to offer deletion, and the locked screen to name the date."""

    available: bool = Field(..., description="Whether this account can be deleted from Settings")
    grace_days: int = Field(..., description="Days between asking and the account being erased")
    ends: DeletionEnds
    erase_after: datetime | None = Field(
        None, description="When the account is erased for good, once its owner deleted it"
    )
