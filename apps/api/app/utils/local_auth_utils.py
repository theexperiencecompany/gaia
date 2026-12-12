"""Local-auth session tokens for self-hosting.

A session is an HS256 JWT signed with the per-instance secret, carried in
the gaia session cookie as the twin of the WorkOS sealed-session cookie.
"""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import NamedTuple

import jwt
from pydantic import BaseModel, ConfigDict, ValidationError

from app.constants.auth import JWT_ALGORITHM
from app.constants.log_tags import LogTag
from app.db.repositories.local_credentials import local_credentials_repository
from app.db.repositories.users import user_repository
from app.models.user_models import AuthenticatedUser
from app.services.runtime.secrets_store import existing_instance_secret
from app.utils.auth_utils import build_user_context
from shared.py.wide_events import log

LOCAL_SESSION_COOKIE = "gaia_session"
SESSION_TTL_SECONDS = 30 * 24 * 3600

# Cached once per process so a request does not await the database for it; tests
# reset this attribute directly.
_resolved_secret: str | None = None


class SessionClaims(BaseModel):
    """The local-session JWT claims this module reads.

    Sub carries the user id and ver the password-bumpable token version, so a
    bump stops every older session verifying.
    """

    model_config = ConfigDict(extra="ignore")

    sub: str | None = None
    # Legacy tokens without ver read as 0.
    ver: int = 0


async def _session_secret() -> str | None:
    """Resolve the signing secret once per process; None before the first account created it."""
    global _resolved_secret
    if _resolved_secret is None:
        _resolved_secret = await existing_instance_secret()
    return _resolved_secret


async def issue_session_token(user_id: str, token_version: int) -> str:
    """Mint a session JWT for a user id, valid for the session TTL.

    The version embeds as ver and is checked on every request, so bumping it
    invalidates prior tokens; legacy tokens without ver read as zero.
    """
    secret = await _session_secret()
    if secret is None:
        raise RuntimeError("no instance secret to sign a session with; signup creates it")
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "exp": now + timedelta(seconds=SESSION_TTL_SECONDS),
        "iat": now,
        "ver": token_version,
    }
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


class _Session(NamedTuple):
    """Who a verified token names, and the token version it carries."""

    user_id: str
    version: int


def _decode_session(token: str, secret: str) -> _Session | None:
    """Return the session of a validly signed, unexpired token naming a user, else None."""
    try:
        claims = SessionClaims.model_validate(jwt.decode(token, secret, algorithms=[JWT_ALGORITHM]))
    except (jwt.PyJWTError, ValidationError):
        return None
    return _Session(claims.sub, claims.ver) if claims.sub else None


async def resolve_session_token(token: str) -> str | None:
    """Warm the secret cache, then verify a request-path token.

    Returns the user id, or None for an invalid, expired, or revoked token.
    """
    secret = await _session_secret()
    session = _decode_session(token, secret) if secret is not None else None
    if session is None:
        return None
    user_id = session.user_id
    # Version check — stateless JWTs are revoked by bumping
    # auth_credentials.token_version on password change.
    # Credential lookup is the revocation source.
    try:
        credential = await local_credentials_repository.get_by_user_id(user_id)
    except Exception as exc:
        # DB unavailable must not turn a revoked token valid. For legacy
        # ver-0 tokens we keep the old behaviour (they pre-date the version
        # field and may exist before any credential row), otherwise fail closed.
        log.warning(
            "local session version check failed — DB unavailable",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return user_id if session.version == 0 else None
    if credential is None:
        # No credential row: only honour legacy ver 0 tokens (pre-migration).
        return user_id if session.version == 0 else None
    if credential.disabled_at is not None:
        return None
    if session.version != credential.token_version:
        return None
    return user_id


class LocalSessionFailure(StrEnum):
    """Why a local session token was refused: a rejection, or a check that could not run."""

    INVALID_OR_EXPIRED = "invalid_or_expired_session"
    UNKNOWN_USER = "unknown_local_session_user"
    UNAVAILABLE = "local_session_check_unavailable"


async def authenticate_local_session(token: str) -> AuthenticatedUser | LocalSessionFailure:
    """Resolve a local session token to its account, for the HTTP middleware and WebSockets alike.

    A verification or lookup error is logged and refuses the token as UNAVAILABLE: a
    broken secret store or database must surface, never pass as a session or as a rejection.
    """
    try:
        user_id = await resolve_session_token(token)
    except Exception as e:
        log.error(
            f"{LogTag.API} local session verification error",
            auth_failure=type(e).__name__,
            error=str(e),
        )
        return LocalSessionFailure.UNAVAILABLE
    if not user_id:
        return LocalSessionFailure.INVALID_OR_EXPIRED

    try:
        user_data = await user_repository.get(user_id)
    except Exception as e:
        log.error(
            f"{LogTag.API} local session account lookup error",
            error_type=type(e).__name__,
            error=str(e),
        )
        return LocalSessionFailure.UNAVAILABLE
    if user_data is None:
        return LocalSessionFailure.UNKNOWN_USER
    return build_user_context(user_data, auth_provider="email")
