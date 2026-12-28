"""Tell the user's timeline about a request of theirs that failed."""

from typing import TypedDict, cast, override

from fastapi import Request
from fastapi.routing import APIRoute
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response
from starlette.routing import BaseRoute

from app.api.v1.middleware.auth import get_current_user
from app.services.timeline.requests import record_request


class _Routed(TypedDict, total=False):
    """What the router adds to a request's scope once it found who answers it."""

    route: BaseRoute


class TimelineMiddleware(BaseHTTPMiddleware):
    """Record what a signed-in user asked for and did not get.

    Runs inside PostHogRequestContextMiddleware, whose attribution says who acted, and outside
    UnhandledExceptionMiddleware, so a crash arrives here as the 500 the user saw.
    """

    @override
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        user = get_current_user(request)
        routed: _Routed = cast("_Routed", request.scope)
        route = routed.get("route")
        if user is not None and user.user_id and isinstance(route, APIRoute):
            await record_request(
                user.user_id,
                request.method,
                route.path,
                route.summary or route.name,
                response.status_code,
            )
        return response
