"""Request schemas for the connected-apps consent and grant management API."""

from typing import Literal

from pydantic import BaseModel, Field

from app.models.connected_app_models import ConnectedAppAccess


class ApproveConsentRequest(BaseModel):
    """Approve a pending app connection; access may not exceed what the app was offered."""

    request_id: str = Field(min_length=1, max_length=128)
    access: ConnectedAppAccess


class NarrowConnectedAppRequest(BaseModel):
    """Make a connected app read-only; read is the only value, so widening is unrepresentable."""

    access: Literal[ConnectedAppAccess.READ]
