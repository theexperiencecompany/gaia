"""
Logging decorators and middleware for request-level wide event logging.

Every HTTP request produces exactly ONE structured JSON event (the wide event)
emitted at request completion. Route handlers and service functions call
log.set() to add business context; log.warning() / log.error() add entries
to warnings[] / errors[] arrays on the same event.

The wide event is stored in a ContextVar so each async request is fully
isolated — no cross-request data leakage.

Environment characteristics (env, service, commit) are injected into every
event at the middleware level — no per-file boilerplate required.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus
import time
from typing import override

from fastapi import Request
from pydantic import BaseModel, ConfigDict
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response
from starlette.types import Message, Receive, Scope, Send

from app.api.v1.middleware.auth import get_current_user
from app.api.v1.middleware.internal_caller_metrics import observe_internal_caller_response
from app.config.loggers import request_logger
from app.services.run_timings import begin_run_timings, current_run_timings
from app.services.turn_timings import begin_turn_timings
from app.utils.auth_utils import carries_internal_token
from app.utils.loggable_path import loggable_request_path
from shared.py.wide_events import log as wide_log

_WARNING = "WARNING"
_LEVEL_ORDER = {"DEBUG": 0, "INFO": 1, _WARNING: 2, "ERROR": 3, "CRITICAL": 4}


class _WideEventUser(BaseModel):
    """The ``user`` namespace of the wide event, as handlers have set it so far."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None


class _WideEventFields(BaseModel):
    """The one wide-event field this middleware reads back before emitting."""

    model_config = ConfigDict(extra="ignore")

    user: _WideEventUser = _WideEventUser()


@dataclass(frozen=True)
class _Served:
    """What the middleware knows of a request once its response has started."""

    status_code: int
    status_phrase: str
    duration_ms: float
    request_size_bytes: int
    started: float


class _CountedResponse(Response):
    """Send a response, and report the body bytes the server took once the last is sent or the client has gone.

    Taken by the server is all an app can know: a client that left mid-write may have read fewer.
    Only its call is used: the status and headers the client gets are the wrapped response's.
    """

    def __init__(self, response: Response, written: Callable[[int], None]) -> None:
        super().__init__()
        self._response = response
        self._written = written

    @override
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        size = 0

        async def counting(message: Message) -> None:
            nonlocal size
            await send(message)
            match message:
                case {"type": "http.response.body", "body": bytes() | memoryview() as body}:
                    size += memoryview(body).nbytes
                case _:
                    pass

        try:
            await self._response(scope, receive, counting)  # pragma: no mutate — unread args
        finally:
            self._written(size)


class LoggingMiddleware(BaseHTTPMiddleware):
    """Middleware that emits one structured wide event per HTTP request.

    The event is emitted when the response's last byte is written, so a streamed
    response carries its real size and whatever its stream set while it ran.

    Every scalar field is available for LogQL filtering in Grafana without any
    pre-processing — just add | json to any query. The errors/warnings arrays
    are the exception: bare | json drops arrays outright, and they are absent
    (not empty) when nothing was recorded, so | errors != "[]" matches every
    line. Reach into them with an explicit JSON expression instead.
    """

    _SKIP_PATHS = frozenset(["/health", "/metrics", "/favicon.ico"])

    @staticmethod
    def _attach_user_context(request: Request) -> None:
        """Merge the authenticated user's identity into the wide event.

        Called after call_next, since the auth middlewares populate
        request.state.user inside that boundary. Fields a handler set
        explicitly win over the automatic ones.
        """
        user = get_current_user(request)
        if user is None or not user.user_id:
            return
        # set() merges one level deep, so only the id is added — and only when
        # no handler has set one, so an explicit id keeps winning.
        if "id" not in _WideEventFields.model_validate(wide_log.get()).user.model_fields_set:
            wide_log.set(user={"id": user.user_id})
        if user.impersonator:
            wide_log.set(user={"impersonated_by": user.impersonator.email})

    @override
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in self._SKIP_PATHS:
            return await call_next(request)

        # First thing on arrival: a chat turn's ingress and run timings are measured from here.
        perf_started = time.perf_counter()
        begin_turn_timings(started=perf_started)
        begin_run_timings(started=perf_started)

        # Fresh wide event for this request — ContextVar isolated per async task
        wide_log.reset()

        # Honour an incoming trace-id so distributed callers can correlate logs.
        incoming_trace_id = request.headers.get("x-trace-id")
        if incoming_trace_id:
            wide_log.set(trace_id=incoming_trace_id)

        # Capture request size from Content-Length header (available without reading body)
        try:
            request_size_bytes = int(request.headers.get("content-length", 0))
        except (ValueError, TypeError):
            request_size_bytes = 0

        start = time.time()
        status_code = 500
        status_phrase = "Internal Server Error"
        response = None
        try:
            response = await call_next(request)
            status_code = response.status_code
            try:
                status_phrase = HTTPStatus(response.status_code).phrase
            except ValueError:
                status_phrase = "Unknown"
        except Exception as exc:
            wide_log.error(
                "unhandled_exception",
                error_type=type(exc).__name__,
                error=str(exc),
            )
            wide_log.set(outcome="failed")
            # Still emit the wide event before re-raising
            duration_ms = round((time.time() - start) * 1000, 2)
            wide_log.set(final_level="ERROR")
            self._attach_user_context(request)
            wide_event_context = wide_log.get()
            client_ip = (
                request.client.host
                if request.client
                else request.headers.get("x-forwarded-for", "unknown")
            )
            context = {
                **wide_event_context,
                "method": request.method,
                "path": loggable_request_path(request),
                "status_code": 500,
                "status_phrase": "Internal Server Error",
                "duration_ms": duration_ms,
                "client_ip": client_ip,
                "request_id": request.headers.get("x-request-id"),
                "user_agent": request.headers.get("user-agent"),
                "request_size_bytes": request_size_bytes,
            }
            request_logger.bind(**context).log("ERROR", "http_request")
            raise
        duration_ms = round((time.time() - start) * 1000, 2)
        if carries_internal_token(request):
            observe_internal_caller_response(status_code)

        trace_id = wide_log.get_trace_id()
        if trace_id:
            response.headers["x-trace-id"] = trace_id  # pragma: no mutate — names ignore case

        served = _Served(status_code, status_phrase, duration_ms, request_size_bytes, start)
        return _CountedResponse(response, partial(self._emit, request, served))

    def _emit(self, request: Request, served: _Served, response_size_bytes: int) -> None:
        """Emit the request's event once its response is written, with whatever its stream set."""
        status_code = served.status_code
        client_ip = (
            request.client.host
            if request.client
            else request.headers.get("x-forwarded-for", "unknown")
        )

        # Final level = worst of: HTTP status code + explicit warning/error calls
        level = wide_log.get_max_level()
        if status_code >= 500:
            level = "ERROR"
        elif status_code >= 400 and (
            _LEVEL_ORDER[level] < _LEVEL_ORDER[_WARNING]  # pragma: no mutate -- <= is a no-op here
        ):
            level = _WARNING

        # Store final_level before get() so it appears in the emitted JSON
        wide_log.set(final_level=level)

        # Merge all context accumulated by route handlers and services
        self._attach_user_context(request)
        run_timings = current_run_timings()
        if (
            run_timings is not None
            and run_timings.has_activity()
            and "timings" not in wide_log.get()
        ):
            wide_log.set(timings=run_timings.to_wide_event())
        wide_event_context = wide_log.get()

        context = {
            # Spread first so the authoritative HTTP values below always win. env/service/commit
            # are NOT spread here: the JSON sink stamps them on every line and re-emits a
            # colliding field as ctx_<key>, so infra identity stays authoritative there too.
            **wide_event_context,
            # HTTP request characteristics (always authoritative)
            "method": request.method,
            "path": loggable_request_path(request),
            "status_code": status_code,
            "status_phrase": served.status_phrase,
            # Until the response started; response_duration_ms runs to its last byte.
            "duration_ms": served.duration_ms,
            "response_duration_ms": round((time.time() - served.started) * 1000, 2),
            "client_ip": client_ip,
            "request_id": request.headers.get("x-request-id"),
            "user_agent": request.headers.get("user-agent"),
            "request_size_bytes": served.request_size_bytes,
            # Body bytes the server took from the app, not bytes the client is known to have read.
            "response_size_bytes": response_size_bytes,
        }

        request_logger.bind(**context).log(level, "http_request")
