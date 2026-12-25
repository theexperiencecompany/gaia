"""The application-wide rate limiter and the middleware that applies it.

Every request counts against the ceiling of whoever made it: a signed-in user
by user id, GAIA's web server by the address presenting INTERNAL_API_TOKEN
(plus the viewer it names), and anyone else by address. The token only picks
the bucket; authentication never reads it.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
import ipaddress
import math
import time
from typing import cast, override

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.routing import iter_route_contexts
from limits import RateLimitItem, RateLimitItemPerMinute
from limits.errors import StorageError
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter, RateLimiter
from redis.exceptions import RedisError
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Match
from starlette.types import Scope

from app.config.settings import settings
from app.constants.http import (
    RATE_LIMIT_EXCEEDED_CODE,
    RETRY_AFTER_HEADER,
    VIEWER_IP_HEADER,
    WEBHOOK_PATH_PREFIXES,
)
from app.constants.request_limits import (
    ANONYMOUS_VIEWER_PER_MINUTE,
    INTERNAL_SOURCE_PER_MINUTE,
    SIGNED_IN_USER_PER_MINUTE,
    WEBHOOK_SENDER_PER_MINUTE,
)
from app.db.redis import redis_cache
from app.models.user_models import AuthenticatedUser
from app.schemas.errors import ErrorEnvelope, error_response
from app.utils.auth_utils import carries_internal_token
from app.utils.callables import SameSignature
from app.utils.loggable_path import loggable_request_path
from shared.py.wide_events import log


class RequestBucket(StrEnum):
    """Whose ceiling a request counts against."""

    SIGNED_IN_USER = "signed_in_user"
    ANONYMOUS_VIEWER = "anonymous_viewer"
    INTERNAL_SOURCE = "internal_source"
    WEBHOOK_SENDER = "webhook_sender"


BUCKET_LIMITS: dict[RequestBucket, RateLimitItem] = {
    RequestBucket.SIGNED_IN_USER: RateLimitItemPerMinute(SIGNED_IN_USER_PER_MINUTE),
    RequestBucket.ANONYMOUS_VIEWER: RateLimitItemPerMinute(ANONYMOUS_VIEWER_PER_MINUTE),
    RequestBucket.INTERNAL_SOURCE: RateLimitItemPerMinute(INTERNAL_SOURCE_PER_MINUTE),
    RequestBucket.WEBHOOK_SENDER: RateLimitItemPerMinute(WEBHOOK_SENDER_PER_MINUTE),
}

# Keys every bucket's counters apart from the per-route limits slowapi decorators keep.
_GLOBAL_SCOPE = "global"


@dataclass(frozen=True, slots=True)
class BucketCharge:
    """One counter a request spends from: the bucket and the caller within it."""

    bucket: RequestBucket
    key: str


def _named_viewer(request: Request) -> str | None:
    try:
        return str(ipaddress.ip_address(request.headers.get(VIEWER_IP_HEADER, "").strip()))
    except ValueError:
        return None


def viewer_ip(request: Request) -> str:
    """Return the address a request is made for: the viewer GAIA's web server names, else the peer."""
    peer: str = get_remote_address(request)
    if not carries_internal_token(request):
        return peer
    return _named_viewer(request) or peer


def request_charges(request: Request) -> list[BucketCharge]:
    """Return every counter this request spends from; empty for a verified bot.

    A token-bearing request always spends from its source's ceiling, so a leaked
    token rotating viewer addresses stays bounded by INTERNAL_SOURCE_PER_MINUTE.
    """
    if getattr(request.state, "bot_api_key_valid", False):
        return []
    peer: str = get_remote_address(request)
    if request.url.path.startswith(WEBHOOK_PATH_PREFIXES):
        return [BucketCharge(RequestBucket.WEBHOOK_SENDER, peer)]
    charges: list[BucketCharge] = []
    internal = carries_internal_token(request)
    if internal:
        charges.append(BucketCharge(RequestBucket.INTERNAL_SOURCE, peer))
    viewer = _named_viewer(request) if internal else peer
    user = getattr(request.state, "user", None)
    if isinstance(user, AuthenticatedUser) and user.user_id:
        charges.append(BucketCharge(RequestBucket.SIGNED_IN_USER, user.user_id))
        return charges
    if viewer is not None:
        charges.append(BucketCharge(RequestBucket.ANONYMOUS_VIEWER, viewer))
    return charges


class RouteLimiter(Limiter):
    """slowapi's limiter, whose limit decorator keeps the route's signature."""

    def route(
        self, limit_value: str, key_func: Callable[[Request], str] | None = None
    ) -> SameSignature:
        """Limit one route to limit_value per key, by default per viewer_ip."""
        # slowapi types limit as returning a bare Callable; it wraps with functools.wraps.
        return cast(SameSignature, self.limit(limit_value, key_func=key_func))


def build_limiter(storage_uri: str) -> RouteLimiter:
    """Build the limiter: per-route decorator limits, keyed on viewer_ip, against storage_uri."""
    # Without the fallback, slowapi hands a storage ConnectionError to its 429
    # handler, which crashes on exc.detail; with it, each replica counts in
    # memory until the storage answers a ping again.
    return RouteLimiter(
        key_func=viewer_ip, storage_uri=storage_uri, in_memory_fallback_enabled=True
    )


# Redis-backed, not slowapi's in-memory default: every replica has to count
# against the same window, or an N-replica deployment silently allows N x the
# limit and the ceiling stops meaning anything.
limiter = build_limiter(redis_cache.redis_url)

# Counts per replica while the shared storage is unreachable, as the decorator limits do.
_FALLBACK_STRATEGY = FixedWindowRateLimiter(MemoryStorage())


def is_routed(app: FastAPI, scope: Scope) -> bool:
    """Whether any route the app serves matches: an APIRoute, or a root Starlette route (/token, /mcp).

    A route context matches on its effective path, so a prefix given at
    include_router time (every router sits under /api/v1) is part of the match.
    """
    return any(ctx.matches(scope)[0] == Match.FULL for ctx in iter_route_contexts(app.routes))


def _hit(strategy: RateLimiter, charge: BucketCharge) -> bool:
    return strategy.hit(BUCKET_LIMITS[charge.bucket], _GLOBAL_SCOPE, charge.bucket, charge.key)


def _spend(limiter_for_app: Limiter, charge: BucketCharge) -> bool:
    """Spend one request from charge's counter; False once it is exhausted."""
    try:
        return _hit(limiter_for_app.limiter, charge)
    except (StorageError, RedisError) as exc:
        log.warning("rate_limit.storage_unreachable", error_type=type(exc).__name__)
        return _hit(_FALLBACK_STRATEGY, charge)


# Operational probes: a Prometheus scrape and an orchestrator's liveness check
# are not user traffic, and counting them means a dead counter storage takes
# monitoring down exactly when it is needed. Matched before the limiter runs.
_PROBE_PATHS = frozenset({"/health", "/metrics"})


def _retry_after_seconds(request: Request) -> int | None:
    """Whole seconds until the window that refused this request reopens.

    RateLimitExceeded carries no retry hint; the limiter records the window on
    request.state just before raising, and the full window length is the correct
    upper bound when storage cannot answer. Read the limiter off request.app.state
    — the module-level one queries a storage that never saw the request.
    """
    current_limit = cast(
        "tuple[RateLimitItem, list[str]] | None", getattr(request.state, "view_rate_limit", None)
    )
    if current_limit is None:
        return None
    request_limiter = cast("Limiter", request.app.state.limiter)
    window, identifiers = current_limit
    try:
        reset_time, _remaining = request_limiter.limiter.get_window_stats(window, *identifiers)
    except (StorageError, RedisError):
        return window.get_expiry()
    return max(1, math.ceil(reset_time - time.time()))


def _refusal(request: Request, message: str) -> JSONResponse:
    """Render a rate-limit refusal as the envelope, with a real Retry-After."""
    retry_after = _retry_after_seconds(request)
    log.warning(
        RATE_LIMIT_EXCEEDED_CODE,
        client_ip=request.client.host
        if request.client
        else request.headers.get("x-forwarded-for", "unknown"),
        path=loggable_request_path(request),
        method=request.method,
        retry_after=retry_after,
    )
    return error_response(
        429,
        ErrorEnvelope(message=message, code=RATE_LIMIT_EXCEEDED_CODE),
        headers=None if retry_after is None else {RETRY_AFTER_HEADER: str(retry_after)},
    )


def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Answer a per-route decorator limit's refusal the way the bucket middleware answers its own.

    Deliberately sync: slowapi answers a decorator limit through sync_check_limits,
    which discards a coroutine handler and silently falls back to its own error body.
    """
    return _refusal(request, str(exc.detail))


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Charge each routed request to its caller's bucket; refuse it once one is exhausted."""

    @override
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Count this request against its caller's ceilings, then hand it to the route."""
        if request.url.path in _PROBE_PATHS:
            return await call_next(request)

        app = cast("FastAPI", request.app)
        limiter_for_app = cast("Limiter", app.state.limiter)
        if not limiter_for_app.enabled or settings.DEV_UNLIMITED_RATE_LIMITS:
            return await call_next(request)

        # An unrouted path is a 404 with no route to limit; per-route decorator limits apply on top.
        if not is_routed(app, request.scope):
            return await call_next(request)

        for charge in request_charges(request):
            if _spend(limiter_for_app, charge):
                continue
            window = BUCKET_LIMITS[charge.bucket]
            request.state.view_rate_limit = (window, [_GLOBAL_SCOPE, charge.bucket, charge.key])
            log.set(rate_limit={"bucket": charge.bucket.value})
            return _refusal(request, str(window))
        return await call_next(request)
