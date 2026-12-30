"""Browser protections on every HTTP response, wherever in the stack it was answered.

A header the route set itself always wins. Pure ASGI, so a stream is never buffered.
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.v1.middleware.asgi_scope import AsgiMessage, AsgiScope
from app.config.settings import settings
from app.constants.http import (
    CONTENT_TYPE_HEADER,
    CONTENT_TYPE_OPTIONS_HEADER,
    CSP_HEADER,
    FRAME_OPTIONS_HEADER,
    STRICT_TRANSPORT_SECURITY_HEADER,
    VARY_HEADER,
)

_ORIGIN = "Origin"
_HTML = "text/html"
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
    headers.setdefault(CONTENT_TYPE_OPTIONS_HEADER, "nosniff")
    # CORS names a reader only to a request with an Origin, so a picture cached from a plain
    # request is otherwise refused to the page that reads its pixels.
    if not any(_ORIGIN.lower() in vary.lower() for vary in headers.getlist(VARY_HEADER)):
        headers.add_vary_header(_ORIGIN)
    if settings.deployment.https_only:
        headers.setdefault(STRICT_TRANSPORT_SECURITY_HEADER, _HSTS)
    is_html = any(kind.startswith(_HTML) for kind in headers.getlist(CONTENT_TYPE_HEADER))
    # A page naming its own frame-ancestors (a shared file, framed by the app) has decided already.
    names_framer = any(_FRAME_ANCESTORS in csp for csp in headers.getlist(CSP_HEADER))
    if is_html and not names_framer:
        headers.setdefault(FRAME_OPTIONS_HEADER, "DENY")
