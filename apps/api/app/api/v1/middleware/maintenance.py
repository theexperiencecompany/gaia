"""Maintenance mode: answer every request 503 without touching a database, Redis or auth.

Sits outside the auth middlewares (which resolve users from the database) and inside
CORS, so the browser can still read the 503 body. Probes are answered by a separate app of
the health routes, past every middleware that reads or records the user.
"""

from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.v1.middleware.asgi_scope import AsgiScope
from app.config.settings import settings
from app.constants.error_codes import MAINTENANCE
from app.constants.http import RETRY_AFTER_HEADER
from app.schemas.errors import ErrorEnvelope, error_response

MAINTENANCE_MESSAGE = "GAIA is being upgraded. It will be back in a few minutes."
MAINTENANCE_RETRY_AFTER_SECONDS = 300
#: RFC 6455 "try again later".
WEBSOCKET_TRY_AGAIN_LATER = 1013

#: Liveness probes only. /health/ready reads Postgres and Mongo, so it is answered like any route.
PROBE_PATHS = frozenset({"/", "/ping", "/health", "/api/v1/", "/api/v1/ping"})


class MaintenanceMiddleware:
    """Refuse HTTP with 503 MAINTENANCE and WebSockets with 1013 while MAINTENANCE_MODE is on.

    probe_app serves the probes on its own, so a signed-in probe neither reads its user
    nor marks them active.
    """

    def __init__(self, app: ASGIApp, probe_app: ASGIApp) -> None:
        self.app = app
        self.probe_app = probe_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not settings.MAINTENANCE_MODE:
            await self.app(scope, receive, send)
            return

        parsed = AsgiScope.model_validate(scope)
        if parsed.type == "websocket":
            await receive()
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": WEBSOCKET_TRY_AGAIN_LATER})
        elif parsed.type == "http" and parsed.path in PROBE_PATHS:
            await self.probe_app(scope, receive, send)
        elif parsed.type == "http":
            response = error_response(
                503,
                ErrorEnvelope(message=MAINTENANCE_MESSAGE, code=MAINTENANCE),
                headers={RETRY_AFTER_HEADER: str(MAINTENANCE_RETRY_AFTER_SECONDS)},
            )
            await response(scope, receive, send)
        else:
            await self.app(scope, receive, send)
