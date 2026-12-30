"""Composio proxy client — single source of truth for proxy API calls.

Composio dropped support for returning OAuth access_token values in the
connected-accounts API. Every provider request must now go through
composio.tools.proxy(...), which authenticates server-side via the
connected_account_id.

This module wraps that flow so callers only need to supply user_id,
toolkit, and the request shape. The account is the one the current tool
call is scoped to, else the user's primary (see account_scope).
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
import random
import re
import threading
import time
from typing import Any, Literal, Required, TypedDict, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import composio_client
from composio_client.types.tool_proxy_response import ToolProxyResponse
import httpx

from app.constants.log_tags import LogTag
from app.services.composio.account_scope import scoped_connected_account_id
from app.services.composio.dead_account import is_dead_account_error, is_expired_account_error
from app.services.composio.langchain_composio_service import ComposioClient
from app.services.integrations.integration_accounts import toolkit_not_connected
from app.utils.errors import AppError
from shared.py.wide_events import log

ProxyMethod = Literal["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"]

# A Google Calendar id is usually the owner's email, so the path segment is PII.
_CALENDAR_ID_SEGMENT = re.compile(r"(/calendars/)[^/?#]+")

# Per-(user, toolkit) concurrency bound so a large sweep on one provider (e.g. Gmail)
# never starves parallel calls on independent providers (Calendar, Notion, Linear, GitHub).
_PER_USER_PROXY_CONCURRENCY = 12
_USER_SEMAPHORE_CAP = 2048
# Short per-call read timeout so a single stalled Composio proxy socket triggers
# the SDK's automatic retry in ~12s instead of blocking the entire tool for 120s.
_PROXY_HTTP_TIMEOUT = httpx.Timeout(connect=5.0, read=12.0, write=12.0, pool=12.0)
# Composio returns HTTP 200 wrapping provider 429/5xx/rate-limit 403 responses, so
# the SDK's transport retry never sees them; retry transient provider throttles here.
_PROVIDER_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
_PROVIDER_403_RATE_LIMIT_MARKERS = (
    "ratelimitexceeded",
    "userratelimitexceeded",
    "secondary rate limit",
    "api rate limit exceeded",
    "abuse detection",
    "too many requests",
)
_MAX_PROVIDER_RETRIES = 3
_BASE_RETRY_DELAY_S = 0.5
_MAX_RETRY_AFTER_S = 5.0
_user_semaphores_lock = threading.Lock()
_user_semaphores: OrderedDict[tuple[str, str], threading.BoundedSemaphore] = OrderedDict()


def _user_semaphore(user_id: str, toolkit: str) -> threading.BoundedSemaphore:
    key = (user_id, toolkit.upper())
    with _user_semaphores_lock:
        sem = _user_semaphores.get(key)
        if sem is not None:
            _user_semaphores.move_to_end(key)
            return sem
        sem = threading.BoundedSemaphore(_PER_USER_PROXY_CONCURRENCY)
        _user_semaphores[key] = sem
        if len(_user_semaphores) > _USER_SEMAPHORE_CAP:
            _user_semaphores.popitem(last=False)
        return sem


@dataclass(frozen=True, kw_only=True)
class ProxyRequest:
    """One provider call through Composio's proxy, addressed by user and toolkit.

    binary_body (a URL the proxy fetches and streams) and body are two
    different things and stay two fields; when both are given the binary one
    is what is sent.
    """

    user_id: str
    toolkit: str
    endpoint: str
    method: ProxyMethod
    body: object = None
    query: dict[str, Any] | None = None
    headers: dict[str, str] | None = None
    binary_body: dict[str, str] | None = None

    @property
    def loggable_endpoint(self) -> str:
        """The endpoint with identifying path segments masked, for logs and diagnostics."""
        return _CALENDAR_ID_SEGMENT.sub(r"\1{calendar_id}", self.endpoint)


class ProxyResponse(TypedDict):
    """A proxy call's full result: provider status, payload and headers.

    data is the provider's parsed JSON body, so it is an object: every
    provider answers a different shape, and the caller validates its own.
    """

    status: int
    data: object
    headers: dict[str, Any]


def _get_composio() -> ComposioClient:
    # Lazy import to avoid a circular dependency between proxy_client and
    # the Composio service / custom-tool registry that imports it.
    from app.services.composio.composio_service import get_composio_service

    return get_composio_service().composio


def _resolve_connected_account_id(user_id: str, toolkit: str) -> str:
    if not user_id:
        log.error("composio_proxy_missing_user_id", toolkit=toolkit)
        raise AppError(
            message="Missing user_id for Composio proxy request",
            why="proxy_request requires a user_id to resolve the connected account",
            status_code=500,
            meta={"toolkit": toolkit},
        )
    return scoped_connected_account_id(user_id, toolkit)


def _build_parameters_and_endpoint(
    endpoint: str,
    headers: dict[str, str] | None,
    query: Mapping[str, object] | None,
) -> tuple[str, list[dict[str, str]]]:
    """Encode proxy headers and query params.

    Composio collapses duplicate parameter names in parameters (keeping only the
    last value), so multi-value query keys are encoded onto the endpoint URL.
    """
    params: list[dict[str, str]] = []
    repeated_query: list[tuple[str, str]] = []
    if headers:
        for name, value in headers.items():
            params.append({"name": name, "type": "header", "value": str(value)})
    if query:
        for name, query_value in query.items():
            narrowed: object = query_value
            if isinstance(narrowed, (list, tuple)):
                values = [str(item) for item in narrowed if item is not None]
                if len(values) > 1:
                    repeated_query.extend((name, value) for value in values)
                elif len(values) == 1:
                    params.append({"name": name, "type": "query", "value": values[0]})
            elif narrowed is not None:
                params.append({"name": name, "type": "query", "value": str(narrowed)})
    if repeated_query:
        parts = urlsplit(endpoint)
        merged = [*parse_qsl(parts.query, keep_blank_values=True), *repeated_query]
        endpoint = urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(merged, doseq=True), parts.fragment)
        )
    return endpoint, params


def _proxy_failure(request: ProxyRequest, error: Exception) -> AppError:
    """Log and build the loud failure for a proxy call the SDK or transport could not complete."""
    log.error(
        f"{LogTag.COMPOSIO} composio.tools.proxy raised",
        user_id=request.user_id,
        toolkit=request.toolkit,
        method=request.method,
        endpoint=request.loggable_endpoint,
        error=str(error),
        error_type=type(error).__name__,
    )
    return AppError(
        message=f"Composio tools.proxy failed: {error}",
        why="SDK or transport error while calling the provider",
        status_code=502,
        meta={
            "toolkit": request.toolkit,
            "endpoint": request.loggable_endpoint,
            "method": request.method,
            "exception": str(error),
        },
    )


def _is_retryable_provider_status(status: int, data: object) -> bool:
    if status in _PROVIDER_RETRYABLE_STATUSES:
        return True
    if status != 403 or data is None:
        return False
    lowered = str(data).lower()
    return any(marker in lowered for marker in _PROVIDER_403_RATE_LIMIT_MARKERS)


class _ProxyCallKwargs(TypedDict, total=False):
    endpoint: Required[str]
    method: Required[ProxyMethod]
    connected_account_id: Required[str]
    parameters: list[dict[str, str]]
    binary_body: dict[str, str]
    body: object


def _retry_delay_seconds(attempt: int, headers: Mapping[str, object] | None) -> float:
    if headers:
        for key, value in headers.items():
            if str(key).lower() == "retry-after":
                try:
                    parsed = float(str(value).strip())
                except ValueError:
                    break
                if parsed > 0:
                    return min(parsed, _MAX_RETRY_AFTER_S)
                break
    backoff = _BASE_RETRY_DELAY_S * float(2**attempt)
    return float(backoff + random.uniform(0.0, 0.25 * backoff))


def _send_proxy(composio: ComposioClient, proxy_kwargs: _ProxyCallKwargs) -> ToolProxyResponse:
    raw_client: object = getattr(composio, "client", None)
    kwargs = cast("dict[str, Any]", proxy_kwargs)
    if isinstance(raw_client, composio_client.Composio):
        return raw_client.tools.proxy(**kwargs, timeout=_PROXY_HTTP_TIMEOUT)
    return composio.tools.proxy(**kwargs)


def _execute_proxy_once(
    request: ProxyRequest,
    composio: ComposioClient,
    proxy_kwargs: _ProxyCallKwargs,
) -> ToolProxyResponse:
    try:
        with _user_semaphore(request.user_id, request.toolkit):
            return _send_proxy(composio, proxy_kwargs)
    except AppError:
        raise
    except composio_client.NotFoundError as e:
        if not is_dead_account_error(e):
            raise _proxy_failure(request, e) from e
        raise toolkit_not_connected(
            request.toolkit,
            "Composio has no connected account with the id this call ran as",
            grant_died=True,
            meta={"cause": str(e)},
        ) from e
    except Exception as e:
        if is_expired_account_error(e):
            raise toolkit_not_connected(
                request.toolkit,
                "The connected account expired and needs reconnecting",
                grant_died=True,
                meta={"cause": str(e)},
            ) from e
        raise _proxy_failure(request, e) from e


def _send_proxy_with_retries(
    request: ProxyRequest,
    composio: ComposioClient,
    proxy_kwargs: _ProxyCallKwargs,
) -> ToolProxyResponse:
    response = _execute_proxy_once(request, composio, proxy_kwargs)
    for attempt in range(_MAX_PROVIDER_RETRIES):
        status = int(response.status)
        if status < 400 or not _is_retryable_provider_status(status, response.data):
            return response
        delay = _retry_delay_seconds(attempt, response.headers)
        log.warning(
            f"{LogTag.COMPOSIO} Retrying transient provider error",
            toolkit=request.toolkit,
            endpoint=request.loggable_endpoint,
            provider_status=status,
            attempt=attempt + 1,
            delay_s=round(delay, 2),
        )
        time.sleep(delay)
        response = _execute_proxy_once(request, composio, proxy_kwargs)
    return response


def _proxy_call(request: ProxyRequest) -> ProxyResponse:
    """Send a proxy request and return its status, data and headers."""
    log.set(
        composio_proxy={
            "toolkit": request.toolkit,
            "endpoint": request.loggable_endpoint,
            "method": request.method,
            "user_id": request.user_id,
        }
    )

    connected_account_id = _resolve_connected_account_id(request.user_id, request.toolkit)
    endpoint, parameters = _build_parameters_and_endpoint(
        request.endpoint, request.headers, request.query
    )

    proxy_kwargs: _ProxyCallKwargs = {
        "endpoint": endpoint,
        "method": request.method,
        "connected_account_id": connected_account_id,
    }
    if parameters:
        proxy_kwargs["parameters"] = parameters
    if request.binary_body is not None:
        proxy_kwargs["binary_body"] = request.binary_body
    elif request.body is not None:
        proxy_kwargs["body"] = request.body

    response = _send_proxy_with_retries(request, _get_composio(), proxy_kwargs)
    status = int(response.status)
    if status >= 400:
        # A provider 401 means Composio's token was rejected and refresh failed —
        # the integration needs reconnecting, not the GAIA session. Surface as 403
        # so the web client routes to reconnect instead of a false "sign in again".
        provider = {
            "endpoint": request.loggable_endpoint,
            "method": request.method,
            "provider_status": status,
            "provider_response": response.data,
        }
        if status == 401:
            raise toolkit_not_connected(
                request.toolkit,
                "The provider rejected the token and Composio's refresh failed",
                grant_died=True,
                meta=provider,
            )
        raise AppError(
            message=f"{request.toolkit} API error ({status})",
            why="The provider rejected the request",
            status_code=status if 400 <= status < 600 else 502,
            public={"toolkit": request.toolkit},
            # The endpoint, the provider's status and its raw body are
            # diagnostics: the wide event gets them, the caller never does.
            meta=provider,
        )

    # Normalize header keys to lowercase. Upstream APIs return mixed casing
    # (e.g. LinkedIn's `X-RestLi-Id`) and Composio forwards them as a plain
    # dict, so callers doing `headers["x-restli-id"]` would otherwise miss.
    raw_headers = response.headers or {}
    normalized_headers = {str(k).lower(): v for k, v in raw_headers.items()}

    return ProxyResponse(
        status=status,
        data=response.data,
        headers=normalized_headers,
    )


def proxy_request_sync(request: ProxyRequest) -> object:
    """Send an authenticated request to a provider via Composio's proxy.

    Returns the parsed data field; raises AppError on a non-2xx response or
    no active connection. An object, because one function fronts every
    provider's JSON: the caller validates the shape it asked for.
    """
    response: ProxyResponse = _proxy_call(request)
    return response["data"]


def proxy_request_full_sync(request: ProxyRequest) -> ProxyResponse:
    """Like proxy_request_sync but returns {status, data, headers}.

    Use when the caller needs response headers (e.g. LinkedIn's
    x-restli-id for the new resource ID).
    """
    return _proxy_call(request)


async def proxy_request(request: ProxyRequest) -> object:
    """Async variant of proxy_request_sync. Runs the SDK call in a worker thread."""
    return await asyncio.to_thread(proxy_request_sync, request)


__all__ = [
    "ProxyMethod",
    "ProxyResponse",
    "proxy_request",
    "proxy_request_sync",
    "proxy_request_full_sync",
]
