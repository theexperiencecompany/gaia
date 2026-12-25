"""Sentry configuration for error tracking and performance monitoring."""

from collections.abc import Callable, Mapping
from contextvars import ContextVar
import re
from types import TracebackType
from typing import Protocol, TypedDict, cast

from loguru import logger as _loguru
from pydantic import BaseModel, ConfigDict, ValidationError
import sentry_sdk
from sentry_sdk.consts import OP
from sentry_sdk.integrations.langchain import LangchainIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.loguru import LoguruIntegration
from sentry_sdk.types import Event, Hint

from app.config.deployment import DeploymentKind
from app.config.loggers import REQUEST_LOGGER_NAME
from app.config.sentry_scrub import scrub_request
from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.utils.narrowing import is_json_object
from shared.py.logging import (
    ARQ_LOGGER_DISPLAY_NAME,
    MCP_USE_LOGGER_DISPLAY_NAME,
    OTEL_LOGGER_DISPLAY_NAME,
    env_context,
)
from shared.py.wide_events import (
    BOUNDARY_FAILURE_MESSAGE,
    BOUNDARY_LOGGER_NAMES,
    current_event_fields,
    log,
)


class _Level(Protocol):
    no: int
    name: str


class _Exception(Protocol):
    value: BaseException | None


class _Extra(TypedDict, total=False):
    """The one wide-event field the sink routes on; the rest is scrubbed generically."""

    logger_name: str


class _Record(TypedDict):
    """The loguru record fields the Sentry sink reads (loguru's Record is stub-only)."""

    level: _Level
    extra: _Extra
    exception: _Exception | None
    module: str
    message: str


class _Message(Protocol):
    record: _Record


# Direct identifiers never leave the process for Sentry. Pseudonymous ids
# (user_id, trace_id, request_id) stay for correlation; join back to the
# full wide event in Loki via trace_id when the identifying detail is needed.
_PII_KEYS = frozenset({"client_ip", "email", "user_agent", "user_email"})

# ARQ logs a job failure from outside the job's context; ArqIntegration reports it
# itself, with the job's own trace, so the library's line cannot be deduped and is dropped.
_REPORTED_BY_CALLER_LOGGERS = frozenset({ARQ_LOGGER_DISPLAY_NAME})

# Connect attempts only: MCPClient.connect re-reports them with the integration id.
# The library's background session task has no caller in app/, so it stays.
_MCP_USE_CONNECT_DUPLICATES = (
    "OAuth initialization failed",
    "MCP protocol error during initialization",
    "Failed to connect to",
    "Both transport methods failed",
)

# Long enough to tell two messages apart, short enough for a readable issue title.
_FINGERPRINT_MESSAGE_CHARS = 160


def _scrub_pii(extra: Mapping[str, object]) -> dict[str, object]:
    """Drop direct identifiers from wide-event fields, including nested dicts (user.email)."""
    return {
        key: _scrub_pii(value) if is_json_object(value) else value
        for key, value in extra.items()
        if key not in _PII_KEYS
    }


# Spans LangchainIntegration opens around one model call (chat and completion models).
_LLM_CALL_SPAN_OPS = frozenset({OP.GEN_AI_CHAT, OP.GEN_AI_PIPELINE})


class _TraceContext(BaseModel):
    """The two fields of an event's trace context that name the span it was captured in."""

    origin: str | None = None
    op: str | None = None


class _EventContexts(BaseModel):
    trace: _TraceContext = _TraceContext()


class _CapturedSpan(BaseModel):
    """The part of a Sentry event that says which span captured it; other fields are ignored."""

    contexts: _EventContexts = _EventContexts()


def _drop_llm_attempt_errors(event: Event, _hint: Hint) -> Event | None:
    """Drop the error LangchainIntegration captures for every failed model call.

    Every model call runs through ainvoke_llm's retry and fallback policy, and its
    caller reports the failure only once the policy gives up; capturing each
    attempt turned upstream 429s into Sentry errors.
    """
    trace = _CapturedSpan.model_validate(event).contexts.trace
    if trace.origin == LangchainIntegration.origin and trace.op in _LLM_CALL_SPAN_OPS:
        return None
    return event


# Anything a message can vary on: ids, numbers and URLs. Stripping them makes two
# reports of one failure share a fingerprint instead of opening an issue each.
_MESSAGE_VARIABLES = re.compile(
    r"https?://\S+"
    r"|\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    r"|\b[0-9a-fA-F]{8,}\b"
    r"|\d+"
)


class _EventUser(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None


class _EventExtras(BaseModel):
    """The wide-event fields an event carries back from its log record."""

    model_config = ConfigDict(extra="allow")

    user: _EventUser | None = None
    user_id: str | None = None


class _EventTags(BaseModel):
    model_config = ConfigDict(extra="allow")

    logger: str | None = None


class _EventLogEntry(BaseModel):
    formatted: str | None = None
    message: str | None = None


class _EventFields(BaseModel):
    """The parts of a Sentry event before_send reads, as attributes."""

    exception: dict[str, object] | None = None
    extra: _EventExtras = _EventExtras()
    tags: _EventTags = _EventTags()
    logentry: _EventLogEntry = _EventLogEntry()
    message: str | None = None
    logger: str | None = None
    user: _EventUser | None = None


# Set by a tool node around each tool it runs to what it returns to the model as a tool
# result; the run never fails on such an error, so it is the model's to handle, not Sentry's.
tool_error_returned_to_model: ContextVar[Callable[[BaseException], bool] | None] = ContextVar(
    "tool_error_returned_to_model", default=None
)


class _CapturedException(BaseModel):
    """The part of a capture's hint that holds the exception it captured; other keys are ignored."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    exc_info: tuple[type[BaseException], BaseException, TracebackType | None] | None = None


def _drop_tool_errors_returned_to_model(event: Event, hint: Hint) -> Event | None:
    """Drop the error LangchainIntegration captures for a failed tool call its tool node handles.

    The integration captures every exception that leaves a tool, before the node turns it
    into a tool result; an error the node lets propagate still fails the run and is sent.
    """
    returned = tool_error_returned_to_model.get()
    if returned is None:
        return event
    exc_info = _CapturedException.model_validate(hint).exc_info
    if exc_info is None:
        return event
    trace = _CapturedSpan.model_validate(event).contexts.trace
    # The loguru sink tags every event it sends: a logged error is the app's own report, kept.
    logged = _EventFields.model_validate(event).tags.logger is not None
    if (
        trace.origin == LangchainIntegration.origin
        and trace.op == OP.GEN_AI_EXECUTE_TOOL
        and not logged
        and returned(exc_info[1])
    ):
        return None
    return event


def _stable_fingerprint(event: Event) -> list[str] | None:
    """Group a log message by what it says, not by the ids it happens to contain.

    Sentry's default for a message event is its literal text, so a library that
    puts a URL or a user id in the sentence opens a new issue per value. An event
    carrying an exception is left alone: its stack is the better grouping key.
    """
    fields = _EventFields.model_validate(event)
    if fields.exception:
        return None
    message = fields.logentry.formatted or fields.logentry.message or fields.message or ""
    logger_name = fields.tags.logger or fields.logger
    normalised = " ".join(_MESSAGE_VARIABLES.sub("#", str(message)).split())[
        :_FINGERPRINT_MESSAGE_CHARS
    ]
    if not normalised:
        # A blank key would merge every message-less event into one issue.
        return None
    return ["log", str(logger_name or "app"), normalised]


def _attribute_user(event: Event) -> None:
    """Copy the wide event's user id onto the Sentry user, so users-affected counts.

    The id already rides every record's extras, because routes and worker tasks
    stamp the user namespace. Nothing else has to call set_user, and that
    includes ARQ jobs, which have no request to set it from.
    """
    fields = _EventFields.model_validate(event)
    if fields.user is not None and fields.user.id:
        return
    user_id = fields.extra.user.id if fields.extra.user else None
    if not user_id:
        user_id = fields.extra.user_id
    if not user_id:
        # A log line binds only its own kwargs; the request's user rides the event.
        event_user = _EventExtras.model_validate(current_event_fields()).user
        user_id = event_user.id if event_user else None
    if user_id:
        merged = fields.user.model_dump() if fields.user else {}
        event["user"] = {**merged, "id": user_id}


def _before_send(event: Event, hint: Hint) -> Event | None:
    """Decide every event's fate: drop retried LLM attempts and handled tool errors, then scrub, group and attribute it."""
    sent = _drop_llm_attempt_errors(event, hint)
    if sent is None:
        return None
    unhandled = _drop_tool_errors_returned_to_model(sent, hint)
    if unhandled is None:
        return None
    event = scrub_request(unhandled)
    try:
        _attribute_user(event)
        fingerprint = _stable_fingerprint(event)
    except (ValidationError, TypeError, AttributeError) as exc:
        # A hook that raises makes the SDK drop the event: ship it ungrouped instead.
        log.warning("sentry_event_shaping_failed", error_type=type(exc).__name__)
        return event
    if fingerprint is not None and "fingerprint" not in event:
        event["fingerprint"] = fingerprint
    return event


def _before_send_transaction(event: Event, _hint: Hint) -> Event:
    """Scrub a trace's request the way an error's is: a sampled trace carries the same URL."""
    return scrub_request(event)


def _record_is_skipped(record: _Record, logger_name: str | None) -> bool:
    """Return True when this record is a roll-up, or another surface already reports it."""
    if logger_name == REQUEST_LOGGER_NAME:
        return True
    if logger_name in BOUNDARY_LOGGER_NAMES:
        return True
    if logger_name in _REPORTED_BY_CALLER_LOGGERS:
        return True
    if logger_name == MCP_USE_LOGGER_DISPLAY_NAME:
        return str(record["message"]).startswith(_MCP_USE_CONNECT_DUPLICATES)
    if logger_name == OTEL_LOGGER_DISPLAY_NAME:
        # Trace loss is not a user-facing failure: the line stays in Loki.
        return True
    return record["message"] == BOUNDARY_FAILURE_MESSAGE and record["exception"] is None


def _make_sentry_loguru_sink() -> Callable[[object], None]:
    """Return the Loguru sink that is the one path from a log record to a Sentry event.

    Sentry's own Loguru and logging integrations are disabled in init_sentry, so
    every record — app or library (stdlib reaches Loguru via the intercept
    handler) — passes this sink's filters and PII scrub exactly once.
    """

    def _sink(message: object) -> None:
        # loguru hands the sink a Message whose .record is a stub-only TypedDict;
        # cast to the local shape so the field reads are key-checked.
        record: _Record = cast(_Message, message).record
        if record["level"].no < 40:  # below ERROR — skip
            return

        extra: _Extra = record["extra"]
        logger_name = extra.get("logger_name")

        if _record_is_skipped(record, logger_name):
            return

        exc_info = record["exception"]

        with sentry_sdk.new_scope() as scope:
            scope.set_tag("logger", logger_name or "app")
            scope.set_tag("module", record["module"])
            for key, value in _scrub_pii(cast("Mapping[str, object]", extra)).items():
                if key != "logger_name":
                    scope.set_extra(key, value)

            if exc_info is not None and exc_info.value is not None:
                sentry_sdk.capture_exception(exc_info.value)
            else:
                sentry_sdk.capture_message(
                    record["message"],
                    level="fatal" if record["level"].name == "CRITICAL" else "error",
                )

    return _sink


def init_sentry() -> None:
    """Initialize Sentry error tracking if DSN is configured."""

    if not settings.SENTRY_DSN:
        log.info(f"{LogTag.STARTUP} SENTRY_DSN is not configured, skipping Sentry initialization.")
        return

    log.info(f"{LogTag.STARTUP} SENTRY_DSN is configured, initializing Sentry.")
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        # Keep request headers, cookies and client IPs out of Sentry events —
        # the loguru sink already forwards the pseudonymous ids needed to
        # correlate an issue back to its wide event in Loki.
        send_default_pii=False,
        # send_default_pii gates neither: a body carries typed keys, a frame's locals decrypted ones.
        max_request_body_size="never",
        include_local_variables=False,
        traces_sample_rate=0.1 if settings.deployment.kind is DeploymentKind.PRODUCTION else 1.0,
        profiles_sample_rate=0.1 if settings.deployment.kind is DeploymentKind.PRODUCTION else 1.0,
        profile_lifecycle="trace",
        # Both re-send every log record the sink below already forwards, unfiltered and unscrubbed.
        disabled_integrations=[LoguruIntegration(), LoggingIntegration()],
        before_send=_before_send,
        before_send_transaction=_before_send_transaction,
    )
    # The API and the ARQ worker share one project; the Promtail service name tells them apart.
    sentry_sdk.get_global_scope().set_tag("service", env_context().service)

    # Bridge Loguru → Sentry for ERROR and CRITICAL records.
    # Without this, log.error() / log.exception() calls are only visible
    # in Loki (via the wide event) and never reach Sentry.
    _loguru.add(
        _make_sentry_loguru_sink(),
        level="ERROR",
        # Don't enqueue — we want synchronous delivery so Sentry events
        # are captured before a worker task exits or a response is sent.
        enqueue=False,
        catch=True,  # never let a Sentry failure crash the app
    )
