"""What a case really cost, read off the wire: every model request the process sent and the usage it got back.

The callback meter (cost.py) only sees calls that carry its callback, so a fold summary, a tool
digest or an embedding costs it nothing. This one taps httpx itself: no call site can opt out, and
because it shares no code with the app's ledger it can also say whether the ledger is right.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import threading
import time
from typing import Any, cast, override
from unittest.mock import patch

import httpx

from .cost import current_case_id

#: The request paths that run a model, on any OpenAI-compatible provider.
_MODEL_PATHS = ("/responses", "/chat/completions", "/embeddings", "/decisions")
_PER_MILLION = 1_000_000
_SSE_DATA = b"data:"


@dataclass(frozen=True)
class WirePrice:
    """USD per 1M tokens, and the rates a request pays whole once its input passes long_above."""

    input: float
    cached: float
    written: float
    written_12h: float
    output: float
    long_above: int = 0
    long_input_x: float = 1.0
    long_output_x: float = 1.0


@dataclass(frozen=True)
class WireCall:
    """One model request: what it carried and what the provider says it used."""

    case_id: str | None
    path: str
    model: str
    input: int = 0
    cached: int = 0
    written: int = 0
    #: The share of written kept 12 hours, which costs twice the usual write.
    written_12h: int = 0
    output: int = 0
    reasoning: int = 0
    tools: int = 0
    #: Characters of tool schemas in the request; the rest of input is prompt and history.
    tool_chars: int = 0
    #: Digest of the tool schemas and leading instructions: two calls share a cache only when it matches.
    prefix: str = ""
    ms: int = 0
    status: int = 200
    start_ms: int = 0
    ttft_ms: int = 0
    usd: float = 0.0


class UnpricedModelError(RuntimeError):
    """A case used a model the bench has no price for, so its cost would be a guess."""


def usage_of(body: bytes, content_type: str) -> dict[str, Any]:
    """Return the usage block of a reply: the JSON body's, or the last one a stream carried."""
    if "text/event-stream" not in content_type:
        try:
            parsed = json.loads(body)
        except ValueError:
            return {}
        return _usage_in(parsed)
    found: dict[str, Any] = {}
    for line in body.splitlines():
        if not line.startswith(_SSE_DATA):
            continue
        try:
            event = json.loads(line[len(_SSE_DATA) :])
        except ValueError:
            continue
        found = _usage_in(event) or found
    return found


def _usage_in(event: object) -> dict[str, Any]:
    if not isinstance(event, dict):
        return {}
    usage = event.get("usage")
    if isinstance(usage, dict):
        # cast: a parsed JSON object's keys are strings.
        return cast("dict[str, Any]", usage)
    return _usage_in(event.get("response")) if "response" in event else {}


def read_call(path: str, request: Mapping[str, Any], usage: Mapping[str, Any]) -> WireCall:
    """Build the call from the request body and the reply's usage, in either OpenAI dialect."""
    details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
    out = usage.get("output_tokens_details") or usage.get("completion_tokens_details") or {}
    lifetimes = details.get("cache_write_tokens_details") or {}
    tools = request.get("tools") or []
    schemas = json.dumps(tools, sort_keys=True)
    return WireCall(
        case_id=current_case_id(),
        path=path,
        model=str(request.get("model") or ""),
        input=int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
        cached=int(details.get("cached_tokens") or 0),
        written=int(details.get("cache_write_tokens") or 0),
        written_12h=int(lifetimes.get("ttl_12h_tokens") or 0),
        output=int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
        reasoning=int(out.get("reasoning_tokens") or 0),
        tools=len(tools),
        tool_chars=len(schemas) if tools else 0,
        prefix=hashlib.sha256((schemas + _leading(request)).encode()).hexdigest()[:12],
    )


def _leading(request: Mapping[str, Any]) -> str:
    """Return the first instruction message as sent, the part every user of an agent should share."""
    messages = request.get("input") or request.get("messages")
    if not isinstance(messages, list) or not messages:
        return ""
    return json.dumps(messages[0], sort_keys=True)


def price_of(model: str, prices: Mapping[str, WirePrice]) -> WirePrice:
    """Return model's price, matched without its provider prefix; raise when there is none."""
    price = prices.get(model) or prices.get(model.rpartition("/")[2])
    if price is None:
        raise UnpricedModelError(f"no [wire_prices] entry for {model!r} in config.toml")
    return price


def cost_of(call: WireCall, prices: Mapping[str, WirePrice]) -> float:
    """Return what the call cost: cached, written and plain input each at its own rate."""
    if not (call.input or call.output):
        return 0.0
    p = price_of(call.model, prices)
    long = bool(p.long_above) and call.input > p.long_above
    plain = max(call.input - call.cached - call.written, 0)
    into = (
        plain * p.input
        + call.cached * p.cached
        + (call.written - call.written_12h) * p.written
        + call.written_12h * p.written_12h
    )
    return (
        into * (p.long_input_x if long else 1.0)
        + call.output * p.output * (p.long_output_x if long else 1.0)
    ) / _PER_MILLION


def summarize(calls: Iterable[WireCall], prices: Mapping[str, WirePrice]) -> dict[str, Any]:
    """Total one case's calls into the block its journal record carries.

    A model with no price leaves its cost out and its name in unpriced, which stops a cost
    comparison (spend.load_side) and not the run that already paid for the answer.
    """
    kept = list(calls)
    priced_calls: list[WireCall] = []
    usd, unpriced = 0.0, set[str]()
    for call in kept:
        try:
            call_usd = cost_of(call, prices)
            usd += call_usd
            priced_calls.append(replace(call, usd=round(call_usd, 6)))
        except UnpricedModelError:
            unpriced.add(call.model)
            priced_calls.append(call)
    total = {
        "calls": len(kept),
        "failed": sum(c.status >= 400 for c in kept),
        "input": sum(c.input for c in kept),
        "cached": sum(c.cached for c in kept),
        "written": sum(c.written for c in kept),
        "output": sum(c.output for c in kept),
        "reasoning": sum(c.reasoning for c in kept),
        "usd": round(usd, 6),
        "unpriced": sorted(unpriced),
    }
    return {**total, "each": [asdict(c) for c in priced_calls]}


class _Tee(httpx.AsyncByteStream):
    """Pass a reply's bytes through untouched and hand the whole of them over once it ends."""

    def __init__(self, inner: httpx.AsyncByteStream, meter: WireMeter, call: _Pending) -> None:
        self._inner = inner
        self._meter = meter
        self._call = call
        self._seen = bytearray()
        self._first_byte_at: float | None = None
        self._handed_over = False

    @override
    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._inner:
            if self._first_byte_at is None and chunk:
                self._first_byte_at = time.monotonic()
            self._seen += chunk
            yield chunk

    @override
    async def aclose(self) -> None:
        if not self._handed_over:
            self._handed_over = True
            ttft_ms = (
                int((self._first_byte_at - self._call.started) * 1000)
                if self._first_byte_at is not None
                else 0
            )
            self._meter.finish(self._call, bytes(self._seen), ttft_ms=ttft_ms)
        await self._inner.aclose()


@dataclass(frozen=True)
class _Pending:
    """A request on its way, with what is known before the reply ends."""

    call: WireCall
    path: str
    request: Mapping[str, Any]
    started: float
    content_type: str = ""


class WireMeter:
    """Every model call this process makes, grouped by the case it ran under."""

    def __init__(self) -> None:
        self._calls: list[tuple[float, WireCall]] = []
        self._lock = threading.Lock()

    def install(self) -> None:
        """Tap httpx for the life of the process; the clients under test stay the real ones."""
        # cast: send's options pass through untouched, so the tap names none of them.
        real_send = cast("Callable[..., Awaitable[httpx.Response]]", httpx.AsyncClient.send)
        meter = self

        async def send(
            client: httpx.AsyncClient, request: httpx.Request, **options: object
        ) -> httpx.Response:
            path = request.url.path
            if not path.endswith(_MODEL_PATHS):
                return await real_send(client, request, **options)
            # Identity encoding, so the tapped bytes are the text the provider wrote.
            request.headers["accept-encoding"] = "identity"
            body = json.loads(request.content or b"{}")
            pending = _Pending(read_call(path, body, {}), path, body, time.monotonic())
            response = await real_send(client, request, **options)
            pending = replace(
                pending,
                call=replace(pending.call, status=response.status_code),
                content_type=response.headers.get("content-type", ""),
            )
            if response.is_closed:
                meter.finish(pending, response.content)
            elif isinstance(response.stream, httpx.AsyncByteStream):
                response.stream = _Tee(response.stream, meter, pending)
            return response

        patch.object(httpx.AsyncClient, "send", send).start()

    def finish(self, pending: _Pending, body: bytes, *, ttft_ms: int = 0) -> None:
        """Record a call from the usage its reply carried."""
        read = read_call(pending.path, pending.request, usage_of(body, pending.content_type))
        call = replace(
            read,
            # The case is the one the request left under; a stream may be closed outside it.
            case_id=pending.call.case_id,
            status=pending.call.status,
            ms=int((time.monotonic() - pending.started) * 1000),
            ttft_ms=ttft_ms,
        )
        with self._lock:
            self._calls.append((pending.started, call))

    def of_case(self, case_id: str) -> list[WireCall]:
        with self._lock:
            matching = [(started, c) for started, c in self._calls if c.case_id == case_id]
        if not matching:
            return []
        t0 = min(started for started, _c in matching)
        return [
            replace(c, start_ms=int((started - t0) * 1000))
            for started, c in sorted(matching, key=lambda item: item[0])
        ]
