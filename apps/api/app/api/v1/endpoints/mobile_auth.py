"""QR code login for the mobile app.

The web chat shows a QR whose link lands on the web `/connect-phone` page; that
page opens ``gaiamobile://auth/qr?code=...&api=...`` in the app. The code is a
single-use, short-lived (2 minutes) opaque token bound to the signed-in web
user: the create route stores it in Redis, and the phone's claim route consumes
it once with GETDEL.

- WorkOS / local-auth sessions: the claim returns the same session cookie value
  as a bearer token.
- Dev auth bypass (local sim stack): there is no session cookie, so the claim
  returns the bypass user's email; the app sends it as ``X-Dev-User``.
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.constants.auth import WOS_SESSION_COOKIE
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.models.device_token_models import PlatformType
from app.models.mobile_device_models import MobileDeviceLink
from app.models.user_models import AuthenticatedUser
from app.utils.local_auth_utils import LOCAL_SESSION_COOKIE
from app.utils.mobile_device_tokens import (
    hash_mobile_device_token,
    new_mobile_device_token,
)
from shared.py.wide_events import log

router = APIRouter(prefix="/mobile-auth", tags=["Mobile Auth"])

QR_CODE_BYTES = 24
QR_TTL_SECONDS = 120
QR_KEY_PREFIX = "mobile_qr_login:"
QR_CODE_MAX_LENGTH = 256


def _qr_key(code: str) -> str:
    """Hash the code so the Redis key never contains the bearer-like secret itself."""
    return f"{QR_KEY_PREFIX}{hashlib.sha256(code.encode()).hexdigest()}"


class QrCreateResponse(BaseModel):
    code: str
    expires_in: int


class QrClaimRequest(BaseModel):
    code: str
    # The phone's own identity, so the web Settings page can list it as linked.
    device_id: str | None = None
    device_name: str | None = None
    device_model: str | None = None
    platform: str | None = None
    os_version: str | None = None


class QrUser(BaseModel):
    user_id: str
    email: str
    name: str = ""
    picture: str | None = None


class QrClaimResponse(BaseModel):
    token: str | None = None
    dev_user: str | None = None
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


def _clean(value: str | None, limit: int) -> str | None:
    text = (value or "").strip()[:limit]
    return text or None


@router.post("/qr", response_model=QrCreateResponse)
async def create_qr_login(
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
) -> QrCreateResponse:
    """Mint a one-time QR login code for the signed-in web user (shown in web chat)."""
    log.set(operation="mobile_qr_create", user={"id": user.user_id})
    code = secrets.token_urlsafe(QR_CODE_BYTES)
    session_token = request.cookies.get(WOS_SESSION_COOKIE) or request.cookies.get(
        LOCAL_SESSION_COOKIE
    )
    payload = {
        "user_id": user.user_id,
        "email": user.email or "",
        "name": user.name or "",
        "picture": user.picture,
        "token": session_token,
        "dev_user": user.email if user.dev_bypass else None,
    }
    await redis_cache.client.setex(_qr_key(code), QR_TTL_SECONDS, json.dumps(payload))
    log.info("mobile qr login code created", user_id=user.user_id)
    return QrCreateResponse(code=code, expires_in=QR_TTL_SECONDS)


@router.post("/qr/claim", response_model=QrClaimResponse)
async def claim_qr_login(payload: QrClaimRequest) -> QrClaimResponse:
    """Consume a QR login code once and return the session the phone signs in with."""
    log.set(operation="mobile_qr_claim")
    code = payload.code.strip()
    if not code or len(code) > QR_CODE_MAX_LENGTH:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_qr_code",
                "message": "This QR code is not valid. Refresh it on the web and scan again.",
            },
        )
    raw = await redis_cache.client.getdel(_qr_key(code))
    if raw is None:
        raise HTTPException(
            status_code=410,
            detail={
                "code": "qr_code_expired",
                "message": "This QR code has expired or was already used. Refresh it on the web and scan again.",
            },
        )
    data = json.loads(raw)
    user_id = str(data.get("user_id", ""))
    log.info("mobile qr login code claimed", user_id=user_id)
    device_token = new_mobile_device_token()
    linked = await _record_linked_device(user_id, payload, hash_mobile_device_token(device_token))
    return QrClaimResponse(
        token=device_token if linked else data.get("token"),
        dev_user=None if linked else data.get("dev_user"),
        user=QrUser(
            user_id=user_id,
            email=str(data.get("email") or ""),
            name=str(data.get("name") or ""),
            picture=data.get("picture"),
        ),
    )


async def _record_linked_device(user_id: str, payload: QrClaimRequest, token_hash: str) -> bool:
    """Link the phone and store its bearer token hash so it can be revoked later."""
    if not user_id:
        return False
    device_id = _clean(payload.device_id, 128) or f"phone-{secrets.token_hex(6)}"
    platform = (
        PlatformType.ANDROID if payload.platform == PlatformType.ANDROID.value else PlatformType.IOS
    )
    try:
        await mobile_devices_repository.record_link(
            MobileDeviceLink(
                user_id=user_id,
                device_id=device_id,
                name=_clean(payload.device_name, 80) or "Phone",
                model=_clean(payload.device_model, 80),
                platform=platform,
                os_version=_clean(payload.os_version, 32),
                token_hash=token_hash,
            )
        )
        return True
    except Exception as e:
        log.warning(
            f"{LogTag.API} Linked mobile device was not recorded",
            error_type=type(e).__name__,
            error=str(e),
        )
        return False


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
    return QrUnlinkResponse(ok=True)
