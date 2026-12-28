"""Short-lived HMAC tokens that let sandbox code call the execute route.

Minted per bash invocation and delivered only into that command's process
env. The sandbox never holds user credentials; a token only names whose tools
the host may run, for a window bounded by the command's own timeout. Layered
limits on the route (budget, rate, audit) stand in for an approval gate on an
agent run's token; a connected app's token carries only its grant, which the
route reads live on every call, so a revoke or a narrowing lands on the script's
next call. See execute_client.py for the threat model.
"""

import base64
from datetime import UTC, datetime
import hashlib
import hmac
from typing import Self, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from app.config.settings import settings
from app.constants.chat import TemporaryChat
from app.constants.execute import SANDBOX_EXECUTE_TOKEN_SECRET_MIN_CHARS
from app.models.execute_models import AllowedEffect
from app.utils.errors import AppError


class SandboxRunGrant(BaseModel):
    """The run a sandbox token names, and whose it is: every token carries these."""

    user_id: str
    run_id: str


class SandboxRunClaims(SandboxRunGrant):
    """Any sandbox token as a run-only route reads it: claims beyond the run are ignored."""

    exp: int


class AppRun(BaseModel):
    """The connected-app grant an app's script runs under; the route reads the grant live on every call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    grant_id: str


class ExecuteGrant(SandboxRunGrant):
    """What one sandbox token lets a script do, and for which run."""

    model_config = ConfigDict(extra="forbid")

    stream_id: str | None = None
    workflow_id: str | None = None
    # The agent scope the call belongs to; None is the executor.
    subagent_id: str | None = None
    # Which sandbox instance the token was minted for — audit correlation; the
    # route cannot verify network origin, so this is a record, not a check.
    sandbox_id: str | None = None
    # The kind of temporary chat the command ran in, so its calls are held to it; None is ordinary.
    temporary: TemporaryChat | None = None
    # Minting agent tool space, confined as the in-graph proxy confines direct
    # calls; None is the executor space (whole registry).
    scoped_tool_names: list[str] | None
    # An agent run's reach, fixed at mint. None on an app's run, whose live grant decides, so
    # a release that required it refuses an app's token instead of reading it as GAIA's own.
    effect: AllowedEffect | None
    # Whether an agent run may only read from the user's connected apps. No default: a token
    # that says nothing must never read as one free to write.
    apps_read_only: bool
    # The outside app whose run_code minted the token; None is an agent run of GAIA's own.
    # No default: an app's token must never read as GAIA's own.
    app: AppRun | None

    @model_validator(mode="after")
    def _one_authority(self) -> Self:
        if (self.effect is None) == (self.app is None):
            raise ValueError("an agent run's token carries an effect, an app's carries its grant")
        return self


class SandboxExecuteClaims(ExecuteGrant, SandboxRunClaims):
    """A grant as the token carries it, with when it stops being valid."""


ClaimsT = TypeVar("ClaimsT", bound=SandboxRunClaims)


def _secret() -> bytes:
    secret: str | None = settings.SANDBOX_EXECUTE_TOKEN_SECRET
    if not secret:
        raise AppError(
            message="Sandbox execute tokens are not configured",
            why="SANDBOX_EXECUTE_TOKEN_SECRET is unset",
            fix=(
                "Set SANDBOX_EXECUTE_TOKEN_SECRET (min "
                f"{SANDBOX_EXECUTE_TOKEN_SECRET_MIN_CHARS} chars) to enable code mode"
            ),
            status_code=503,
        )
    return secret.encode()


def _epoch_now() -> int:
    # Unmutated: a naive now() reads as local time, so .timestamp() is the same epoch second.
    return int(datetime.now(UTC).timestamp())  # pragma: no mutate


def _sign(payload: bytes) -> str:
    return hmac.new(_secret(), payload, hashlib.sha256).hexdigest()


def mint_execute_token(grant: ExecuteGrant, *, ttl_seconds: int) -> str:
    """Sign grant into a token that expires ttl_seconds from now."""
    claims = SandboxExecuteClaims(**grant.model_dump(), exp=_epoch_now() + ttl_seconds)
    payload = base64.urlsafe_b64encode(
        # Unset fields stay out: a server still on the last release refuses a claim it does not know.
        claims.model_dump_json(exclude_defaults=True).encode()
    ).decode()
    return f"{payload}.{_sign(payload.encode())}"


def verify_sandbox_token(token: str, claims_model: type[ClaimsT]) -> ClaimsT:
    """Return the token's claims read as claims_model; raises 401 AppError on any tamper/expiry."""
    invalid = AppError(
        message="Invalid sandbox execute token",
        why="signature mismatch, malformed payload, or expired",
        fix="Re-run the bash command; each run mints a fresh short-lived token",
        status_code=401,
    )
    # Unmutated: minted payloads are urlsafe base64 (no "."), and an empty half
    # fails the HMAC below anyway, so rpartition and "and" reject the same tokens.
    payload, _, signature = token.partition(".")  # pragma: no mutate
    if not payload or not signature:  # pragma: no mutate
        raise invalid
    if not hmac.compare_digest(_sign(payload.encode()).encode(), signature.encode()):
        raise invalid
    try:
        claims = claims_model.model_validate_json(base64.urlsafe_b64decode(payload))
    except (ValidationError, ValueError):
        raise invalid from None
    if claims.exp < _epoch_now():
        raise invalid
    return claims


def claims_from_authorization(authorization: str, claims_model: type[ClaimsT]) -> ClaimsT:
    """Bearer claims for a sandbox-held token; raises 401 AppError without one."""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise AppError(
            message="Missing sandbox execute token",
            why="the route is token-authenticated; there is no session here",
            fix="Tokens are injected into bash runs as GAIA_EXECUTE_TOKEN; send "
            "'Authorization: Bearer <token>'",
            status_code=401,
        )
    return verify_sandbox_token(token, claims_model)
