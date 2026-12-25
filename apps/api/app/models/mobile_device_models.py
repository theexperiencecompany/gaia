"""A phone linked to a GAIA account through Settings → Link mobile."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.device_token_models import PlatformType
from app.models.document_models import UserScopedDocument
from app.models.field_types import NonBlankStr


class PhoneIdentity(BaseModel):
    """What a phone says about itself, which Settings lists it by."""

    device_id: str = Field(min_length=1, max_length=128)
    device_name: str = Field(min_length=1, max_length=128)
    device_model: str | None = Field(default=None, max_length=128)
    platform: PlatformType
    os_version: str | None = Field(default=None, max_length=32)


class MobileDeviceDocument(UserScopedDocument):
    """One linked phone: its install id, display name, model and OS."""

    device_id: NonBlankStr
    name: str
    model: str | None = None
    platform: PlatformType = PlatformType.IOS
    os_version: str | None = None
    created_at: datetime
    last_seen_at: datetime | None = None
    updated_at: datetime
    session_token_hash: NonBlankStr


class MobileDeviceUpdate(BaseModel):
    """Fields a re-link refreshes on an existing phone."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    model: str | None = None
    os_version: str | None = None
    last_seen_at: datetime | None = None
    session_token_hash: str | None = None


class MobileDeviceLink(BaseModel):
    """One link request: the account, the phone and its freshly minted token hash."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    device_id: NonBlankStr
    name: str
    model: str | None = None
    platform: PlatformType = PlatformType.IOS
    os_version: str | None = None
    token_hash: NonBlankStr
