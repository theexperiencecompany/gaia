"""Browser protections on every HTTP response, wherever in the stack it was answered.

A header the route set itself always wins. Pure ASGI, so a stream is never buffered.
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.v1.middleware.asgi_scope import AsgiMessage, AsgiScope
from app.config.settings import settings

_HSTS = "max-age=31536000"
_FRAME_ANCESTORS = "frame-ancestors"


class SecurityHeadersMiddleware:
    """Stop MIME sniffing, pin HTTPS where it is the only scheme, and refuse framing of HTML pages.

    Only HTML is refused a frame: the web app shows a session's PDF in one, cross-origin.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if AsgiScope.model_validate(scope).type != "http":
            await self.app(scope, receive, send)
            return

        async def send_protected(message: Message) -> None:
            if AsgiMessage.model_validate(message).type == "http.response.start":
                _protect(MutableHeaders(scope=message))
            await send(message)

        await self.app(scope, receive, send_protected)


def _protect(headers: MutableHeaders) -> None:
    headers.setdefault("X-Content-Type-Options", "nosniff")
    if settings.deployment.https_only:
        headers.setdefault("Strict-Transport-Security", _HSTS)
    # A page naming its own frame-ancestors (a shared file, framed by the app) has decided already.
    if headers.get("content-type", "").startswith(
        "text/html"
    ) and _FRAME_ANCESTORS not in headers.get("content-security-policy", ""):
        headers.setdefault("X-Frame-Options", "DENY")
