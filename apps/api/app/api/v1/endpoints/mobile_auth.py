"""QR sign-in for the mobile app.

The web shows a QR holding a single-use code that lives two minutes in Redis. The phone
claims it once and gets its own bearer token, tied to its mobile_devices row, so unlinking
the phone on the web signs it out.
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.db.redis import redis_cache
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.models.device_token_models import PlatformType
from app.models.mobile_device_models import MobileDeviceLink
from app.models.user_models import AuthenticatedUser
from app.utils.mobile_device_tokens import (
    hash_mobile_device_token,
    new_mobile_device_token,
)
from shared.py.wide_events import log

router = APIRouter(prefix="/mobile-auth", tags=["Mobile Auth"])

QR_CODE_BYTES = 24
QR_TTL_SECONDS = 120
QR_KEY_PREFIX = "mobile_qr_login:"


def _qr_key(code: str) -> str:
    """Hash the code so the Redis key never contains the bearer-like secret itself."""
    return f"{QR_KEY_PREFIX}{hashlib.sha256(code.encode()).hexdigest()}"


class QrCreateResponse(BaseModel):
    code: str
    expires_in: int


class QrClaimRequest(BaseModel):
    """The scanned code and the phone's own identity, which Settings lists as linked."""

    code: str = Field(min_length=1, max_length=256)
    device_id: str = Field(min_length=1, max_length=128)
    device_name: str = Field(min_length=1, max_length=128)
    device_model: str | None = Field(default=None, max_length=128)
    platform: PlatformType
    os_version: str | None = Field(default=None, max_length=32)


class QrUser(BaseModel):
    user_id: str
    email: str
    name: str = ""
    picture: str | None = None


class QrClaimResponse(BaseModel):
    token: str
    user: QrUser


class QrDevice(BaseModel):
    id: str
    name: str
    model: str | None = None
    platform: str
    os_version: str | None = None
    linked_at: datetime
    last_seen_at: datetime | None = None


class QrDevicesResponse(BaseModel):
    devices: list[QrDevice]


class QrUnlinkResponse(BaseModel):
    ok: bool


@router.post("/qr", response_model=QrCreateResponse)
async def create_qr_login(
    user: AuthenticatedUser = Depends(get_current_user),
) -> QrCreateResponse:
    """Mint a one-time QR sign-in code for the signed-in web user."""
    log.set(operation="mobile_qr_create", user={"id": user.user_id})
    code = secrets.token_urlsafe(QR_CODE_BYTES)
    qr_user = QrUser(
        user_id=user.user_id,
        email=user.email or "",
        name=user.name or "",
        picture=user.picture,
    )
    await redis_cache.client.setex(_qr_key(code), QR_TTL_SECONDS, qr_user.model_dump_json())
    # The code signs a phone in: the record names whose it is, never the code.
    log.audit("mobile sign-in code issued", actor=user.user_id)
    return QrCreateResponse(code=code, expires_in=QR_TTL_SECONDS)


@router.post("/qr/claim", response_model=QrClaimResponse)
async def claim_qr_login(payload: QrClaimRequest) -> QrClaimResponse:
    """Consume a QR code once, link the phone and return the token it signs in with."""
    log.set(operation="mobile_qr_claim")
    raw = await redis_cache.client.getdel(_qr_key(payload.code))
    if raw is None:
        raise HTTPException(
            status_code=410,
            detail={
                "code": "qr_code_expired",
                "message": "This QR code has expired or was already used. Refresh it on the web and scan again.",
            },
        )
    user = QrUser.model_validate_json(raw)
    log.set(user={"id": user.user_id})
    token = new_mobile_device_token()
    await mobile_devices_repository.record_link(
        MobileDeviceLink(
            user_id=user.user_id,
            device_id=payload.device_id,
            name=payload.device_name,
            model=payload.device_model,
            platform=payload.platform,
            os_version=payload.os_version,
            token_hash=hash_mobile_device_token(token),
        )
    )
    log.audit("mobile device linked", actor=user.user_id, resource=payload.device_id)
    return QrClaimResponse(token=token, user=user)


@router.get("/devices", response_model=QrDevicesResponse)
async def list_mobile_devices(
    user: AuthenticatedUser = Depends(get_current_user),
) -> QrDevicesResponse:
    """Phones linked to the signed-in web account."""
    log.set(operation="mobile_devices_list", user={"id": user.user_id})
    devices = await mobile_devices_repository.list_devices(user.user_id)
    return QrDevicesResponse(
        devices=[
            QrDevice(
                id=device.id,
                name=device.name,
                model=device.model,
                platform=device.platform.value,
                os_version=device.os_version,
                linked_at=device.created_at,
                last_seen_at=device.last_seen_at,
            )
            for device in devices
        ]
    )


@router.delete("/devices/{device_id}", response_model=QrUnlinkResponse)
async def unlink_mobile_device(
    device_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
) -> QrUnlinkResponse:
    """Unlink a phone; its bearer token stops authenticating on the next request."""
    log.set(
        operation="mobile_device_unlink",
        user={"id": user.user_id},
        device_id=device_id,
    )
    deleted = await mobile_devices_repository.delete(device_id, user_id=user.user_id)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "device_not_found",
                "message": "That device is not linked to this account.",
            },
        )
    log.audit("mobile device unlinked", actor=user.user_id, resource=device_id)
    return QrUnlinkResponse(ok=True)
