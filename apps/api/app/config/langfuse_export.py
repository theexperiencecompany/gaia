"""Slims LangChain's wrapper spans on their way to Langfuse, so each text is stored once per trace.

Every graph node, router and nested run repeats the whole conversation its model and tool calls
already carry: 84% of what GAIA sent. A wrapper keeps only text its trace has not recorded yet, and
a run's root also keeps the user's message and the final reply, which Langfuse shows for the trace.
Runs on the exporter's own thread, never on a reply's.
"""

from collections import OrderedDict
from collections.abc import Iterator, Sequence, Set as AbstractSet
from dataclasses import dataclass
import json
import threading
from typing import override

from langfuse import LangfuseOtelSpanAttributes as Attr
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.util.types import AttributeValue
from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError

from shared.py.wide_events import log

_WRAPPER_TYPES = frozenset({"chain", "agent"})
_JSON: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
_IO_KEYS = (Attr.OBSERVATION_INPUT, Attr.OBSERVATION_OUTPUT)

#: A payload this short (a route, a finish, a parsed decision) stays exactly as it was.
SMALL_PAYLOAD_CHARS = 2_000
#: Shorter strings are roles, enums and keys, not text anyone would look for.
MIN_TEXT_CHARS = 24
#: The most of the user's message or the reply a root shows in the trace list.
ROOT_TEXT_CHARS = 2_000
#: Forgetting an old trace only means its next wrapper repeats some text.
MAX_TRACKED_TRACES = 128

#: The most trace text that waits for a slow collector; the SDK's own limit counts spans, and
#: 2,048 of them held 238 MB after twenty messages.
MAX_WAITING_CHARS = 48 * 1024 * 1024
#: Past this only the calls themselves wait: a wrapper mostly repeats what they carry.
MAX_WAITING_CHARS_WITH_WRAPPERS = MAX_WAITING_CHARS // 2
#: The most spans that wait, however short.
MAX_WAITING_SPANS = 2_000
#: The SDK's own queue. Always the larger: it evicts a span without telling the backlog, whose room
#: for it would never come back.
SDK_QUEUE_SPANS = MAX_WAITING_SPANS + 48


class TraceBacklog:
    """The spans waiting for the collector, bounded by their text: past the limit a new one is dropped.

    admit runs where a span ends, before the SDK queues it; settle once its batch was sent or given up.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chars = 0
        self._spans = 0
        self._dropped = 0

    def admit(self, span: ReadableSpan) -> bool:
        """Count the span as waiting, or return False when there is no room for it."""
        attributes = span.attributes or {}
        size = _text_chars(span)
        is_wrapper = attributes.get(Attr.OBSERVATION_TYPE) in _WRAPPER_TYPES
        limit = MAX_WAITING_CHARS_WITH_WRAPPERS if is_wrapper else MAX_WAITING_CHARS
        with self._lock:
            has_room = self._chars + size <= limit and self._spans < MAX_WAITING_SPANS
            if has_room:
                self._chars += size
                self._spans += 1
            else:
                self._dropped += 1
            nothing_waits = self._spans == 0
        if nothing_waits:
            # Larger than the whole backlog: no batch follows that would report it.
            self.settle(())
        return has_room

    def settle(self, spans: Sequence[ReadableSpan]) -> None:
        """Take the batch off the backlog, and report what was dropped while it was full."""
        size = sum(_text_chars(span) for span in spans)
        with self._lock:
            self._chars -= size
            self._spans -= len(spans)
            dropped, self._dropped = self._dropped, 0
            waiting = self._chars
        if dropped:
            log.warning(
                "langfuse_backlog_full",
                spans_dropped=dropped,
                waiting_chars=waiting,
                hint="the collector is slower than the traces, or a span is larger than the limit; "
                "these spans are missing there",
            )


def _text_chars(span: ReadableSpan) -> int:
    return sum(len(value) for value in (span.attributes or {}).values() if isinstance(value, str))


class SlimSpanExporter(SpanExporter):
    """Hand spans to the real exporter with the repeated text of wrapper spans removed."""

    def __init__(self, exporter: SpanExporter, backlog: TraceBacklog) -> None:
        self._exporter = exporter
        self._backlog = backlog
        self._recorded: OrderedDict[int, set[int]] = OrderedDict()

    @override
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        """Export the slimmed batch; its text counts as recorded only once it was delivered."""
        sent: dict[int, set[int]] = {}
        try:
            result = self._exporter.export([self._slim_or_whole(span, sent) for span in spans])
        finally:
            self._backlog.settle(spans)
        if result is SpanExportResult.SUCCESS:
            self._remember(sent)
        return result

    @override
    def shutdown(self) -> None:
        """Stop the real exporter."""
        self._exporter.shutdown()

    @override
    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        """Flush the real exporter; nothing waits here."""
        return self._exporter.force_flush(timeout_millis)

    def _remember(self, sent: dict[int, set[int]]) -> None:
        for trace_id, texts in sent.items():
            self._recorded.setdefault(trace_id, set()).update(texts)
            self._recorded.move_to_end(trace_id)
        while len(self._recorded) > MAX_TRACKED_TRACES:
            self._recorded.popitem(last=False)

    def _slim_or_whole(self, span: ReadableSpan, sent: dict[int, set[int]]) -> ReadableSpan:
        try:
            return self._slim(span, sent)
        except Exception as exc:
            log.warning(
                "langfuse_slim_span_failed",
                span_name=span.name,
                error_type=type(exc).__name__,
                hint="span exported whole; the run itself is unaffected",
            )
            return span

    def _slim(self, span: ReadableSpan, sent: dict[int, set[int]]) -> ReadableSpan:
        attributes = dict(span.attributes or {})
        kind = attributes.get(Attr.OBSERVATION_TYPE)
        trace_id = span.context.trace_id if span.context else 0
        texts = _TraceTexts(
            recorded=self._recorded.get(trace_id, frozenset()), new=sent.setdefault(trace_id, set())
        )
        if kind in _WRAPPER_TYPES:
            is_root = span.parent is None or Attr.AS_ROOT in attributes
            for key in _IO_KEYS:
                raw = attributes.pop(key, None)
                kept = _slim_payload(raw, key, texts, is_root=is_root)
                if kept is not None:
                    attributes[key] = kept
            return _with_attributes(span, attributes)

        for key in _IO_KEYS:
            raw = attributes.get(key)
            if isinstance(raw, str):
                # A tool's bare JSON answer is one string in the message that carries it.
                texts.new.add(hash(raw))
                texts.take_new(_parse(raw))
        if kind == "span" and Attr.AS_ROOT in attributes:
            # A seeded finish_task span claims to be the root, so its outcome replaced the reply.
            del attributes[Attr.AS_ROOT]
            return _with_attributes(span, attributes)
        return span


@dataclass(frozen=True)
class _TraceTexts:
    """The texts one trace has stored: in delivered batches, and in the batch being built."""

    recorded: AbstractSet[int]
    new: set[int]

    def take_new(self, payload: JsonValue) -> dict[str, JsonValue]:
        """Return the texts the trace has not stored yet by place, counting them as stored."""
        found: dict[str, JsonValue] = {}
        for path, text in _texts(payload):
            digest = hash(text)
            if digest not in self.recorded and digest not in self.new:
                found[path] = text
                self.new.add(digest)
        return found


def _slim_payload(
    raw: AttributeValue | None, key: str, texts: _TraceTexts, *, is_root: bool
) -> str | None:
    """Return what a wrapper's input or output keeps; None when its calls carry all of it."""
    if not isinstance(raw, str):
        return None
    payload = _parse(raw)
    headline = _headline(payload, key) if is_root else None
    if headline is not None and len(headline) <= ROOT_TEXT_CHARS:
        texts.new.add(hash(headline))
    only_here = texts.take_new(payload)
    if headline is None and len(raw) <= SMALL_PAYLOAD_CHARS:
        return raw
    return _render(headline, only_here)


def _render(headline: str | None, only_here: dict[str, JsonValue]) -> str | None:
    """Return what is left of a payload: the root's text, the text found nowhere else, or both."""
    shown = headline[:ROOT_TEXT_CHARS] if headline is not None else None
    if not only_here:
        return shown
    kept: dict[str, JsonValue] = {"only_here": only_here}
    return json.dumps(kept if shown is None else {"text": shown, **kept}, ensure_ascii=False)


class _Block(BaseModel):
    text: str | None = None


class _Message(BaseModel):
    speaker: str = Field(alias="type")
    content: str | list[_Block | str] | None = None

    def text(self) -> str:
        """Return what the message says, without its tool calls and reasoning blocks."""
        if isinstance(self.content, str):
            return self.content
        blocks = (block if isinstance(block, str) else block.text for block in self.content or [])
        return "\n".join(text for text in blocks if text)


class _Run(BaseModel):
    """What a root span was given or returned: a graph's state, or a model's messages."""

    query: str | None = None
    messages: list[_Message] = []


def _as_run(payload: JsonValue) -> _Run:
    if isinstance(payload, list):
        payload = {"messages": payload}
    elif isinstance(payload, dict) and "content" in payload:
        payload = {"messages": [payload]}
    try:
        return _Run.model_validate(payload)
    except ValidationError:
        return _Run()


def _headline(payload: JsonValue, key: str) -> str | None:
    """Return the user's message of a run's input, or what the run last said in its output."""
    run = _as_run(payload)
    if key == Attr.OBSERVATION_INPUT:
        said = (message.text() for message in reversed(run.messages) if message.speaker == "human")
        return run.query or next(filter(None, said), None)
    closing: str | None = None
    for message in reversed(run.messages):
        if message.speaker == "human":
            break  # what came before is an earlier turn's reply
        text = message.text()
        if message.speaker == "ai" and text:
            return text
        closing = closing or text or None
    return closing


def _parse(raw: str) -> JsonValue:
    try:
        return _JSON.validate_json(raw)
    except ValueError:
        return raw


def _texts(value: JsonValue, path: str = "") -> Iterator[tuple[str, str]]:
    """Yield every text in a payload with where it sits; ids are not text."""
    if isinstance(value, str):
        if len(value) >= MIN_TEXT_CHARS:
            yield path, value
    elif isinstance(value, dict):
        for key, child in value.items():
            if key != "id":
                # A key with a dot or bracket of its own is quoted, so two places never share a path.
                place = key if key.isidentifier() else f"[{json.dumps(key, ensure_ascii=False)}]"
                yield from _texts(child, f"{path}.{place}" if path else place)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _texts(child, f"{path}[{index}]")


def _with_attributes(span: ReadableSpan, attributes: dict[str, AttributeValue]) -> ReadableSpan:
    """Copy an ended span, which is read-only, with other attributes."""
    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=attributes,
        events=span.events,
        links=span.links,
        kind=span.kind,
        status=span.status,
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )
