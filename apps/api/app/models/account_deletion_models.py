"""An account waiting to be erased."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.constants.account_deletion import DeletionSurface
from app.models.document_models import OwnedDocument
from app.models.field_types import Int32
from app.models.payment_models import PlanType


class AccountDeletionDocument(OwnedDocument):
    """One account waiting to be erased.

    plan, ended_subscription and connected_apps are what the account had when it asked: asking
    ends the subscription and disconnects the apps, and both screens and summary come after.
    """

    requested_at: datetime
    erase_after: datetime
    surface: DeletionSurface
    plan: PlanType
    ended_subscription: bool
    connected_apps: list[str] = Field(default_factory=list)
    attempts: Int32 = 0


class AccountDeletionUpdate(BaseModel):
    """No field is settable by update: a row moves only through the repository's claim and settle writes."""

    model_config = ConfigDict(extra="forbid")
