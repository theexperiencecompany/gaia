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

import hashlib
import json
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.constants.auth import WOS_SESSION_COOKIE
from app.db.redis import redis_cache
from app.models.user_models import AuthenticatedUser
from app.utils.local_auth_utils import LOCAL_SESSION_COOKIE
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


class QrUser(BaseModel):
    user_id: str
    email: str
    name: str = ""
    picture: str | None = None


class QrClaimResponse(BaseModel):
    token: str | None = None
    dev_user: str | None = None
    user: QrUser


@router.post("/qr", response_model=QrCreateResponse)
async def create_qr_login(
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
) -> QrCreateResponse:
    """Mint a one-time QR login code for the signed-in web user (shown in web chat)."""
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
    log.info("mobile qr login code claimed", user_id=str(data.get("user_id", "")))
    return QrClaimResponse(
        token=data.get("token"),
        dev_user=data.get("dev_user"),
        user=QrUser(
            user_id=str(data.get("user_id") or ""),
            email=str(data.get("email") or ""),
            name=str(data.get("name") or ""),
            picture=data.get("picture"),
        ),
    )
