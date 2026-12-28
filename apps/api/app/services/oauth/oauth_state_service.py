"""
OAuth State Management Service.

Provides secure state token management for OAuth flows to prevent:
- Open redirect vulnerabilities
- CSRF attacks
- XSS attacks

Uses Redis for temporary state storage with automatic expiration.
"""

import hashlib
import secrets
from typing import TypedDict, cast
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from pydantic import TypeAdapter, ValidationError

from app.constants.auth import MOBILE_CONNECT_DEEP_LINK, MOBILE_CONNECT_RETURN_PATH
from app.constants.cache import STATE_KEY_PREFIX, STATE_TOKEN_TTL
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.models.oauth_models import ConnectStart, OAuthStateData
from shared.py.wide_events import OAuthContext, log

_OAUTH_STATE_ADAPTER = TypeAdapter(OAuthStateData)


class _StoredOAuthState(TypedDict, total=False):
    """The Redis hash behind a state token; a field the writer never set is absent."""

    user_id: str
    redirect_path: str
    integration_id: str
    connected_account_id: str
    started_from: str
    browser_proof: str
    replaces_account_id: str


#: What a state reads as when the connect that minted it had none.
_ABSENT = {
    "connected_account_id": "",
    "started_from": "",
    "browser_proof": "",
    "replaces_account_id": "",
}


def browser_proof(nonce: str) -> str:
    """Return the digest of a connect link's cookie, the form the state keeps it in."""
    return hashlib.sha256(nonce.encode()).hexdigest()


async def create_oauth_state(
    user_id: str, redirect_path: str, integration_id: str, start: ConnectStart | None = None
) -> str:
    """Create a secure state token for OAuth flow, stored in Redis with expiration.

    Uses a 32-byte cryptographically secure random token and validates the
    redirect path against an allowlist.
    """
    log.set(
        auth={"user_id": user_id, "provider": integration_id},
        oauth=OAuthContext(operation="authorize", integration_id=integration_id),
    )

    # Validate redirect path - only allow safe paths
    if not is_safe_redirect_path(redirect_path):
        log.warning(
            f"{LogTag.OAUTH} Unsafe redirect path rejected for user",
            user_id=user_id,
            redirect_path=redirect_path,
            integration_id=integration_id,
        )
        # Default to safe path
        redirect_path = "/c"

    # Generate cryptographically secure random token
    state_token = secrets.token_urlsafe(32)

    # Store state in Redis with expiration
    redis_client = redis_cache.client
    state_key = f"{STATE_KEY_PREFIX}:{state_token}"

    state_data = {
        "user_id": user_id,
        "redirect_path": redirect_path,
        "integration_id": integration_id,
    }
    if start is not None:
        state_data["started_from"] = start.entry.value
        state_data["replaces_account_id"] = start.replaces_account_id
        if start.browser_nonce:
            state_data["browser_proof"] = browser_proof(start.browser_nonce)

    await redis_client.hset(state_key, mapping=state_data)
    await redis_client.expire(state_key, STATE_TOKEN_TTL)

    log.info(
        f"{LogTag.OAUTH} Created OAuth state token",
        user_id=user_id,
        integration_id=integration_id,
    )
    return state_token


async def attach_connected_account(state_token: str, connected_account_id: str) -> None:
    """Record the pending Composio account on its OAuth state, so the callback knows which one completed.

    Per attempt, not per integration: a user adding a second account must not
    lose track of the first one's id while the second is pending.
    """
    await redis_cache.client.hset(
        f"{STATE_KEY_PREFIX}:{state_token}",
        mapping={"connected_account_id": connected_account_id},
    )


async def validate_and_consume_oauth_state(
    state_token: str,
) -> OAuthStateData | None:
    """Validate an OAuth state token and delete it to prevent replay, or return None.

    Returns user_id, redirect_path, and integration_id when valid.
    """
    try:
        redis_client = redis_cache.client
        state_key = f"{STATE_KEY_PREFIX}:{state_token}"

        # Read and delete in one MULTI/EXEC, so of two callbacks racing on a token only one sees it.
        async with redis_client.pipeline(transaction=True) as pipe:  # pragma: no mutate
            pipe.hgetall(state_key)
            pipe.delete(state_key)
            stored, _ = await pipe.execute()
        state_data: _StoredOAuthState = cast(_StoredOAuthState, stored)

        if not state_data:
            log.warning(f"{LogTag.OAUTH} Invalid or expired OAuth state token")
            return None

        try:
            result: OAuthStateData = _OAUTH_STATE_ADAPTER.validate_python({**_ABSENT, **state_data})
        except ValidationError:
            log.warning(f"{LogTag.OAUTH} Incomplete OAuth state data for token")
            return None

        log.set(auth={"user_id": result["user_id"], "provider": result["integration_id"]})
        log.set_ns("oauth", operation="callback", integration_id=result["integration_id"])

        log.info(
            f"{LogTag.OAUTH} OAuth state validated and consumed",
            user_id=result["user_id"],
            integration_id=result["integration_id"],
        )
        return result

    except Exception as e:
        log.error(
            f"{LogTag.OAUTH} Error validating OAuth state",
            error=str(e),
            error_type=type(e).__name__,
        )
        return None


_TRANSIENT_CONNECT_PARAMS = frozenset(
    {"connect", "account", "connect_error", "oauth_success", "oauth_error", "status", "error"}
)


def connect_return_url(
    frontend_url: str,
    redirect_path: str,
    params: dict[str, str] | None = None,
) -> str:
    """Return where a connect callback sends the browser: the web page at redirect_path, or the phone app.

    Merges optional query parameters cleanly while dropping one-shot connect triggers and stale
    callback parameters so the returned URL never contains a duplicate query delimiter or
    re-triggers a connect flow.
    """
    base = (
        MOBILE_CONNECT_DEEP_LINK
        if redirect_path == MOBILE_CONNECT_RETURN_PATH
        else f"{frontend_url}{redirect_path}"
    )
    if not params:
        return base
    parts = urlsplit(base)
    override_keys = set(params) | _TRANSIENT_CONNECT_PARAMS
    kept = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in override_keys
    ]
    merged_query = urlencode([*kept, *params.items()], quote_via=quote)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, merged_query, parts.fragment))


def is_safe_redirect_path(path: str) -> bool:
    """Return True if path is a safe relative redirect (no protocol-relative or traversal tricks)."""
    if not path:
        return False

    # Must start with /
    if not path.startswith("/"):
        return False

    # Control characters can be normalized away by browsers into protocol-relative URLs.
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path):
        return False

    # Reject backslashes — some browsers normalize `\` to `/`,
    # making `/\evil.com` behave like a protocol-relative URL.
    if "\\" in path:
        return False

    lower_path = path.lower()

    # Must not contain // anywhere (protocol-relative or absolute URL indicator).
    # Also reject the URL-encoded form which downstream layers may decode.
    if "//" in path or "%2f%2f" in lower_path or "%5c" in lower_path:
        return False

    # Must not contain any URL protocols (http:, https:, ftp:, etc.)
    dangerous_protocols = [
        "http:",
        "https:",
        "ftp:",
        "ftps:",
        "javascript:",
        "data:",
        "vbscript:",
        "file:",
        "ws:",
        "wss:",
    ]
    if any(proto in lower_path for proto in dangerous_protocols):
        return False

    # Must not contain path traversal
    if ".." in path:
        return False

    # Must not contain @ (could indicate user:pass@domain)
    return "@" not in path
