"""Signing in on a phone: however it is done, the phone ends up with a token of its own.

A phone's token is tied to its mobile_devices row, so the web lists the phone and unlinking
it there signs it out. It gets one by claiming the QR code the web shows, which holds a
single-use code that lives two minutes in Redis, or by trading in the session an Apple or
Google sign-in gave it.
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.db.redis import redis_cache
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.models.device_token_models import PlatformType
from app.models.mobile_device_models import MobileDeviceLink
from app.models.user_models import AuthenticatedUser
from app.schemas.errors import error_responses
from app.services.mobile_device_service import unlink_phone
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
    """A fresh sign-in code for the web to show, and how many seconds it lives."""

    code: str
    expires_in: int


class PhoneIdentity(BaseModel):
    """What a phone says about itself, which Settings lists it by."""

    device_id: str = Field(min_length=1, max_length=128)
    device_name: str = Field(min_length=1, max_length=128)
    device_model: str | None = Field(default=None, max_length=128)
    platform: PlatformType
    os_version: str | None = Field(default=None, max_length=32)


class QrClaimRequest(PhoneIdentity):
    """The scanned code and the phone that scanned it."""

    code: str = Field(min_length=1, max_length=256)


class PhoneLinkResponse(BaseModel):
    """The token the phone signs in with from now on."""

    token: str


class QrUser(BaseModel):
    """The account a code signs in to, as kept in Redis and returned to the phone."""

    user_id: str
    email: str
    name: str = ""
    picture: str | None = None


class QrClaimResponse(BaseModel):
    """The phone's own token and the account it is signed in to."""

    token: str
    user: QrUser


class QrDevice(BaseModel):
    """One linked phone, as Settings lists it."""

    id: str
    name: str
    model: str | None = None
    platform: str
    os_version: str | None = None
    linked_at: datetime
    last_seen_at: datetime | None = None


class QrDevicesResponse(BaseModel):
    """The user's linked phones."""

    devices: list[QrDevice]


class QrUnlinkResponse(BaseModel):
    """Whether the phone was unlinked."""

    ok: bool


@router.post("/qr", response_model=QrCreateResponse)
async def create_qr_login(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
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


@router.post("/qr/claim", response_model=QrClaimResponse, responses=error_responses({410: "Gone"}))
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
    token = await _link_phone(user.user_id, payload)
    log.audit("phone linked", actor=user.user_id, resource=payload.device_id, mode="qr")
    return QrClaimResponse(token=token, user=user)


@router.post("/link")
async def link_signed_in_phone(
    phone: PhoneIdentity,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> PhoneLinkResponse:
    """Link the phone an Apple or Google sign-in was made on and return the token it signs in with."""
    log.set(operation="mobile_phone_link", user={"id": user.user_id})
    token = await _link_phone(user.user_id, phone)
    log.audit("phone linked", actor=user.user_id, resource=phone.device_id, mode="provider")
    return PhoneLinkResponse(token=token)


async def _link_phone(user_id: str, phone: PhoneIdentity) -> str:
    """Record the phone as the user's and return its new token; only the token's hash is kept."""
    token = new_mobile_device_token()
    await mobile_devices_repository.record_link(
        MobileDeviceLink(
            user_id=user_id,
            device_id=phone.device_id,
            name=phone.device_name,
            model=phone.device_model,
            platform=phone.platform,
            os_version=phone.os_version,
            token_hash=hash_mobile_device_token(token),
        )
    )
    return token


@router.get("/devices", response_model=QrDevicesResponse)
async def list_mobile_devices(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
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


@router.delete(
    "/devices/{device_id}",
    response_model=QrUnlinkResponse,
    responses=error_responses({404: "Not Found"}),
)
async def unlink_mobile_device(
    device_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> QrUnlinkResponse:
    """Unlink a phone: its bearer token and its pushes stop at once."""
    log.set(
        operation="mobile_device_unlink",
        user={"id": user.user_id},
        device_id=device_id,
    )
    if not await unlink_phone(device_id, user.user_id):
        raise HTTPException(
            status_code=404,
            detail={
                "code": "device_not_found",
                "message": "That device is not linked to this account.",
            },
        )
    log.audit("mobile device unlinked", actor=user.user_id, resource=device_id)
    return QrUnlinkResponse(ok=True)
