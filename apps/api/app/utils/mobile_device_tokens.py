"""Bearer tokens issued to a linked mobile device (one per mobile_devices row)."""

from __future__ import annotations

import hashlib
import secrets

MOBILE_DEVICE_TOKEN_PREFIX = "gmd_"  # nosec B105 -- a public token prefix, not a credential


def new_mobile_device_token() -> str:
    """Return a fresh device bearer token."""
    secret = secrets.token_urlsafe(32)  # pragma: no mutate -- None means 32 bytes too
    return f"{MOBILE_DEVICE_TOKEN_PREFIX}{secret}"


def hash_mobile_device_token(token: str) -> str:
    """Return the SHA-256 hex digest stored in mobile_devices.session_token_hash."""
    return hashlib.sha256(token.encode()).hexdigest()


def mobile_device_bearer(authorization: str | None) -> str | None:
    """Return the device token an Authorization header carries; None for any other credential."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization.removeprefix("Bearer ").strip()
    return token if is_mobile_device_token(token) else None


def is_mobile_device_token(token: str) -> bool:
    """Whether a bearer token is a mobile device token (never a WorkOS session)."""
    return token.startswith(MOBILE_DEVICE_TOKEN_PREFIX)
