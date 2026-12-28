"""Langfuse client + LangChain CallbackHandler.

Activates only when LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, and
LANGFUSE_HOST are all set; missing any one is a silent no-op so dev runs
without keys stay quiet.

Trace association lives in RunnableConfig.metadata["langfuse_trace_id"]
(the standard Langfuse LangChain pattern). trace_id_for_message seeds a
deterministic ID from the GAIA assistant message_id so /feedback can
re-derive it without persisting anything.
"""

import base64
import os
import threading
from typing import cast
from weakref import WeakValueDictionary

from langfuse import Langfuse, __version__ as langfuse_version
from langfuse.langchain import CallbackHandler
from langfuse.span_filter import is_default_export_span
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter

from app.config.langfuse_export import SDK_QUEUE_SPANS, SlimSpanExporter, TraceBacklog
from app.config.settings import settings
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers
from shared.py.wide_events import log

# Not an SDK timeout: auth_check retries internally and takes ~120s against
# an unreachable host regardless of the value passed (measured at 2s and 5s).
LANGFUSE_AUTH_CHECK_WAIT_SECONDS = 5

# The SDK's 5s budget is shared by serialization and every retry, so a flapping
# collector spent it before the request left and reported a 0.3s read timeout.
LANGFUSE_EXPORT_TIMEOUT_SECONDS = 10

# 128 spans of LLM payloads reached 16MB: the collector 413s that for good, and the
# home tunnel's ~3.6MB/s upload let smaller ones outlive the timeout. 32 keeps ~4MB.
LANGFUSE_FLUSH_AT = 32

# Langfuse 4.6.1 discards the flush_at argument when LANGFUSE_FLUSH_AT is unset
# and falls back to 512 spans, so the variable is the only knob that works.
LANGFUSE_FLUSH_AT_ENV = "LANGFUSE_FLUSH_AT"
# OpenTelemetry's queue size; Langfuse has no argument for it.
SDK_QUEUE_ENV = "OTEL_BSP_MAX_QUEUE_SIZE"

# One handler per trace, alive while any run config still references it. LangGraph
# merges callbacks inherited from the parent run with the child config's own list,
# so distinct handlers on the same trace each emit a full duplicate span tree.
_SEEDED_HANDLERS: WeakValueDictionary[str, CallbackHandler] = WeakValueDictionary()

# The lazy-provider key this module registers; the key is part of the contract.
LANGFUSE_PROVIDER_NAME = "langfuse"


def langfuse_configured() -> bool:
    """Return True only when all three Langfuse env vars are non-blank.

    Matches LazyLoader's missing-value semantics — whitespace-only strings
    count as missing.
    """
    return all(
        isinstance(value, str) and value.strip()
        for value in (
            settings.LANGFUSE_PUBLIC_KEY,
            settings.LANGFUSE_SECRET_KEY,
            settings.LANGFUSE_HOST,
        )
    )


def _configure_export_env() -> None:
    """Set the variables the SDK reads its batch and queue sizes from.

    The queue size is not a default: the backlog counts on it.
    """
    os.environ.setdefault(LANGFUSE_FLUSH_AT_ENV, str(LANGFUSE_FLUSH_AT))
    os.environ[SDK_QUEUE_ENV] = str(SDK_QUEUE_SPANS)


def _span_exporter(
    host: str, public_key: str, secret_key: str, backlog: TraceBacklog
) -> SpanExporter:
    """Build the exporter the SDK would, behind the one that slims wrapper spans.

    A client given its own exporter leaves the endpoint, headers and timeout to it.
    """
    credentials = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    return SlimSpanExporter(
        OTLPSpanExporter(
            endpoint=f"{host}/api/public/otel/v1/traces",
            headers={
                "Authorization": f"Basic {credentials}",
                "x-langfuse-sdk-name": "python",
                "x-langfuse-sdk-version": langfuse_version,
                "x-langfuse-public-key": public_key,
            },
            timeout=LANGFUSE_EXPORT_TIMEOUT_SECONDS,
        ),
        backlog,
    )


@lazy_provider(
    name=LANGFUSE_PROVIDER_NAME,
    required_keys=[
        settings.LANGFUSE_PUBLIC_KEY,
        settings.LANGFUSE_SECRET_KEY,
        settings.LANGFUSE_HOST,
    ],
    auto_initialize=True,
    strategy=MissingKeyStrategy.SILENT,
)
def init_langfuse() -> Langfuse:
    """Construct the process-wide Langfuse client and verify reachability.

    A successful construction does not test the network — the SDK's background
    flush thread swallows errors, so bad creds/DNS/TLS normally show up as zero
    traces with no log line. The reachability check therefore runs off the
    startup path (see LANGFUSE_AUTH_CHECK_WAIT_SECONDS) instead of blocking it.
    """
    host, public_key, secret_key = (
        settings.LANGFUSE_HOST,
        settings.LANGFUSE_PUBLIC_KEY,
        settings.LANGFUSE_SECRET_KEY,
    )
    if not (host and public_key and secret_key):
        raise ValueError("Langfuse needs its host, public key and secret key")
    # Sentry's OTel integration sets the global TracerProvider first, so the
    # SDK's `environment` kwarg never reaches the OTel Resource; the env var is
    # the path it reads instead. Both are set deliberately.
    os.environ["LANGFUSE_TRACING_ENVIRONMENT"] = settings.ENV
    _configure_export_env()
    # Isolated TracerProvider (langfuse's "Option C"): falling back to Sentry's
    # global provider drops per-trace attributes (session_id, user_id) —
    # confirmed via prod/dev trace comparison. Orphaned-looking spans are the trade-off.
    backlog = TraceBacklog()

    def has_room(span: ReadableSpan) -> bool:
        return is_default_export_span(span) and backlog.admit(span)

    client = Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        host=host,
        environment=settings.ENV,
        tracer_provider=TracerProvider(),
        span_exporter=_span_exporter(host, public_key, secret_key, backlog),
        should_export_span=has_room,
        timeout=LANGFUSE_EXPORT_TIMEOUT_SECONDS,
        flush_at=LANGFUSE_FLUSH_AT,
    )
    # Diagnostic only — a Langfuse outage costs a bounded wait, not the SDK's
    # full retry budget. Daemon so a still-running check can't block shutdown.
    checker = threading.Thread(
        target=_log_reachability, args=(client,), name="langfuse-auth-check", daemon=True
    )
    checker.start()
    checker.join(LANGFUSE_AUTH_CHECK_WAIT_SECONDS)
    if checker.is_alive():
        log.warning(
            "langfuse_reachability_check_timed_out",
            host=settings.LANGFUSE_HOST,
            waited_seconds=LANGFUSE_AUTH_CHECK_WAIT_SECONDS,
            hint="Langfuse slow or unreachable; startup continued, traces likely dropped",
        )
    return client


def _log_reachability(client: Langfuse) -> None:
    """Report whether Langfuse is reachable and the keys are accepted.

    Runs off the startup path (see the caller), so it may log after the process
    is already serving — or not at all, if the process exits first.
    """
    try:
        if client.auth_check():
            log.info("langfuse_ready", host=settings.LANGFUSE_HOST, environment=settings.ENV)
        else:
            log.warning(
                "langfuse_auth_check_failed",
                host=settings.LANGFUSE_HOST,
                hint="public/secret keys rejected; traces will be dropped",
            )
    except Exception as exc:
        log.warning(
            "langfuse_reachability_check_failed",
            host=settings.LANGFUSE_HOST,
            error=str(exc),
            error_type=type(exc).__name__,
            hint="DNS/TLS/network — traces will be queued and likely dropped",
        )


def build_langfuse_callback(trace_seed: str | None = None) -> CallbackHandler | None:
    """LangChain callback bound to the global client, or None if disabled.

    A seed pins the run tree to one trace and shares one handler across nested
    graphs (LangGraph merges inherited callbacks with child config callbacks, so
    duplicate handlers would record every span twice).
    """
    if not langfuse_configured():
        return None
    # The handler resolves the process-wide client by public key. Initialize it
    # first, or the SDK creates one with its own defaults and our export budget
    # (timeout, batch size) never applies.
    providers.get(LANGFUSE_PROVIDER_NAME)
    if trace_seed:
        trace_id = Langfuse.create_trace_id(seed=trace_seed)
        handler = _SEEDED_HANDLERS.get(trace_id)
        if handler is None:
            handler = CallbackHandler(trace_context={"trace_id": trace_id})
            _SEEDED_HANDLERS[trace_id] = handler
        return handler
    return CallbackHandler()


def emit_finish_observation(
    *,
    outcome: str,
    refused: bool,
    agent_name: str,
    trace_seed: str | None = None,
) -> None:
    """Record one finish_task declaration as a span on the run's trace.

    finish_task is a graph node, never a tool call, so no TOOL span exists for
    it; without this the run's declared outcome is invisible in Langfuse.
    Telemetry must never break a finish, so a failed emit only logs.
    """
    if not langfuse_configured():
        return
    try:
        client = cast("Langfuse | None", providers.get(LANGFUSE_PROVIDER_NAME))
        if client is None:
            return
        span = client.start_observation(
            name="finish_task",
            as_type="span",
            level="WARNING" if refused else "DEFAULT",
            metadata={"outcome": outcome, "refused": refused, "agent": agent_name},
            output={"outcome": outcome, "refused": refused},
            trace_context=(
                {"trace_id": Langfuse.create_trace_id(seed=trace_seed)} if trace_seed else None
            ),
        )
        span.end()
    except Exception as exc:
        log.warning(
            "langfuse_finish_observation_failed",
            error_type=type(exc).__name__,
            hint="finish_task span dropped; the run itself is unaffected",
        )


def trace_id_for_message(message_id: str) -> str | None:
    """Deterministic Langfuse trace_id seeded from a GAIA assistant message_id."""
    if not langfuse_configured():
        return None
    return Langfuse.create_trace_id(seed=message_id)
