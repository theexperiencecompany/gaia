"""Send the high-priority FCM data message that wakes a sleeping Android device.

The bridge app's tunnel is the primary channel; this is the recovery path for a
phone whose process the OS froze or killed. FCM is only a knock on the door —
the app starts its foreground service, reconnects, and the real work still goes
down the WebSocket.

Configuration is the service-account JSON itself in
FIREBASE_SERVICE_ACCOUNT_JSON so a self-host deployment pastes a secret
instead of shipping a file. Without it, wake is disabled and callers fall back
to reporting the device unreachable.
"""

from __future__ import annotations

import asyncio
import json

import google.auth.transport.requests
from google.oauth2 import service_account
import httpx
from pydantic import BaseModel, ValidationError

from app.config.settings import settings
from app.constants.device_bridge import (
    DEVICE_WAKE_MESSAGE_TTL_SECONDS,
    FRAME_WAKE,
    WAKE_PROVIDER_FCM,
)
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

_FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_FCM_SEND_URL = "https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"


class WakeNotConfigured(RuntimeError):
    """No Firebase service account is configured, so wake cannot be sent."""


class WakeDeliveryError(RuntimeError):
    """FCM rejected the message or could not be reached."""


def is_configured() -> bool:
    """Whether a Firebase service account is present in the environment."""
    return bool(settings.FIREBASE_SERVICE_ACCOUNT_JSON)


async def _access_token(credentials: service_account.Credentials) -> str:
    """Refresh the service-account credential off the event loop, return its bearer token."""
    request = google.auth.transport.requests.Request()
    await asyncio.to_thread(credentials.refresh, request)
    token = credentials.token
    if not isinstance(token, str) or not token:
        raise WakeDeliveryError("Firebase service account returned no access token")
    return token


async def send_wake(token: str) -> None:
    """Send the wake data message to one FCM registration token.

    Raises:
        WakeNotConfigured: no service account is configured.
        WakeDeliveryError: FCM rejected the message or the network failed.
    """
    raw_credentials = settings.FIREBASE_SERVICE_ACCOUNT_JSON
    if not raw_credentials:
        raise WakeNotConfigured("FIREBASE_SERVICE_ACCOUNT_JSON is not set")

    try:
        credentials = service_account.Credentials.from_service_account_info(
            _load_service_account(raw_credentials), scopes=[_FCM_SCOPE]
        )
    except (ValueError, KeyError) as e:
        raise WakeNotConfigured(
            "FIREBASE_SERVICE_ACCOUNT_JSON is not a valid service-account document"
        ) from e

    project_id = credentials.project_id
    if not project_id:
        raise WakeNotConfigured("Firebase service account is missing project_id")

    access_token = await _access_token(credentials)
    payload = {
        "message": {
            "token": token,
            "data": {"t": FRAME_WAKE, "provider": WAKE_PROVIDER_FCM},
            "android": {
                "priority": "high",
                "ttl": f"{DEVICE_WAKE_MESSAGE_TTL_SECONDS}s",
            },
        }
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            _FCM_SEND_URL.format(project_id=project_id),
            headers={"Authorization": f"Bearer {access_token}"},
            json=payload,
        )

    if response.is_success:
        log.info(f"{LogTag.API} Device wake sent")
        return

    reason = _fcm_error_reason(response)
    log.warning(f"{LogTag.API} Device wake rejected", status=response.status_code, reason=reason)
    raise WakeDeliveryError(f"FCM rejected the wake message: {reason}")


def _load_service_account(raw: str) -> dict[str, object]:
    """Parse the configured JSON document (a JSON string), not a file path."""
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise ValueError("service account JSON must be an object")
    return document


class _FcmError(BaseModel):
    status: str | None = None
    message: str | None = None


class _FcmErrorBody(BaseModel):
    """FCM's error response; only the fields a failure reason reads."""

    error: _FcmError | None = None


def _fcm_error_reason(response: httpx.Response) -> str:
    """Extract FCM's error status from a failed send, tolerating a body that is not FCM's error JSON."""
    try:
        error = _FcmErrorBody.model_validate_json(response.content).error
    except ValidationError:
        return response.text[:200] or f"HTTP {response.status_code}"
    if error is None or not (error.status or error.message):
        return f"HTTP {response.status_code}"
    return f"{error.status}: {error.message}" if error.status else str(error.message)
