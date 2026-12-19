"""The pending authorize request, the user's consent decision, and the authorization code."""

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict

from app.constants.connected_apps import (
    CONNECTED_APP_CODE_PREFIX,
    CONNECTED_APP_CODE_TTL,
    CONNECTED_APP_PENDING_PREFIX,
    CONNECTED_APP_PENDING_TTL,
)
from app.db.redis import redis_cache
from app.decorators.entitlements import is_paid
from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppRegistration,
)
from app.services.analytics_service import capture
from app.services.connected_apps import clients, grants
from app.services.connected_apps.access import new_secret
from app.services.connected_apps.clients import ClientIdentity
from shared.py.analytics import UserId
from shared.py.analytics.catalog.connected_apps import ConnectedAppConsentDeclined
from shared.py.wide_events import log


class PendingAuthorization(BaseModel):
    """What an app asked for at /authorize, held in Redis until the user decides."""

    model_config = ConfigDict(frozen=True)

    client_id: str
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    code_challenge: str
    state: str | None
    offered: ConnectedAppAccess


class IssuedCode(BaseModel):
    """An authorization code's record, keyed by the code's digest; the code itself is never stored."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    client_id: str
    access: ConnectedAppAccess
    code_challenge: str
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    expires_at: float


@dataclass(frozen=True, slots=True)
class ConsentPrompt:
    """What the consent page shows: the app, what it asked for, and what approving would replace."""

    client_id: str
    identity: ClientIdentity
    offered: ConnectedAppAccess
    current_access: ConnectedAppAccess | None
    requires_upgrade: bool


class ConsentRequestExpired(Exception):
    """The request id is unknown, already decided, or past CONNECTED_APP_PENDING_TTL."""


class AccessNotOffered(Exception):
    """The user approved more than the app asked for."""


async def open_consent(pending: PendingAuthorization) -> str:
    """Hold an app's request under a fresh unguessable id for CONNECTED_APP_PENDING_TTL; return the id."""
    request_id = new_secret()
    await redis_cache.client.setex(
        _pending_key(request_id),
        int(CONNECTED_APP_PENDING_TTL.total_seconds()),
        pending.model_dump_json(),
    )
    return request_id


async def consent_prompt(request_id: str, user_id: str) -> ConsentPrompt:
    """Describe a pending request to the signed-in user without consuming it.

    Raises ConsentRequestExpired for an unknown or decided request, and when the app's
    registration has gone since it asked.
    """
    pending = await _pending(request_id)
    client = await clients.get_client(pending.client_id)
    if client is None:
        raise ConsentRequestExpired
    current = await grants.live_grant_for_app(user_id, pending.client_id)
    return ConsentPrompt(
        client_id=client.client_id,
        identity=clients.client_identity(client, pending.redirect_uri),
        offered=pending.offered,
        current_access=None if current is None else ConnectedAppAccess.of(current.scopes),
        requires_upgrade=not await is_paid(user_id),
    )


async def approve(request_id: str, user_id: str, access: ConnectedAppAccess) -> str:
    """Mint a single-use code for this user, consume the request, return the app's redirect URL.

    No grant is created here: the grant and its refresh token are born at the code exchange,
    so an abandoned flow leaves the user's live connection untouched. Raises
    ConsentRequestExpired and AccessNotOffered (the request then stays open).
    """
    pending = await _pending(request_id)
    if access.can_write and not pending.offered.can_write:
        raise AccessNotOffered
    code = new_secret()
    issued = IssuedCode(
        user_id=user_id,
        client_id=pending.client_id,
        access=access,
        code_challenge=pending.code_challenge,
        redirect_uri=pending.redirect_uri,
        redirect_uri_provided_explicitly=pending.redirect_uri_provided_explicitly,
        expires_at=(datetime.now(UTC) + CONNECTED_APP_CODE_TTL).timestamp(),
    )
    # The code is stored before the request is consumed, so a failed write leaves it open to retry;
    # a code whose request another decision consumed first is withdrawn, never delivered.
    await redis_cache.client.setex(
        _code_key(code), int(CONNECTED_APP_CODE_TTL.total_seconds()), issued.model_dump_json()
    )
    if await redis_cache.client.getdel(_pending_key(request_id)) is None:
        await redis_cache.client.delete(_code_key(code))
        raise ConsentRequestExpired
    log.audit(
        "connected app consent approved",
        actor=user_id,
        resource=pending.client_id,
        access=access.value,
    )
    return _redirect(pending.redirect_uri, code=code, state=pending.state)


async def decline(request_id: str, user_id: str) -> str:
    """Consume the request; return the redirect URL carrying error=access_denied and the app's state."""
    pending = await _consume(request_id)
    log.audit("connected app consent declined", actor=user_id, resource=pending.client_id)
    capture(
        UserId(user_id),
        ConnectedAppConsentDeclined(
            registration=ConnectedAppRegistration.of(pending.client_id).value
        ),
    )
    return _redirect(pending.redirect_uri, error="access_denied", state=pending.state)


async def redeem_code(code: str) -> IssuedCode | None:
    """Consume a code: a second redemption, or one after CONNECTED_APP_CODE_TTL, is None."""
    raw = await redis_cache.client.getdel(_code_key(code))
    return None if raw is None else IssuedCode.model_validate_json(raw)


def _pending_key(request_id: str) -> str:
    return f"{CONNECTED_APP_PENDING_PREFIX}{request_id}"


def _code_key(code: str) -> str:
    return f"{CONNECTED_APP_CODE_PREFIX}{hashlib.sha256(code.encode()).hexdigest()}"


async def _pending(request_id: str) -> PendingAuthorization:
    raw = await redis_cache.client.get(_pending_key(request_id))
    if raw is None:
        raise ConsentRequestExpired
    return PendingAuthorization.model_validate_json(raw)


async def _consume(request_id: str) -> PendingAuthorization:
    raw = await redis_cache.client.getdel(_pending_key(request_id))
    if raw is None:
        raise ConsentRequestExpired
    return PendingAuthorization.model_validate_json(raw)


def _redirect(redirect_uri: str, **params: str | None) -> str:
    parts = urlsplit(redirect_uri)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.extend((name, value) for name, value in params.items() if value is not None)
    return urlunsplit(parts._replace(query=urlencode(query)))
