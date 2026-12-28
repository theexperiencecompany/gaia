"""
Middleware configuration for the GAIA FastAPI application.

This module provides functions to configure middleware for the FastAPI application.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from slowapi.errors import RateLimitExceeded

from app.api.v1.endpoints.health import router as health_router
from app.api.v1.middleware.activity import ActivityRecordingMiddleware
from app.api.v1.middleware.auth import PostHogRequestContextMiddleware, WorkOSAuthMiddleware
from app.api.v1.middleware.entitlement import EntitlementMiddleware
from app.api.v1.middleware.logging import LoggingMiddleware
from app.api.v1.middleware.maintenance import MaintenanceMiddleware
from app.api.v1.middleware.profiling import ProfilingMiddleware
from app.api.v1.middleware.rate_limiter import (
    RateLimitMiddleware,
    limiter,
    rate_limit_handler,
)
from app.api.v1.middleware.security_headers import SecurityHeadersMiddleware
from app.api.v1.middleware.timeline import TimelineMiddleware
from app.api.v1.middleware.timeout import RequestTimeoutMiddleware
from app.api.v1.middleware.unhandled_exception import UnhandledExceptionMiddleware
from app.api.v1.middleware.websocket_wide_event import WebSocketWideEventMiddleware
from app.config.deployment import OriginPolicy
from app.config.settings import settings
from app.core.bot_auth_middleware import BotAuthMiddleware


def configure_middleware(app: FastAPI) -> None:
    """Configure middleware for the FastAPI application."""

    # Attach limiter to app state
    app.state.limiter = limiter

    # Decorator form, as in app_factory: add_exception_handler is typed
    # Callable[[Request, Exception], ...], which rejects a handler naming
    # the exception it's registered for.
    app.exception_handler(RateLimitExceeded)(rate_limit_handler)

    # Middleware stack, innermost -> outermost (add order == inner first).
    # LoggingMiddleware is outermost: it owns the wide event, so anything
    # outside its boundary is invisible in Loki (how timeouts used to vanish).

    # Rate limiting (innermost — a 429 flows up through the boundary)
    app.add_middleware(RateLimitMiddleware)

    # Pyinstrument profiling for detailed call stack analysis
    app.add_middleware(ProfilingMiddleware)

    # Inside Logging on purpose: its cancel scope is contained in its own
    # __call__, so the synthesized 504 travels up as a normal response and gets
    # emitted. Outside Logging, the cancellation killed the emit for the slowest requests.
    app.add_middleware(RequestTimeoutMiddleware)

    # Inside CORS on purpose: runs after WorkOSAuthMiddleware sets request.state.user
    # and before any handler can spend money. Outside CORS, its 402 would carry no
    # Access-Control-Allow-Origin, so the browser couldn't read the checkout link.
    app.add_middleware(EntitlementMiddleware)

    # Crash catch-all, innermost inside CORS: Starlette's ServerErrorMiddleware
    # wraps CORS, so the 500 it returns carries no Access-Control-Allow-Origin
    # and a browser cannot read it. The app-level handler is the last resort.
    app.add_middleware(UnhandledExceptionMiddleware)

    # Inside CORS so the CORS headers are applied to the compressed response.
    # Starlette skips text/event-stream, so SSE chunks still flush as produced.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)

    # Outside the crash catch-all, so what failed is told with the status the user saw.
    app.add_middleware(TimelineMiddleware)

    # Inside PostHog's: reads the attribution it binds to tell the user's own requests apart.
    app.add_middleware(ActivityRecordingMiddleware)

    # PostHog's context must run after BOTH auth layers have populated
    # request.state.user, while still wrapping every downstream handler.
    app.add_middleware(PostHogRequestContextMiddleware)

    # Bot authentication (before WorkOS to allow bot auth to take precedence)
    app.add_middleware(BotAuthMiddleware)

    # WorkOS authentication — inside the logging boundary, so its rejections
    # are logged and its log.set()/log.error() calls reach the wide event.
    # It builds its own WorkOS client, and none on a local-auth instance.
    app.add_middleware(WorkOSAuthMiddleware)

    # Answers 503 before any auth middleware can read a database; inside CORS so the
    # browser can read that 503's body. Probes are served by an app of the health routes
    # alone, so no middleware inside this one sees them.
    probe_app = FastAPI()
    probe_app.include_router(health_router)
    app.add_middleware(MaintenanceMiddleware, probe_app=probe_app)

    # CORS: outside auth and maintenance so every response they answer carries the headers,
    # inside Logging so preflight rejections are visible in Loki.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_allowed_origins(),
        allow_origin_regex=get_allowed_origin_regex(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
        allow_headers=["*"],
    )

    # Outside CORS so preflights, maintenance and refused requests carry the headers too.
    app.add_middleware(SecurityHeadersMiddleware)

    # Wide-event boundary — outermost (see block comment above).
    app.add_middleware(LoggingMiddleware)

    # Pure ASGI middleware (not BaseHTTPMiddleware, which drops websocket scope),
    # so add_middleware still works and the app keeps its FastAPI type. Wraps every
    # websocket connection in a log_context() boundary so handlers just call log.set().
    app.add_middleware(WebSocketWideEventMiddleware)


def get_allowed_origins() -> list[str]:
    """Return the exact origins CORS allows under the deployment's origin policy."""
    allowed_origins = [settings.FRONTEND_URL]
    policy = settings.deployment.trusted_origins
    if policy is OriginPolicy.INSTANCE:
        return allowed_origins

    # Desktop app embedded Next.js server ports (5174 is preferred; 5175-5180
    # are fallbacks when the preferred port is already in use)
    desktop_origins = [f"http://localhost:{port}" for port in range(5174, 5181)]

    if policy is OriginPolicy.GAIA_CLOUD:
        # Only allow trusted HTTPS origins in production
        allowed_origins.extend(
            [
                "https://heygaia.io",
                "https://www.heygaia.io",
                "https://heygaia.app",
                *desktop_origins,
            ]
        )
    else:
        # Allow development origins
        allowed_origins.extend(
            [
                "http://localhost:3000",
                *desktop_origins,
            ]
        )

    return allowed_origins


def get_allowed_origin_regex() -> str | None:
    """Regex of additional allowed origins (local development only).

    Matches any localhost origin on any port over http or https, with or
    without a subdomain — covers dev servers on arbitrary ports (e.g. worktree
    ports) and *.localhost tunnels alike.
    """
    if settings.deployment.trusted_origins is not OriginPolicy.LOCAL_DEVELOPMENT:
        return None
    return r"^https?://([a-z0-9-]+\.)?localhost(?::\d+)?$"
