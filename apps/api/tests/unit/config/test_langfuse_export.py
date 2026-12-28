"""What reaches Langfuse: each text once per trace, every model and tool call whole."""

from collections.abc import Sequence
import contextlib
from dataclasses import dataclass
import json
import os
from typing import Annotated, override
from unittest.mock import MagicMock

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langfuse import Langfuse, LangfuseOtelSpanAttributes as Attr
from langfuse.langchain import CallbackHandler
from langfuse.types import TraceContext
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import SpanContext, Status, StatusCode
import pytest

from app.config import langfuse as langfuse_config, langfuse_export
from app.config.langfuse_export import (
    MAX_TRACKED_TRACES,
    MAX_WAITING_CHARS,
    MAX_WAITING_CHARS_WITH_WRAPPERS,
    MAX_WAITING_SPANS,
    MIN_TEXT_CHARS,
    ROOT_TEXT_CHARS,
    SMALL_PAYLOAD_CHARS,
    SlimSpanExporter,
    TraceBacklog,
)

QUESTION = "Can you move my dentist appointment to Friday?"
REPLY = "Done, the dentist is now on Friday at ten."
HISTORY = "h" * (SMALL_PAYLOAD_CHARS + 1)
PARENT = SpanContext(trace_id=1, span_id=99, is_remote=True)


class _Sink(SpanExporter):
    """The real exporter's place: keeps what it was handed."""

    def __init__(self, result: SpanExportResult = SpanExportResult.SUCCESS) -> None:
        self.result = result
        self.spans: list[ReadableSpan] = []
        self.calls: list[str] = []

    @override
    def shutdown(self) -> None:
        self.calls.append("shutdown")

    @override
    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        self.calls.append(f"flush {timeout_millis}")
        return False

    @override
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        return self.result


@dataclass
class _Conversation:
    messages: Annotated[list[AnyMessage], add_messages]


def _span(
    kind: str,
    given: object = None,
    returned: object = None,
    *,
    trace_id: int = 1,
    parent: SpanContext | None = PARENT,
    as_root: bool = False,
) -> ReadableSpan:
    values: dict[str, str | bool] = {Attr.OBSERVATION_TYPE: kind}
    if as_root:
        values[Attr.AS_ROOT] = True
    for key, value in ((Attr.OBSERVATION_INPUT, given), (Attr.OBSERVATION_OUTPUT, returned)):
        if value is not None:
            values[key] = value if isinstance(value, str) else json.dumps(value)
    return ReadableSpan(
        name=f"a {kind}",
        context=SpanContext(trace_id=trace_id, span_id=7, is_remote=False),
        parent=parent,
        attributes=values,
        start_time=10,
        end_time=20,
    )


def _message(speaker: str, content: object) -> dict[str, object]:
    return {"type": speaker, "content": content, "id": "message-id-long-enough-to-be-text"}


def _export(*spans: ReadableSpan) -> list[ReadableSpan]:
    sink = _Sink()
    SlimSpanExporter(sink, TraceBacklog()).export(spans)
    return sink.spans


def _input(span: ReadableSpan) -> object:
    return (span.attributes or {}).get(Attr.OBSERVATION_INPUT)


def _output(span: ReadableSpan) -> object:
    return (span.attributes or {}).get(Attr.OBSERVATION_OUTPUT)


@pytest.mark.parametrize("kind", ["generation", "tool", "retriever", "embedding"])
def test_a_call_is_exported_untouched(kind: str) -> None:
    call = _span(kind, [_message("human", HISTORY)], _message("ai", HISTORY))

    assert _export(call, call) == [call, call]


@pytest.mark.parametrize("kind", ["chain", "agent"])
def test_a_wrapper_drops_what_its_calls_already_carry(kind: str) -> None:
    messages = [_message("human", HISTORY)]

    _, wrapper = _export(
        _span("generation", messages, _message("ai", HISTORY + "!")),
        _span(kind, {"messages": messages}, {"messages": [_message("ai", HISTORY + "!")]}),
    )

    assert _input(wrapper) is None
    assert _output(wrapper) is None


def test_a_tools_json_answer_is_recognised_in_its_message() -> None:
    answer = json.dumps({"events": [HISTORY]})

    _, wrapper = _export(
        _span("tool", None, answer), _span("chain", None, {"messages": [_message("tool", answer)]})
    )

    assert _output(wrapper) is None


def test_text_no_call_carries_stays_once_with_its_place() -> None:
    state = {"messages": [_message("human", HISTORY)], "notes": ["é" * MIN_TEXT_CHARS]}

    _, first, second = _export(
        _span("generation", [_message("human", HISTORY)]),
        _span("chain", state),
        _span("chain", state),
    )

    assert _input(first) == json.dumps(
        {"only_here": {"notes[0]": "é" * MIN_TEXT_CHARS}}, ensure_ascii=False
    )
    assert _input(second) is None


def test_two_places_that_read_alike_both_keep_their_text() -> None:
    state = {"é.b": HISTORY, "é": {"b": HISTORY + "!"}}

    [wrapper] = _export(_span("chain", state))

    assert json.loads(str(_input(wrapper))) == {
        "only_here": {'["é.b"]': HISTORY, "é.b": HISTORY + "!"}
    }


def test_ids_and_words_too_short_to_be_text_are_dropped() -> None:
    state = {"messages": [_message("human", HISTORY)], "lane": "x" * (MIN_TEXT_CHARS - 1)}

    _, wrapper = _export(_span("tool", HISTORY), _span("chain", state))

    assert _input(wrapper) is None


def test_a_small_payload_stays_whole_and_counts_as_recorded() -> None:
    small = "s" * SMALL_PAYLOAD_CHARS

    route, repeat = _export(_span("chain", small, "tools"), _span("chain", {"a": small, "b": "c"}))

    assert _input(route) == small
    assert _output(route) == "tools"
    assert _input(repeat) is None


def test_a_wrapper_with_no_call_keeps_its_text() -> None:
    [wrapper] = _export(_span("chain", HISTORY))

    assert json.loads(str(_input(wrapper))) == {"only_here": {"": HISTORY}}


def test_a_failed_wrapper_keeps_everything_but_the_repeats() -> None:
    failed = ReadableSpan(
        name="tools",
        context=SpanContext(trace_id=1, span_id=7, is_remote=False),
        parent=PARENT,
        attributes={
            Attr.OBSERVATION_TYPE: "chain",
            Attr.OBSERVATION_INPUT: HISTORY,
            Attr.OBSERVATION_LEVEL: "ERROR",
            Attr.OBSERVATION_STATUS_MESSAGE: "calendar refused",
            Attr.TRACE_USER_ID: "user",
            Attr.TRACE_SESSION_ID: "session",
            f"{Attr.OBSERVATION_METADATA}.langgraph_node": "tools",
        },
        status=Status(StatusCode.ERROR, "calendar refused"),
        start_time=10,
        end_time=20,
    )

    _, slim = _export(_span("tool", HISTORY), failed)

    assert slim.attributes == {
        key: value
        for key, value in (failed.attributes or {}).items()
        if key != Attr.OBSERVATION_INPUT
    }
    for field in (
        "name", "context", "parent", "resource", "events", "links", "kind", "status",
        "start_time", "end_time", "instrumentation_scope",
    ):  # fmt: skip
        assert getattr(slim, field) == getattr(failed, field), field


@pytest.mark.parametrize(
    ("parent", "as_root"), [(None, False), (PARENT, True)], ids=["no parent", "seeded trace"]
)
def test_a_root_shows_the_message_and_the_reply(parent: SpanContext | None, as_root: bool) -> None:
    messages = [_message("human", QUESTION), _message("system", HISTORY)]
    answered = [
        *messages,
        _message("ai", [{"type": "text", "text": REPLY}]),
        _message("tool", "ok"),
    ]

    _, run = _export(
        _span("generation", messages, _message("ai", REPLY)),
        _span(
            "chain", {"messages": messages}, {"messages": answered}, parent=parent, as_root=as_root
        ),
    )

    assert _input(run) == QUESTION
    assert _output(run) == REPLY


def test_a_model_called_directly_is_a_root_too() -> None:
    messages = [_message("human", HISTORY), _message("human", QUESTION)]
    reply = _message(
        "ai", [REPLY, {"type": "reasoning"}, {"type": "text", "text": "Anything else?"}]
    )

    _, run = _export(
        _span("generation", messages, reply), _span("chain", messages, reply, parent=None)
    )

    assert _input(run) == QUESTION
    assert _output(run) == f"{REPLY}\nAnything else?"


def test_a_root_of_another_shape_keeps_its_text() -> None:
    odd = {"messages": [["human", HISTORY]]}

    [run] = _export(_span("chain", odd, "resumed", parent=None))

    assert json.loads(str(_input(run))) == {"only_here": {"messages[0][1]": HISTORY}}
    assert _output(run) == "resumed"


def test_a_root_prefers_the_query_over_the_last_human_message() -> None:
    state = {"query": QUESTION, "messages": [_message("human", "context: today is Monday")]}

    [run] = _export(_span("chain", state, parent=None))

    assert json.loads(str(_input(run))) == {
        "text": QUESTION,
        "only_here": {"messages[0].content": "context: today is Monday"},
    }


def test_a_root_that_ends_on_a_tool_shows_its_last_word_not_an_older_reply() -> None:
    messages = [
        _message("ai", REPLY),
        _message("human", QUESTION),
        _message("ai", [{"type": "function_call"}]),
        _message("tool", "Finished: moved to Friday"),
    ]

    _, run = _export(
        _span("generation", messages), _span("chain", None, {"messages": messages}, parent=None)
    )

    assert _output(run) == "Finished: moved to Friday"


def test_a_long_root_message_is_cut_but_not_lost() -> None:
    query = "q" * (ROOT_TEXT_CHARS + 1)

    [alone] = _export(_span("chain", {"query": query}, parent=None))
    _, repeated = _export(_span("tool", query), _span("chain", {"query": query}, parent=None))

    assert json.loads(str(_input(alone))) == {
        "text": query[:ROOT_TEXT_CHARS],
        "only_here": {"query": query},
    }
    assert _input(repeated) == query[:ROOT_TEXT_CHARS]


def test_a_finish_span_no_longer_replaces_the_reply_of_its_trace() -> None:
    """Regression: a seeded finish_task span claimed the root, so the trace list showed its outcome."""
    [finish] = _export(_span("span", None, {"outcome": "done"}, as_root=True))

    assert finish.attributes == {
        Attr.OBSERVATION_TYPE: "span",
        Attr.OBSERVATION_OUTPUT: '{"outcome": "done"}',
    }


def test_traces_do_not_share_what_they_recorded() -> None:
    _, other = _export(_span("tool", HISTORY), _span("chain", HISTORY, trace_id=2))

    assert HISTORY in str(_input(other))


@pytest.mark.parametrize("delivered", [True, False])
def test_text_counts_as_recorded_only_once_delivered(delivered: bool) -> None:
    sink = _Sink(SpanExportResult.SUCCESS if delivered else SpanExportResult.FAILURE)
    exporter = SlimSpanExporter(sink, TraceBacklog())

    assert exporter.export([_span("generation", HISTORY)]) is sink.result
    exporter.export([_span("chain", HISTORY)])

    assert (_input(sink.spans[-1]) is None) is delivered


def test_only_the_oldest_trace_is_forgotten() -> None:
    sink = _Sink()
    exporter = SlimSpanExporter(sink, TraceBacklog())
    for trace_id in range(MAX_TRACKED_TRACES):
        exporter.export([_span("tool", HISTORY, trace_id=trace_id)])
    exporter.export([_span("tool", QUESTION, trace_id=0)])  # trace 1 is now the oldest
    exporter.export([_span("tool", HISTORY, trace_id=MAX_TRACKED_TRACES)])

    exporter.export([_span("chain", HISTORY, trace_id=trace_id) for trace_id in (0, 1, 2)])

    assert [_input(span) is None for span in sink.spans[-3:]] == [True, False, True]


def test_a_span_that_cannot_be_slimmed_goes_out_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    log = MagicMock()
    monkeypatch.setattr(langfuse_export, "log", log)
    monkeypatch.setattr(langfuse_export, "_with_attributes", MagicMock(side_effect=TypeError))
    broken, call = _span("chain", HISTORY), _span("tool", "fine")

    assert _export(broken, call) == [broken, call]
    log.warning.assert_called_once_with(
        "langfuse_slim_span_failed",
        span_name="a chain",
        error_type="TypeError",
        hint="span exported whole; the run itself is unaffected",
    )


def test_flush_and_shutdown_reach_the_real_exporter() -> None:
    sink = _Sink()
    exporter = SlimSpanExporter(sink, TraceBacklog())

    assert exporter.force_flush(5) is False
    exporter.shutdown()

    assert sink.calls == ["flush 5", "shutdown"]


def test_the_client_sends_through_the_slimming_exporter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "environ", dict(os.environ))
    http, client = MagicMock(), MagicMock()
    monkeypatch.setattr(langfuse_config, "OTLPSpanExporter", http)
    monkeypatch.setattr(langfuse_config, "Langfuse", client)
    monkeypatch.setattr(langfuse_config, "langfuse_version", "4.6.1")
    for name, value in (("HOST", "https://lf.test"), ("PUBLIC_KEY", "pk"), ("SECRET_KEY", "sk")):
        monkeypatch.setattr(langfuse_config.settings, f"LANGFUSE_{name}", value)

    langfuse_config.init_langfuse().loader_func()

    http.assert_called_once_with(
        endpoint="https://lf.test/api/public/otel/v1/traces",
        headers={
            "Authorization": "Basic cGs6c2s=",
            "x-langfuse-sdk-name": "python",
            "x-langfuse-sdk-version": "4.6.1",
            "x-langfuse-public-key": "pk",
        },
        timeout=langfuse_config.LANGFUSE_EXPORT_TIMEOUT_SECONDS,
    )
    exporter = client.call_args.kwargs["span_exporter"]
    assert isinstance(exporter, SlimSpanExporter)
    assert exporter._exporter is http.return_value
    has_room = client.call_args.kwargs["should_export_span"]
    foreign = _span("tool", "x")
    assert has_room(foreign) is False  # no scope of Langfuse's or an LLM library's
    assert exporter._backlog.admit(foreign) is True


@pytest.mark.parametrize("missing", ["HOST", "PUBLIC_KEY", "SECRET_KEY"])
def test_no_client_is_built_without_every_key(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HOST", "PUBLIC_KEY", "SECRET_KEY"):
        value = None if name == missing else "set"
        monkeypatch.setattr(langfuse_config.settings, f"LANGFUSE_{name}", value)

    with pytest.raises(ValueError, match="^Langfuse needs its host, public key and secret key$"):
        langfuse_config.init_langfuse().loader_func()


def test_a_real_graph_run_records_each_text_once() -> None:
    """The SDK's own spans, in the order LangGraph ends them."""
    sink = _Sink()
    client = Langfuse(
        public_key="pk-slim-test",
        secret_key="sk",  # pragma: allowlist secret
        host="http://127.0.0.1:9",
        tracer_provider=TracerProvider(),
        span_exporter=SlimSpanExporter(sink, TraceBacklog()),
    )
    model = FakeListChatModel(responses=[REPLY])
    graph = StateGraph(_Conversation)
    graph.add_node("agent", lambda state: {"messages": [model.invoke(state.messages)]})
    graph.add_edge(START, "agent")
    graph.add_edge("agent", END)
    seed = TraceContext(trace_id=Langfuse.create_trace_id(seed="turn"))
    history: list[AnyMessage] = [SystemMessage(HISTORY), HumanMessage(QUESTION)]

    graph.compile().invoke(
        _Conversation(history),
        {"callbacks": [CallbackHandler(public_key="pk-slim-test", trace_context=seed)]},
    )
    client.flush()

    spans = {span.name: span for span in sink.spans}
    assert HISTORY in str(_input(spans["FakeListChatModel"]))
    assert REPLY in str(_output(spans["FakeListChatModel"]))
    assert _input(spans["agent"]) is None
    assert _input(spans["LangGraph"]) == QUESTION
    assert _output(spans["LangGraph"]) == REPLY


def _of_size(kind: str, chars: int) -> ReadableSpan:
    return _span(kind, "x" * (chars - len(kind)))


def test_a_slow_collector_keeps_a_bounded_amount_of_text_waiting() -> None:
    backlog = TraceBacklog()
    quarter = MAX_WAITING_CHARS // 4

    admitted = [backlog.admit(_of_size("generation", quarter)) for _ in range(6)]

    assert admitted == [True] * 4 + [False] * 2


def test_wrappers_give_way_to_the_calls_they_repeat() -> None:
    backlog = TraceBacklog()
    half = _of_size("chain", MAX_WAITING_CHARS_WITH_WRAPPERS)

    assert backlog.admit(half) is True
    assert backlog.admit(_of_size("agent", 100)) is False
    assert backlog.admit(_of_size("generation", 100)) is True


def test_the_number_of_waiting_spans_is_bounded_too() -> None:
    backlog = TraceBacklog()
    small = _of_size("tool", 10)

    admitted = [backlog.admit(small) for _ in range(MAX_WAITING_SPANS + 1)]

    assert admitted == [True] * MAX_WAITING_SPANS + [False]


@pytest.mark.parametrize("failure", [None, RuntimeError("collector down")])
def test_a_finished_batch_makes_room_whether_or_not_it_arrived(
    failure: Exception | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = MagicMock()
    monkeypatch.setattr(langfuse_export, "log", log)
    sink, backlog = _Sink(), TraceBacklog()
    if failure is not None:
        monkeypatch.setattr(sink, "export", MagicMock(side_effect=failure))
    full = _of_size("generation", MAX_WAITING_CHARS)
    assert [backlog.admit(full), backlog.admit(full)] == [True, False]

    with contextlib.suppress(RuntimeError):
        SlimSpanExporter(sink, backlog).export([full])

    log.warning.assert_called_once_with(
        "langfuse_backlog_full",
        spans_dropped=1,
        waiting_chars=0,
        hint="the collector is slower than the traces, or a span is larger than the limit; "
        "these spans are missing there",
    )
    assert backlog.admit(full) is True
    backlog.settle([full])
    log.warning.assert_called_once()


def test_a_span_larger_than_the_backlog_is_reported_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing enters the queue, so no batch would come to report it."""
    log, backlog = MagicMock(), TraceBacklog()
    monkeypatch.setattr(langfuse_export, "log", log)

    assert backlog.admit(_of_size("generation", MAX_WAITING_CHARS + 1)) is False

    log.warning.assert_called_once()
    assert log.warning.call_args.kwargs["spans_dropped"] == 1
    assert backlog.admit(_of_size("generation", 100)) is True
    log.warning.assert_called_once()


def test_a_sent_batch_gives_back_its_number_of_spans_too(monkeypatch: pytest.MonkeyPatch) -> None:
    log, backlog = MagicMock(), TraceBacklog()
    monkeypatch.setattr(langfuse_export, "log", log)
    small = _of_size("tool", 10)
    assert all(backlog.admit(small) for _ in range(MAX_WAITING_SPANS))

    turned_away = [backlog.admit(small) for _ in range(3)]
    backlog.settle([small] * 2)

    assert turned_away == [False] * 3
    assert log.warning.call_args.kwargs["spans_dropped"] == 3
    assert [backlog.admit(small) for _ in range(3)] == [True, True, False]
