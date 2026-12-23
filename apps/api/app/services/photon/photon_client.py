"""Photon (Spectrum) management API client.

Used for iMessage account linking on Photon's shared-number pool: a recipient
must be registered as a project user before Photon will deliver to them, and
registration assigns them their pool number. Runtime messaging is NOT done
here — the iMessage bot process owns that via the spectrum-ts SDK.
"""

from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config.settings import settings
from app.utils.errors import create_error
from app.utils.narrowing import is_json_object

SPECTRUM_API_BASE = "https://spectrum.photon.codes"
_REQUEST_TIMEOUT_SECONDS = 15.0
_SHARED_USER_TYPE = "shared"
_REGISTER_FAILURE = "Could not register your number for iMessage"
_UNREGISTER_FAILURE = "Could not disconnect your number from iMessage"
_RETRY_FIX = "verify the Photon project credentials and plan user limit, then retry"
#: ``why`` is read by the user. Which internal endpoint failed, with what
#: status and what provider body, belongs in the wide event instead.
_UPSTREAM_WHY = "The iMessage provider did not answer successfully"


class PhotonUser(BaseModel):
    id: str
    phoneNumber: str
    assignedPhoneNumber: str


class _ListedPhotonUser(PhotonUser):
    type: str


class _Envelope(BaseModel):
    """The {succeed, data} envelope every Photon management response is wrapped in."""

    succeed: object = None
    code: object = None
    message: object = None
    data: object = None


class _UserListing(BaseModel):
    """The data of a user listing: the users array."""

    users: object = None


_PhotonUserT = TypeVar("_PhotonUserT", bound=PhotonUser)


def _auth() -> tuple[str, str]:
    if not settings.SPECTRUM_PROJECT_ID or not settings.SPECTRUM_PROJECT_SECRET:
        raise create_error(
            message="iMessage is not configured",
            why="SPECTRUM_PROJECT_ID / SPECTRUM_PROJECT_SECRET are not set",
            fix="set the Photon project credentials in the API environment",
            status_code=501,
        )
    return (settings.SPECTRUM_PROJECT_ID, settings.SPECTRUM_PROJECT_SECRET)


async def _photon_request(
    method: str,
    path: str,
    failure_message: str,
    *,
    payload: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
) -> dict[str, object]:
    """Call the project-scoped Photon management API and unwrap its {succeed, data} envelope."""
    auth = _auth()
    url = f"{SPECTRUM_API_BASE}/projects/{auth[0]}{path}"
    try:
        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_SECONDS, auth=auth) as client:
            resp = await client.request(method, url, json=payload, params=params)
    except httpx.RequestError as exc:
        raise create_error(
            message=failure_message,
            why=_UPSTREAM_WHY,
            fix="check outbound network access to spectrum.photon.codes, then retry",
            status_code=502,
            upstream={
                "method": method,
                "path": path,
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
        ) from exc

    if not resp.is_success:
        raise create_error(
            message=failure_message,
            why=_UPSTREAM_WHY,
            fix=_RETRY_FIX,
            status_code=502,
            upstream={"method": method, "path": path, "status": resp.status_code},
        )

    try:
        body = resp.json()
    except ValueError as exc:
        raise create_error(
            message=failure_message,
            why=_UPSTREAM_WHY,
            fix=_RETRY_FIX,
            status_code=502,
            upstream={"method": method, "path": path, "reason": "non-JSON body"},
        ) from exc

    if not isinstance(body, dict):
        raise create_error(
            message=failure_message,
            why=_UPSTREAM_WHY,
            fix=_RETRY_FIX,
            status_code=502,
            upstream={"method": method, "path": path, "body_type": type(body).__name__},
        )

    envelope = _Envelope.model_validate(body)
    if envelope.succeed is not True:
        raise create_error(
            message=failure_message,
            why=_UPSTREAM_WHY,
            fix=_RETRY_FIX,
            status_code=502,
            upstream={
                "method": method,
                "path": path,
                "code": envelope.code,
                "message": envelope.message,
            },
        )

    data = envelope.data
    if not is_json_object(data):
        raise create_error(
            message=failure_message,
            why=_UPSTREAM_WHY,
            fix=_RETRY_FIX,
            status_code=502,
            upstream={"method": method, "path": path, "reason": "envelope carried no data object"},
        )
    return data


def _parse_user(model: type[_PhotonUserT], data: object, failure_message: str) -> _PhotonUserT:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise create_error(
            message=failure_message,
            why=_UPSTREAM_WHY,
            fix=_RETRY_FIX,
            status_code=502,
            upstream={"validation_errors": exc.errors(include_url=False)},
        ) from exc


async def register_shared_user(phone_number: str) -> PhotonUser:
    """Register the project user for a phone number (idempotent on Photon's side)."""
    data = await _photon_request(
        "POST",
        "/users/",
        _REGISTER_FAILURE,
        payload={"type": _SHARED_USER_TYPE, "phoneNumber": phone_number},
    )
    return _parse_user(PhotonUser, data, _REGISTER_FAILURE)


async def unregister_shared_user(phone_number: str) -> bool:
    """Delete the shared project user for a phone number; False when there is none to delete."""
    listing = await _photon_request(
        "GET",
        "/users/",
        _UNREGISTER_FAILURE,
        params={"type": _SHARED_USER_TYPE, "search": phone_number},
    )
    entries = _UserListing.model_validate(listing).users
    if not isinstance(entries, list):
        raise create_error(
            message=_UNREGISTER_FAILURE,
            why=_UPSTREAM_WHY,
            fix=_RETRY_FIX,
            status_code=502,
            upstream={"reason": "user listing carried no users array"},
        )

    users = [_parse_user(_ListedPhotonUser, entry, _UNREGISTER_FAILURE) for entry in entries]
    match = next(
        (u for u in users if u.phoneNumber == phone_number and u.type == _SHARED_USER_TYPE),
        None,
    )
    if match is None:
        return False

    await _photon_request("DELETE", f"/users/{match.id}/", _UNREGISTER_FAILURE)
    return True


def redirect_deep_link(photon_user_id: str) -> str:
    """Public Photon URL that 302s to the sms: deep link for the user's assigned number."""
    return f"{SPECTRUM_API_BASE}/users/{photon_user_id}/redirect"
