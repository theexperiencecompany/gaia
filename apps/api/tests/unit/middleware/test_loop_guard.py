"""Loop-guard middleware: failure tallies, escalation thresholds, hard stop.

The guard is the only thing that stops a model burning a run retrying a tool
that will never succeed. Every threshold here is asserted against the shipped
constants rather than a literal, so a constant change moves the tests with it
instead of silently making them lie.
"""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, call, patch

from langchain.agents.middleware.types import ToolCallRequest
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.types import Command
import pytest

from app.agents.core.outcome_review import WorkRecord
from app.agents.core.run_progress import StallSignal, call_key, stuck_cycle, turn_signature
from app.agents.middleware.loop_guard import _UNKNOWN_RUN, LoopGuardMiddleware, _RunCounters
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.agents import TOOL_RESULT_NOTE_SEPARATOR
from app.constants.llm import (
    LOOP_GUARD_POINTER_KWARG,
    LOOP_GUARD_PROGRESS_KWARG,
    LOOP_GUARD_REUSED_NOTE,
    LOOP_GUARD_SAME_RESULT_SIGNAL,
    LOOP_GUARD_SIGNAL_KWARG,
    LOOP_GUARD_STOP_IDENTICAL,
    LOOP_GUARD_STOP_REPEAT,
    LOOP_GUARD_STOP_SAME_TOOL,
    LOOP_GUARD_UNCHANGED_NOTE,
    LOOP_GUARD_WARN_IDENTICAL,
    LOOP_GUARD_WARN_REPEAT,
    LOOP_GUARD_WARN_SAME_TOOL,
)
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable, runtime_configurable
from app.models.execute_models import ToolEffect
from app.override.langgraph_bigtool.utils import State
from app.services.hil.utils import GatedCall
from shared.py.wide_events import log
from tests.helpers import unchecked


def _warnings(message: str) -> list[dict[str, Any]]:
    """Return the wide event's warnings whose message is the tagged message."""
    tagged = f"{LogTag.AGENT} {message}"
    return [w for w in log.get().get("warnings", []) if w.get("msg") == tagged]


def _runtime(config: Any) -> ToolRuntime:
    return ToolRuntime(
        state={},
        context=None,
        config=config,
        stream_writer=lambda _chunk: None,
        tool_call_id=None,
        store=None,
    )


def _request(
    *,
    name: str = "search",
    args: dict[str, Any] | None = None,
    call_id: str = "call-1",
    execution_mode: str | None = None,
    **ids: str | None,
) -> ToolCallRequest:
    configurable: dict[str, str] = {key: value for key, value in ids.items() if value is not None}
    if "thread_id" not in ids:
        configurable["thread_id"] = "thread-1"
    if execution_mode is not None:
        configurable["execution_mode"] = execution_mode
    return ToolCallRequest(
        tool_call={"name": name, "args": args if args is not None else {"q": "x"}, "id": call_id},
        tool=None,
        state={},
        runtime=_runtime({"configurable": configurable}),
    )


def _failing(content: str = "boom", *, name: str = "search", call_id: str = "call-1"):
    async def handler(_request: ToolCallRequest) -> ToolMessage:
        return ToolMessage(content=content, tool_call_id=call_id, name=name, status="error")

    return handler


def _succeeding(content: str = "ok", *, name: str = "search", call_id: str = "call-1"):
    async def handler(_request: ToolCallRequest) -> ToolMessage:
        return ToolMessage(content=content, tool_call_id=call_id, name=name)

    return handler


async def _wrap(mw: LoopGuardMiddleware, request: ToolCallRequest, handler: Any) -> ToolMessage:
    """Drive one wrapped call and narrow the union to the ToolMessage branch."""
    result = await mw.awrap_tool_call(request, handler)
    assert isinstance(result, ToolMessage)
    return result


async def _run(mw: LoopGuardMiddleware, times: int, **kwargs: Any) -> list[ToolMessage]:
    """Drive times identical failing calls and return every result."""
    return [await _wrap(mw, _request(**kwargs), _failing()) for _ in range(times)]


@contextmanager
def _captured_warnings() -> Generator[list[tuple[str, dict[str, Any]]]]:
    """Capture the guard's wide-event warnings as (message, kwargs) pairs."""
    warnings: list[tuple[str, dict[str, Any]]] = []

    def _record(message: str, **kwargs: Any) -> None:
        warnings.append((message, kwargs))

    with patch.object(log, "warning", _record):
        yield warnings


# --- warn escalation: identical arguments ------------------------------------ #


async def test_first_failures_below_warn_threshold_are_left_untouched() -> None:
    mw = LoopGuardMiddleware()
    results = await _run(mw, LOOP_GUARD_WARN_IDENTICAL - 1)
    for result in results:
        assert result.content == "boom"
        assert "loop_guard_warned" not in result.additional_kwargs


async def test_identical_failure_at_warn_threshold_appends_in_band_note() -> None:
    mw = LoopGuardMiddleware()
    result = (await _run(mw, LOOP_GUARD_WARN_IDENTICAL))[-1]

    assert result.additional_kwargs["loop_guard_warned"] is True
    assert str(result.content).startswith("boom")  # the tool's own error text survives
    assert f"failed {LOOP_GUARD_WARN_IDENTICAL} times in a row" in result.content
    assert "`search`" in result.content


async def test_identical_note_reports_the_growing_streak_count() -> None:
    mw = LoopGuardMiddleware()
    results = await _run(mw, LOOP_GUARD_WARN_IDENTICAL + 2)
    for offset, result in enumerate(results[LOOP_GUARD_WARN_IDENTICAL - 1 :]):
        assert f"failed {LOOP_GUARD_WARN_IDENTICAL + offset} times in a row" in result.content


# --- warn escalation: same tool, different arguments ------------------------- #


async def test_same_tool_warn_fires_only_after_its_own_threshold() -> None:
    # Distinct args every call, so the identical tally never leaves 1 and only
    # the weaker same-tool signal can fire.
    mw = LoopGuardMiddleware()
    results = [
        await _wrap(mw, _request(args={"q": str(i)}), _failing())
        for i in range(LOOP_GUARD_WARN_SAME_TOOL)
    ]

    for result in results[:-1]:
        assert "loop_guard_warned" not in result.additional_kwargs
    assert results[-1].additional_kwargs["loop_guard_warned"] is True
    assert f"failed {LOOP_GUARD_WARN_SAME_TOOL} times this run" in results[-1].content


async def test_identical_note_wins_over_same_tool_note() -> None:
    mw = LoopGuardMiddleware()
    result = (await _run(mw, max(LOOP_GUARD_WARN_IDENTICAL, LOOP_GUARD_WARN_SAME_TOOL)))[-1]
    assert "times in a row" in result.content
    assert "reconsider your strategy" not in result.content


# --- what resets the streak -------------------------------------------------- #


async def test_success_breaks_the_consecutive_identical_streak() -> None:
    mw = LoopGuardMiddleware()
    await _run(mw, LOOP_GUARD_WARN_IDENTICAL - 1)
    await _wrap(mw, _request(), _succeeding())
    result = await _wrap(mw, _request(), _failing())

    # Without the reset this would be the threshold-th consecutive failure.
    assert "loop_guard_warned" not in result.additional_kwargs


async def test_a_different_failing_call_breaks_the_streak() -> None:
    mw = LoopGuardMiddleware()
    await _run(mw, LOOP_GUARD_WARN_IDENTICAL - 1)
    await _wrap(mw, _request(args={"q": "other"}), _failing())
    result = await _wrap(mw, _request(), _failing())

    # The identical streak restarted; only the weaker same-tool signal can speak.
    assert "times in a row" not in str(result.content)


async def test_success_does_not_clear_the_same_tool_tally() -> None:
    mw = LoopGuardMiddleware()
    for i in range(LOOP_GUARD_WARN_SAME_TOOL - 1):
        await _wrap(mw, _request(args={"q": str(i)}), _failing())
    await _wrap(mw, _request(args={"q": "fine"}), _succeeding())
    result = await _wrap(mw, _request(args={"q": "last"}), _failing())

    assert f"failed {LOOP_GUARD_WARN_SAME_TOOL} times this run" in result.content


async def test_successful_result_is_returned_unmodified() -> None:
    mw = LoopGuardMiddleware()
    await _run(mw, LOOP_GUARD_WARN_IDENTICAL)
    # Different arguments: a success that is ALSO the n-th identical call in a
    # row now carries the repeat note (see the repeat tests below), so this one
    # varies the args to isolate "a success is not decorated with a failure note".
    result = await _wrap(mw, _request(args={"q": "different"}), _succeeding())

    assert result.content == "ok"
    assert result.additional_kwargs == {LOOP_GUARD_PROGRESS_KWARG: True}


async def test_non_tool_message_result_passes_through_and_clears_the_streak() -> None:
    mw = LoopGuardMiddleware()
    await _run(mw, LOOP_GUARD_WARN_IDENTICAL - 1)
    command: Command[Any] = Command(update={"messages": []})

    async def handler(_request: ToolCallRequest) -> Command[Any]:
        return command

    assert await mw.awrap_tool_call(_request(), handler) is command
    follow_up = await _wrap(mw, _request(), _failing())
    assert "loop_guard_warned" not in follow_up.additional_kwargs


async def test_a_successful_tool_message_never_feeds_the_counters() -> None:
    mw = LoopGuardMiddleware()
    for _ in range(LOOP_GUARD_STOP_SAME_TOOL + 5):
        await _wrap(mw, _request(), _succeeding())

    counters = mw._runs[("thread-1", _UNKNOWN_RUN)]
    assert counters.per_tool == {} and counters.identical == {}


# --- hard stop ---------------------------------------------------------------- #


async def test_an_interactive_run_is_never_failure_stopped() -> None:
    executed = 0

    async def handler(_request: ToolCallRequest) -> ToolMessage:
        nonlocal executed
        executed += 1
        return ToolMessage(content="boom", tool_call_id="call-1", name="search", status="error")

    mw = LoopGuardMiddleware()
    total = LOOP_GUARD_STOP_SAME_TOOL + 3
    for i in range(total):
        result = await _wrap(mw, _request(args={"q": str(i)}), handler)
        assert "loop_guard_stopped" not in result.additional_kwargs
    assert executed == total


async def test_hard_stop_blocks_the_call_after_the_identical_limit() -> None:
    executed = 0

    async def handler(_request: ToolCallRequest) -> ToolMessage:
        nonlocal executed
        executed += 1
        return ToolMessage(content="boom", tool_call_id="call-1", name="search", status="error")

    mw = LoopGuardMiddleware()
    results = [
        await _wrap(mw, _request(execution_mode="background"), handler)
        for _ in range(LOOP_GUARD_STOP_IDENTICAL + 1)
    ]

    assert executed == LOOP_GUARD_STOP_IDENTICAL  # the last call never reached the tool
    for result in results[:-1]:
        assert "loop_guard_stopped" not in result.additional_kwargs
    blocked = results[-1]
    assert blocked.additional_kwargs["loop_guard_stopped"] is True
    assert blocked.status == "error"
    assert blocked.tool_call_id == "call-1" and blocked.name == "search"
    assert f"already failed {LOOP_GUARD_STOP_IDENTICAL} times" in blocked.content
    assert "identical arguments" in blocked.content


async def test_hard_stop_blocks_the_call_after_the_same_tool_limit() -> None:
    executed = 0

    async def handler(_request: ToolCallRequest) -> ToolMessage:
        nonlocal executed
        executed += 1
        return ToolMessage(content="boom", tool_call_id="call-1", name="search", status="error")

    mw = LoopGuardMiddleware()
    # Fresh args each call keeps the identical tally at 1 so only the same-tool
    # limit can be the thing that trips.
    results = [
        await _wrap(mw, _request(execution_mode="background", args={"q": str(i)}), handler)
        for i in range(LOOP_GUARD_STOP_SAME_TOOL + 1)
    ]

    assert executed == LOOP_GUARD_STOP_SAME_TOOL
    blocked = results[-1]
    assert blocked.additional_kwargs["loop_guard_stopped"] is True
    assert f"already failed {LOOP_GUARD_STOP_SAME_TOOL} times this run" in blocked.content
    assert "identical arguments" not in blocked.content


async def test_hard_stop_leaves_a_healthy_tool_alone() -> None:
    mw = LoopGuardMiddleware()
    # Fresh arguments each call: a tool doing real work is never blocked, however
    # often it runs. Re-issuing the SAME call is the loop the repeat guard exists
    # to catch, and is covered separately.
    for i in range(LOOP_GUARD_STOP_SAME_TOOL + 5):
        result = await _wrap(
            mw, _request(execution_mode="background", args={"q": str(i)}), _succeeding(f"ok {i}")
        )
        assert result.content == f"ok {i}"


async def test_hard_stop_keeps_blocking_while_the_model_retries() -> None:
    mw = LoopGuardMiddleware()
    for _ in range(LOOP_GUARD_STOP_IDENTICAL):
        await _wrap(mw, _request(execution_mode="background"), _failing())

    for _ in range(3):
        blocked = await _wrap(mw, _request(execution_mode="background"), _failing())
        assert blocked.additional_kwargs["loop_guard_stopped"] is True


async def test_hard_stop_never_blocks_a_different_tool() -> None:
    mw = LoopGuardMiddleware()
    for _ in range(LOOP_GUARD_STOP_IDENTICAL):
        await _wrap(
            mw, _request(execution_mode="background", name="broken"), _failing(name="broken")
        )

    healthy = await _wrap(
        mw, _request(execution_mode="background", name="healthy"), _succeeding(name="healthy")
    )
    assert healthy.content == "ok"


async def test_a_success_elsewhere_lifts_the_failure_stop_but_not_the_repeat_stop() -> None:
    # Any success clears the consecutive failure streak, so the identical-failure
    # stop lifts; the per-run repeat count, which interleaving cannot reset, stops it.
    executed = 0

    async def broken(_request: ToolCallRequest) -> ToolMessage:
        nonlocal executed
        executed += 1
        return ToolMessage(content="boom", tool_call_id="call-1", name="broken", status="error")

    mw = LoopGuardMiddleware()
    for _ in range(LOOP_GUARD_STOP_IDENTICAL):
        await _wrap(mw, _request(execution_mode="background", name="broken"), broken)
    await _wrap(
        mw, _request(execution_mode="background", name="healthy"), _succeeding(name="healthy")
    )
    for _ in range(LOOP_GUARD_STOP_IDENTICAL + 1, LOOP_GUARD_STOP_REPEAT):
        reopened = await _wrap(mw, _request(execution_mode="background", name="broken"), broken)
        assert "loop_guard_stopped" not in reopened.additional_kwargs

    blocked = await _wrap(mw, _request(execution_mode="background", name="broken"), broken)
    assert blocked.additional_kwargs["loop_guard_stopped"] is True
    assert f"called {LOOP_GUARD_STOP_REPEAT} times this run" in blocked.content
    assert executed == LOOP_GUARD_STOP_REPEAT - 1


# --- per-run isolation -------------------------------------------------------- #


async def test_counters_do_not_leak_between_threads() -> None:
    mw = LoopGuardMiddleware()
    await _run(mw, LOOP_GUARD_WARN_IDENTICAL - 1, thread_id="thread-a")
    result = await _wrap(mw, _request(thread_id="thread-b"), _failing())

    assert "loop_guard_warned" not in result.additional_kwargs
    assert set(mw._runs) == {("thread-a", _UNKNOWN_RUN), ("thread-b", _UNKNOWN_RUN)}


async def test_missing_thread_id_falls_back_to_a_single_bucket() -> None:
    mw = LoopGuardMiddleware()
    await _wrap(mw, _request(thread_id=None), _failing())
    assert list(mw._runs) == [(_UNKNOWN_RUN, _UNKNOWN_RUN)]


async def test_run_key_survives_a_request_without_a_runtime() -> None:
    request = ToolCallRequest(
        tool_call={"name": "search", "args": {}, "id": "call-1"},
        tool=None,
        state={},
        runtime=unchecked(None),  # the case under test
    )
    assert LoopGuardMiddleware._run_key(runtime_configurable(request)) == (
        _UNKNOWN_RUN,
        _UNKNOWN_RUN,
    )


async def test_run_key_survives_a_non_mapping_config() -> None:
    request = ToolCallRequest(
        tool_call={"name": "search", "args": {}, "id": "call-1"},
        tool=None,
        state={},
        runtime=_runtime(SimpleNamespace(configurable={"thread_id": "t"})),
    )
    assert LoopGuardMiddleware._run_key(runtime_configurable(request)) == (
        _UNKNOWN_RUN,
        _UNKNOWN_RUN,
    )


async def test_oldest_run_is_evicted_once_the_cap_is_passed() -> None:
    mw = LoopGuardMiddleware(max_tracked_runs=2)
    for thread_id in ("a", "b", "c"):
        await _wrap(mw, _request(thread_id=thread_id), _failing())

    assert list(mw._runs) == [("b", _UNKNOWN_RUN), ("c", _UNKNOWN_RUN)]


async def test_touching_a_run_protects_it_from_eviction() -> None:
    mw = LoopGuardMiddleware(max_tracked_runs=2)
    for thread_id in ("a", "b"):
        await _wrap(mw, _request(thread_id=thread_id), _failing())
    await _wrap(mw, _request(thread_id="a"), _failing())  # refreshes "a"
    await _wrap(mw, _request(thread_id="c"), _failing())

    assert list(mw._runs) == [
        ("a", _UNKNOWN_RUN),
        ("c", _UNKNOWN_RUN),
    ]  # "b" was least recently used


async def test_evicting_a_run_forgets_its_tally() -> None:
    mw = LoopGuardMiddleware(max_tracked_runs=1)
    await _run(mw, LOOP_GUARD_WARN_IDENTICAL - 1, thread_id="a")
    await _wrap(mw, _request(thread_id="b"), _failing())  # evicts "a"
    result = await _wrap(mw, _request(thread_id="a"), _failing())

    assert "loop_guard_warned" not in result.additional_kwargs


# --- tool-call shapes and argument keying ------------------------------------- #


async def test_attribute_style_tool_call_is_read_correctly() -> None:
    tool_call = SimpleNamespace(name="objtool", id="obj-1", args={"k": "v"})
    request = ToolCallRequest(
        tool_call=cast(Any, tool_call),
        tool=None,
        state={},
        runtime=_runtime({"configurable": {"thread_id": "t", "execution_mode": "background"}}),
    )
    mw = LoopGuardMiddleware()
    for _ in range(LOOP_GUARD_STOP_IDENTICAL):
        await _wrap(mw, request, _failing(name="objtool"))
    blocked = await _wrap(mw, request, _failing(name="objtool"))

    assert blocked.additional_kwargs["loop_guard_stopped"] is True
    assert blocked.tool_call_id == "obj-1"
    assert "`objtool`" in blocked.content


def test_argument_key_ignores_key_ordering() -> None:
    key = call_key
    assert key({"a": 1, "b": 2}) == key({"b": 2, "a": 1})


def test_argument_key_separates_different_arguments() -> None:
    key = call_key
    assert key({"q": "a"}) != key({"q": "b"})


def test_argument_key_survives_unserializable_arguments() -> None:
    circular: dict[str, Any] = {}
    circular["self"] = circular  # json.dumps raises ValueError on this
    assert call_key(circular)


def test_unserializable_arguments_still_key_by_their_value() -> None:
    first: dict[str, Any] = {"n": 1}
    first["self"] = first
    second: dict[str, Any] = {"n": 2}
    second["self"] = second

    assert call_key(first) != call_key(second)


def test_a_value_json_cannot_encode_still_keys_regardless_of_order() -> None:
    when = datetime(2026, 12, 4, tzinfo=UTC)

    assert call_key({"at": when, "q": 1}) == call_key({"q": 1, "at": when})


def test_a_turn_with_the_same_call_on_new_arguments_is_a_new_turn() -> None:
    assert turn_signature(_turn(("read", {"page": 1}))) != turn_signature(
        _turn(("read", {"page": 2}))
    )


async def test_differently_ordered_arguments_extend_the_same_streak() -> None:
    mw = LoopGuardMiddleware()
    await _wrap(mw, _request(args={"a": 1, "b": 2}), _failing())
    result = await _wrap(mw, _request(args={"b": 2, "a": 1}), _failing())

    # Same call semantically, so it must count as a repeat rather than resetting.
    assert f"failed {LOOP_GUARD_WARN_IDENTICAL} times in a row" in result.content


# --- note appending against the possible content shapes ----------------------- #


def test_note_is_appended_to_string_content() -> None:
    message = ToolMessage(content="original", tool_call_id="1", name="t", status="error")
    LoopGuardMiddleware._append_note(message, "NOTE")
    assert message.content == "originalNOTE"
    assert message.additional_kwargs["loop_guard_warned"] is True


def test_note_becomes_an_extra_block_for_list_content() -> None:
    blocks: list[str | dict[Any, Any]] = [{"type": "text", "text": "original"}]
    message = ToolMessage(content=blocks, tool_call_id="1", name="t", status="error")
    LoopGuardMiddleware._append_note(message, "NOTE")
    assert message.content == [{"type": "text", "text": "original"}, "NOTE"]


def test_note_appending_preserves_existing_additional_kwargs() -> None:
    message = ToolMessage(
        content="original",
        tool_call_id="1",
        name="t",
        status="error",
        additional_kwargs={"keep": "me"},
    )
    LoopGuardMiddleware._append_note(message, "NOTE")
    assert message.additional_kwargs == {"keep": "me", "loop_guard_warned": True}


def test_note_appending_stringifies_unexpected_content() -> None:
    message = ToolMessage(content="original", tool_call_id="1", name="t", status="error")
    object.__setattr__(message, "content", 42)  # neither str nor list
    LoopGuardMiddleware._append_note(message, "NOTE")
    assert message.content == "42NOTE"


# --- threshold helpers, exercised directly ------------------------------------ #


def test_no_hard_stop_message_below_both_limits() -> None:
    mw = LoopGuardMiddleware()
    assert (
        mw._hard_stop_message(
            "search", "1", LOOP_GUARD_STOP_IDENTICAL - 1, LOOP_GUARD_STOP_SAME_TOOL - 1
        )
        is None
    )


def test_no_warning_note_below_both_limits() -> None:
    mw = LoopGuardMiddleware()
    assert (
        mw._warning_note("search", LOOP_GUARD_WARN_IDENTICAL - 1, LOOP_GUARD_WARN_SAME_TOOL - 1)
        is None
    )


def test_fresh_run_counters_start_empty() -> None:
    # Every slot, not just the tallies: a run that started mid-streak would
    # warn or hard-stop a tool on its first call of the run.
    counters = _RunCounters()
    assert counters.identical == {}
    assert counters.per_tool == {}
    assert counters.last_failure_key is None
    assert counters.calls == {}


# --- repeat detection: identical calls regardless of outcome ------------------ #
# A successful re-issued call (a re-sent handoff, the same search twice) is still a loop, caught by its own counter.


async def test_identical_successful_calls_are_warned_at_the_repeat_threshold() -> None:
    mw = LoopGuardMiddleware()
    results = [await _wrap(mw, _request(), _succeeding()) for _ in range(LOOP_GUARD_WARN_REPEAT)]

    assert "[Loop guard:" not in results[0].content
    assert f"called {LOOP_GUARD_WARN_REPEAT} times this run" in results[-1].content
    # The note rides after the separator the record reads through, so the
    # result stays a JSON document to everything that parses it.
    content = results[-1].content
    assert isinstance(content, str)
    assert content.startswith("ok" + TOOL_RESULT_NOTE_SEPARATOR)
    assert results[-1].additional_kwargs["loop_guard_warned"] is True


async def test_different_arguments_never_trip_the_repeat_warning() -> None:
    mw = LoopGuardMiddleware()
    for i in range(LOOP_GUARD_WARN_REPEAT + 2):
        result = await _wrap(mw, _request(args={"q": str(i)}), _succeeding(f"ok {i}"))
        assert "[Loop guard:" not in result.content


async def test_hard_stop_blocks_a_repeated_successful_call_without_executing() -> None:
    executed = 0

    async def handler(_request: ToolCallRequest) -> ToolMessage:
        nonlocal executed
        executed += 1
        return ToolMessage(content="ok", tool_call_id="call-1", name="search")

    mw = LoopGuardMiddleware()
    results = [
        await _wrap(mw, _request(execution_mode="background"), handler)
        for _ in range(LOOP_GUARD_STOP_REPEAT)
    ]

    assert executed == LOOP_GUARD_STOP_REPEAT - 1  # the last call never reached the tool
    blocked = results[-1]
    assert blocked.additional_kwargs["loop_guard_stopped"] is True
    assert blocked.status == "error"
    assert f"limit {LOOP_GUARD_STOP_REPEAT}" in blocked.content


async def test_the_repeat_streak_is_per_thread() -> None:
    mw = LoopGuardMiddleware()
    # Each thread stops one short of the threshold while the combined count goes
    # past it — a shared counter would warn here, a per-thread one cannot.
    for _ in range(LOOP_GUARD_WARN_REPEAT - 1):
        for thread in ("thread-a", "thread-b"):
            result = await _wrap(mw, _request(thread_id=thread), _succeeding())
            assert "[Loop guard:" not in result.content


async def test_the_repeat_block_spells_out_the_count_the_limit_and_the_way_out() -> None:
    """Asserted verbatim: a message could still contain "Loop guard" while dropping the count, limit, or instruction the model needs."""
    log.reset()
    mw = LoopGuardMiddleware()
    blocked = [
        await _wrap(mw, _request(execution_mode="background"), _succeeding())
        for _ in range(LOOP_GUARD_STOP_REPEAT)
    ][-1]

    assert blocked.content == (
        "[Loop guard] Blocked without executing: `search` has already been "
        f"called {LOOP_GUARD_STOP_REPEAT} times this run with identical arguments (limit "
        f"{LOOP_GUARD_STOP_REPEAT}). Re-running it will return the same result — "
        "reuse the earlier result, or if the task is done, stop and report it."
    )
    assert blocked.name == "search"  # the frontend keys the tool card off this


async def test_a_repeat_block_is_reported_with_the_tool_and_the_streak() -> None:
    # The wide event is the only trace a call was refused; without the tool name
    # and the streak an operator cannot tell which tool the guard is capping.
    log.reset()
    mw = LoopGuardMiddleware()
    for _ in range(LOOP_GUARD_STOP_REPEAT):
        await _wrap(mw, _request(execution_mode="background"), _succeeding())

    blocks = _warnings("Loop guard hard-stopped tool — redundant duplicate call not executed")
    assert len(blocks) == 1
    assert blocks[0]["tool_name"] == "search"
    assert blocks[0]["repeat"] == LOOP_GUARD_STOP_REPEAT


async def test_the_repeat_warning_note_is_appended_verbatim() -> None:
    log.reset()
    mw = LoopGuardMiddleware()
    warned = [await _wrap(mw, _request(), _succeeding()) for _ in range(LOOP_GUARD_WARN_REPEAT)][-1]

    assert warned.content == (
        "ok"
        f"\n\n[Loop guard: `search` has now been called {LOOP_GUARD_WARN_REPEAT} times this run "
        "with identical arguments. The result won't change — reuse the earlier result "
        "and move on instead of repeating this call.]"
    )

    notes = _warnings("Loop guard repeat-warning appended for tool")
    assert len(notes) == 1
    assert notes[0]["tool_name"] == "search"
    assert notes[0]["repeat"] == LOOP_GUARD_WARN_REPEAT


async def test_an_identical_failing_run_reports_the_failure_stop_not_the_repeat_one() -> None:
    """Both counters trip on the same call; the specific diagnosis has to win."""
    mw = LoopGuardMiddleware()
    results = [
        await _wrap(mw, _request(execution_mode="background"), _failing())
        for _ in range(LOOP_GUARD_STOP_IDENTICAL + 1)
    ]

    blocked = results[-1]
    assert f"already failed {LOOP_GUARD_STOP_IDENTICAL} times" in blocked.content


# --- per-run repeat counting and per-call hard stop ----------------------------- #
# Live: one retrieve_tools query 14 times, interleaved, to the recursion limit — a
# consecutive-only count reset each time, and the build-time hard stop was off.


@pytest.mark.regression
async def test_interleaved_identical_calls_still_trip_the_repeat_warning() -> None:
    mw = LoopGuardMiddleware()
    results: list[ToolMessage] = []
    for _ in range(LOOP_GUARD_WARN_REPEAT):
        results.append(await _wrap(mw, _request(args={"q": "same"}), _succeeding()))
        await _wrap(mw, _request(args={"q": "other"}), _succeeding())

    assert "[Loop guard:" not in results[-2].content
    assert f"called {LOOP_GUARD_WARN_REPEAT} times this run" in results[-1].content


@pytest.mark.regression
async def test_a_background_run_hard_stops_an_interleaved_repeat() -> None:
    executed = 0

    async def handler(_request: ToolCallRequest) -> ToolMessage:
        nonlocal executed
        executed += 1
        return ToolMessage(content="ok", tool_call_id="call-1", name="search")

    mw = LoopGuardMiddleware()
    results: list[ToolMessage] = []
    for _ in range(LOOP_GUARD_STOP_REPEAT):
        results.append(
            await _wrap(mw, _request(args={"q": "same"}, execution_mode="background"), handler)
        )
        await _wrap(mw, _request(args={"q": "other"}), _succeeding())

    assert executed == LOOP_GUARD_STOP_REPEAT - 1  # the last repeat never reached the tool
    assert results[-1].additional_kwargs["loop_guard_stopped"] is True
    assert f"limit {LOOP_GUARD_STOP_REPEAT}" in results[-1].content


@pytest.mark.regression
async def test_a_background_run_hard_stops_identical_failures() -> None:
    mw = LoopGuardMiddleware()
    results = await _run(mw, LOOP_GUARD_STOP_IDENTICAL + 1, execution_mode="background")

    assert results[-1].additional_kwargs["loop_guard_stopped"] is True
    assert f"already failed {LOOP_GUARD_STOP_IDENTICAL} times" in results[-1].content


async def test_an_interactive_run_is_stopped_on_an_identical_repeat_too() -> None:
    executed = 0

    async def handler(_request: ToolCallRequest) -> ToolMessage:
        nonlocal executed
        executed += 1
        return ToolMessage(content="ok", tool_call_id="call-1", name="search")

    mw = LoopGuardMiddleware()
    results = [
        await _wrap(mw, _request(execution_mode="interactive"), handler)
        for _ in range(LOOP_GUARD_STOP_REPEAT)
    ]

    assert executed == LOOP_GUARD_STOP_REPEAT - 1
    assert results[-1].additional_kwargs["loop_guard_stopped"] is True


async def test_only_a_new_call_with_a_new_result_is_progress() -> None:
    mw = LoopGuardMiddleware()

    first = await _wrap(mw, _request(args={"page": 1}), _succeeding("page one"))
    repeated = await _wrap(mw, _request(args={"page": 1}), _succeeding("page one"))
    same_result = await _wrap(mw, _request(args={"page": 2}), _succeeding("page one"))
    failed = await _wrap(mw, _request(args={"page": 3}), _failing())
    fresh = await _wrap(mw, _request(args={"page": 4}), _succeeding("page four"))

    stamped = [
        LOOP_GUARD_PROGRESS_KWARG in m.additional_kwargs
        for m in (first, repeated, same_result, failed, fresh)
    ]
    assert stamped == [True, False, False, False, True]


@pytest.mark.regression
async def test_repeats_do_not_carry_over_between_runs_of_one_thread() -> None:
    # The executor keeps one thread per conversation, so each turn (and each
    # scheduled run) is a new root request on the same thread. Counting across
    # them would warn — and in the background, block — a call made once per run.
    mw = LoopGuardMiddleware()
    for run in ("turn-1", "turn-2"):
        for _ in range(LOOP_GUARD_WARN_REPEAT - 1):
            result = await _wrap(mw, _request(root_request_id=run), _succeeding())
            assert "[Loop guard:" not in result.content


# --- failures reported in the result body ------------------------------------ #

_FAILED_BODIES = [
    pytest.param(
        '{"successful": false, "error": "Gmail connection expired", "data": {}}',
        id="composio-error",
    ),
    pytest.param('{"successful": false, "data": {}}', id="composio-no-error-text"),
    pytest.param('{"error": "Todo not found"}', id="dict-error"),
    pytest.param('{"success": false, "message": "Reminder not found"}', id="success-false"),
]


@pytest.mark.parametrize("body", _FAILED_BODIES)
async def test_hard_stop_counts_a_failure_reported_in_the_result_body(body: str) -> None:
    executed = 0

    async def handler(_request: ToolCallRequest) -> ToolMessage:
        nonlocal executed
        executed += 1
        return ToolMessage(content=body, tool_call_id="call-1", name="GMAIL_SEND_EMAIL")

    mw = LoopGuardMiddleware()
    results = [
        await _wrap(
            mw,
            _request(name="GMAIL_SEND_EMAIL", execution_mode="background", args={"to": str(i)}),
            handler,
        )
        for i in range(LOOP_GUARD_STOP_SAME_TOOL + 1)
    ]

    assert executed == LOOP_GUARD_STOP_SAME_TOOL
    assert results[-1].additional_kwargs["loop_guard_stopped"] is True


async def test_a_successful_body_with_an_empty_error_field_is_not_a_failure() -> None:
    mw = LoopGuardMiddleware()
    body = '{"successful": true, "error": null, "data": {"id": "m1"}}'
    for i in range(LOOP_GUARD_STOP_SAME_TOOL + 1):
        result = await _wrap(
            mw,
            _request(name="GMAIL_SEND_EMAIL", execution_mode="background", args={"to": str(i)}),
            _succeeding(body, name="GMAIL_SEND_EMAIL"),
        )
        assert "loop_guard_stopped" not in result.additional_kwargs


async def test_the_same_result_from_another_tool_is_still_progress() -> None:
    mw = LoopGuardMiddleware()

    first = await _wrap(mw, _request(name="search"), _succeeding("ok", name="search"))
    other = await _wrap(mw, _request(name="lookup"), _succeeding("ok", name="lookup"))

    stamped = [LOOP_GUARD_PROGRESS_KWARG in m.additional_kwargs for m in (first, other)]
    assert stamped == [True, True]


async def test_a_command_wrapped_result_is_stamped_as_progress() -> None:
    """spawn_subagent answers with a Command; a run that only spawns still makes progress."""
    mw = LoopGuardMiddleware()
    message = ToolMessage(content="spawned", tool_call_id="call-1", name="spawn_subagent")

    async def handler(_request: ToolCallRequest) -> Command[Any]:
        return Command(update={"messages": [message]})

    await mw.awrap_tool_call(_request(name="spawn_subagent"), handler)

    assert message.additional_kwargs == {LOOP_GUARD_PROGRESS_KWARG: True}


# --- stuck signals: what a stalled run reports it was stuck on ---------------- #


async def test_paging_that_returns_an_old_result_is_signalled_same_result_untouched() -> None:
    mw = LoopGuardMiddleware()
    pages = [
        await _wrap(mw, _request(args={"page": page}), _succeeding("no more results"))
        for page in range(LOOP_GUARD_SAME_RESULT_SIGNAL)
    ]

    assert [LOOP_GUARD_SIGNAL_KWARG in p.additional_kwargs for p in pages] == [
        *([False] * (LOOP_GUARD_SAME_RESULT_SIGNAL - 1)),
        True,
    ]
    assert pages[-1].additional_kwargs[LOOP_GUARD_SIGNAL_KWARG] == StallSignal.SAME_RESULT
    assert pages[-1].content == "no more results"


# --- read cache: a repeated read is answered from what the run already has ----- #

_FETCHED = "thread t1: 3 messages from Ana"


def _folded_read_state(name: str = "GMAIL_FETCH_THREAD") -> dict[str, Any]:
    """Build a run whose fold took its earlier read out of the thread into its work log."""
    request = HumanMessage(content="triage my inbox", id="request-1")
    record = WorkRecord(
        request_id="request-1",
        call={"name": name, "args": {"thread_ids": ["t1"]}, "id": "early", "type": "tool_call"},
        result=_FETCHED,
    )
    return {"messages": [request], "work_log": [record]}


def _read_request(state: dict[str, Any], *, name: str = "GMAIL_FETCH_THREAD") -> ToolCallRequest:
    request = _request(name=name, args={"thread_ids": ["t1"]}, call_id="again")
    return request.override(state=state, tool=_tool_named(name))


@pytest.fixture
def reads_only() -> Iterator[AsyncMock]:
    """Every name resolves to a tool of that name, and every tool reads."""
    with (
        patch(
            "app.agents.middleware.loop_guard.find_tool", AsyncMock(side_effect=_resolve_by_name)
        ),
        patch(
            "app.agents.middleware.loop_guard.tool_effect", AsyncMock(return_value=ToolEffect.READ)
        ) as judged,
    ):
        yield judged


async def test_a_read_folded_away_is_answered_from_the_work_log_not_run_again(
    reads_only: AsyncMock,
) -> None:
    """Regression: after a fold the run re-fetched what it had, then the repeat guard blocked it."""
    handler = AsyncMock(side_effect=_succeeding("fetched again"))

    result = await _wrap(LoopGuardMiddleware(), _read_request(_folded_read_state()), handler)

    handler.assert_not_awaited()
    assert result.status == "success"
    assert result.content == f"{_FETCHED}{TOOL_RESULT_NOTE_SEPARATOR}{LOOP_GUARD_REUSED_NOTE}"
    assert result.tool_call_id == "again"
    assert "loop_guard_stopped" not in result.additional_kwargs
    reads_only.assert_awaited_once()


async def test_a_read_of_the_runs_own_call_record_runs_again_after_a_fold(
    reads_only: AsyncMock,
) -> None:
    """The run's call record changes with every call it makes, so it is never answered stale."""
    handler = AsyncMock(side_effect=_succeeding("current record", name="read_run_record"))

    result = await _wrap(
        LoopGuardMiddleware(),
        _read_request(_folded_read_state("read_run_record"), name="read_run_record"),
        handler,
    )

    handler.assert_awaited_once()
    assert result.content == "current record"
    reads_only.assert_not_awaited()


async def test_a_read_past_the_repeat_block_gets_its_saved_result_instead(
    reads_only: AsyncMock,
) -> None:
    del reads_only
    mw = LoopGuardMiddleware()
    request = HumanMessage(content="check it", id="request-1")
    earlier = [
        AIMessage(content="", tool_calls=[{"name": "search", "args": {"q": "x"}, "id": "c0"}]),
        ToolMessage(content="the answer", tool_call_id="c0", name="search"),
    ]
    state = {"messages": [request, *earlier]}
    results = [
        await _wrap(
            mw,
            _request().override(state=state, tool=_tool_named("search")),
            _succeeding("the answer"),
        )
        for _ in range(LOOP_GUARD_STOP_REPEAT)
    ]

    assert all("loop_guard_stopped" not in r.additional_kwargs for r in results)
    assert results[-1].content == (
        f"the answer{TOOL_RESULT_NOTE_SEPARATOR}{LOOP_GUARD_REUSED_NOTE}"
    )


async def test_a_side_effect_past_the_repeat_block_is_still_blocked() -> None:
    mw = LoopGuardMiddleware()
    request = HumanMessage(content="send it", id="request-1")
    earlier = [
        AIMessage(content="", tool_calls=[{"name": "search", "args": {"q": "x"}, "id": "c0"}]),
        ToolMessage(content="sent", tool_call_id="c0", name="search"),
    ]
    state = {"messages": [request, *earlier]}
    with patch(
        "app.agents.middleware.loop_guard.tool_effect", AsyncMock(return_value=ToolEffect.WRITE)
    ):
        results = [
            await _wrap(mw, _request().override(state=state), _succeeding("sent"))
            for _ in range(LOOP_GUARD_STOP_REPEAT)
        ]

    assert results[-1].additional_kwargs.get("loop_guard_stopped") is True


def _folded_workspace_read_setup(
    tmp_path: Path, *, fresh: str = "file body", has_media: bool = False
) -> tuple[LoopGuardMiddleware, ToolCallRequest, ToolCallRequest, AsyncMock, Path]:
    target = tmp_path / "canvas.md"
    target.write_text("file body")
    args = {"path": "/workspace/x/canvas.md", "offset": 0, "limit": 10}
    mw = LoopGuardMiddleware()
    live = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(content="", tool_calls=[{"name": "read", "args": args, "id": "c0"}]),
            ToolMessage(content="file body", tool_call_id="c0", name="read"),
        ]
    }
    read_record: WorkRecord = {
        "request_id": "request-1",
        "call": {"name": "read", "args": args, "id": "c0", "type": "tool_call"},
        "result": "file body",
    }
    if has_media:
        read_record["has_media"] = True
    folded = {
        "messages": [HumanMessage(content="check it", id="request-1")],
        "work_log": [
            read_record,
            # A non-read tool ran after the read; the fingerprint, not the read-only
            # later-tool check, is what proves this workspace file is still current.
            WorkRecord(
                request_id="request-1",
                call={"name": "grep", "args": {"pattern": "x"}, "id": "g0", "type": "tool_call"},
                result="matches",
            ),
        ],
    }
    handler = AsyncMock(side_effect=_succeeding(fresh, name="read", call_id="again"))
    request = _request(name="read", args=args, call_id="again", user_id="u1").override(
        state=live, tool=_tool_named("read")
    )
    return mw, request, request.override(state=folded), handler, target


@pytest.mark.regression
async def test_a_workspace_read_after_a_fold_reuses_the_saved_result_for_an_unchanged_file(
    tmp_path: Path,
) -> None:
    """A fold takes the read out of context, but the file fingerprint still proves it current."""
    mw, request, folded_request, handler, target = _folded_workspace_read_setup(tmp_path)

    with _resolve_patch(target):
        first = await _wrap(mw, request, handler)
        second = await _wrap(mw, folded_request, handler)

    assert first.content == "file body"
    assert second.content == f"file body{TOOL_RESULT_NOTE_SEPARATOR}{LOOP_GUARD_REUSED_NOTE}"
    assert second.name == "read"
    assert second.tool_call_id == "again"
    assert second.additional_kwargs[LOOP_GUARD_SIGNAL_KWARG] == StallSignal.IDENTICAL_REPEAT.value
    assert LOOP_GUARD_POINTER_KWARG not in second.additional_kwargs
    assert handler.await_count == 1


async def test_a_folded_media_read_runs_again_instead_of_replaying_only_its_header(
    tmp_path: Path,
) -> None:
    mw, request, folded_request, handler, target = _folded_workspace_read_setup(
        tmp_path, fresh="image again", has_media=True
    )

    with _resolve_patch(target):
        await _wrap(mw, request, handler)
        second = await _wrap(mw, folded_request, handler)

    assert second.content == "image again"
    assert handler.await_count == 2


@pytest.mark.regression
async def test_a_write_during_a_read_makes_the_next_repeat_run_again(tmp_path: Path) -> None:
    mw, request, handler, target = _workspace_read_setup(tmp_path, [])
    calls = 0

    async def write_during_first_read(_request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        if calls == 1:
            target.write_text("changed during read")
            return ToolMessage(content="file body", tool_call_id="again", name="read")
        return ToolMessage(content="changed body", tool_call_id="again", name="read")

    handler.side_effect = write_during_first_read

    with _resolve_patch(target):
        await _wrap(mw, request, handler)
        second = await _wrap(mw, request, handler)

    assert second.content == "changed body"
    assert handler.await_count == 2


async def test_a_workspace_read_after_a_fold_runs_again_when_the_file_changed(
    tmp_path: Path,
) -> None:
    mw, request, folded_request, handler, target = _folded_workspace_read_setup(
        tmp_path, fresh="fresh body"
    )

    with _resolve_patch(target):
        await _wrap(mw, request, handler)
        target.write_bytes(b"changed body, longer")
        second = await _wrap(mw, folded_request, handler)

    assert second.content == "fresh body"
    assert handler.await_count == 2


def _workspace_read_setup(
    tmp_path: Path, later: list[Any]
) -> tuple[LoopGuardMiddleware, ToolCallRequest, AsyncMock, Path]:
    target = tmp_path / "canvas.md"
    target.write_text("file body")
    args = {"path": "/workspace/x/canvas.md", "offset": 0, "limit": 10}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "read", "args": args, "id": "c0"}],
            ),
            ToolMessage(content="file body", tool_call_id="c0", name="read"),
            *later,
        ]
    }
    handler = AsyncMock(side_effect=_succeeding("file body", name="read", call_id="again"))
    request = _request(name="read", args=args, call_id="again", user_id="u1").override(
        state=state, tool=_tool_named("read")
    )
    return LoopGuardMiddleware(), request, handler, target


def _resolve_patch(target: Path) -> Any:
    return patch(
        "app.agents.middleware.loop_guard.resolve_user_file",
        AsyncMock(return_value=target),
    )


async def test_a_repeated_workspace_read_with_no_write_since_gets_the_unchanged_stub(
    tmp_path: Path,
) -> None:
    mw, request, handler, target = _workspace_read_setup(tmp_path, [])

    with _resolve_patch(target):
        first = await _wrap(mw, request, handler)
        second = await _wrap(mw, request, handler)

    assert first.content == "file body"
    assert second.content == LOOP_GUARD_UNCHANGED_NOTE
    assert second.name == "read"
    assert second.additional_kwargs[LOOP_GUARD_SIGNAL_KWARG] == StallSignal.IDENTICAL_REPEAT.value
    assert second.additional_kwargs[LOOP_GUARD_POINTER_KWARG] is True
    handler.assert_awaited_once()


async def test_a_workspace_read_after_the_file_changed_runs_again(tmp_path: Path) -> None:
    mw, request, handler, target = _workspace_read_setup(tmp_path, [])

    with _resolve_patch(target):
        await _wrap(mw, request, handler)
        target.write_bytes(b"changed body, longer")
        second = await _wrap(mw, request, handler)

    assert second.content == "file body"
    assert handler.await_count == 2


async def test_a_workspace_read_after_a_download_runs_again(tmp_path: Path) -> None:
    later = [
        AIMessage(
            content="",
            tool_calls=[{"name": "download", "args": {"url": "https://x.test/f"}, "id": "d0"}],
        ),
        ToolMessage(content="downloaded", tool_call_id="d0", name="download"),
    ]
    mw, request, handler, target = _workspace_read_setup(tmp_path, later)

    with _resolve_patch(target):
        await _wrap(mw, request, handler)
        second = await _wrap(mw, request, handler)

    assert second.content == "file body"
    assert handler.await_count == 2


async def test_a_workspace_read_after_a_write_runs_again() -> None:
    mw = LoopGuardMiddleware()
    args = {"path": "/workspace/x/canvas.md", "offset": 0, "limit": 10}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "read", "args": args, "id": "c0"}],
            ),
            ToolMessage(content="file body", tool_call_id="c0", name="read"),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "edit", "args": {"path": "/workspace/x/canvas.md"}, "id": "e0"}
                ],
            ),
            ToolMessage(content="edited", tool_call_id="e0", name="edit"),
        ]
    }
    handler = AsyncMock(side_effect=_succeeding("fresh body", name="read", call_id="again"))
    request = _request(name="read", args=args, call_id="again").override(
        state=state, tool=_tool_named("read")
    )

    await _wrap(mw, request, handler)
    second = await _wrap(mw, request, handler)

    assert second.content == "fresh body"
    assert handler.await_count == 2


async def test_read_fingerprint_needs_a_string_path() -> None:
    with (
        patch("app.agents.middleware.loop_guard.resolve_user_file") as resolve,
        patch("app.agents.middleware.loop_guard.log") as mock_log,
    ):
        result = await LoopGuardMiddleware._read_fingerprint({"user_id": "u1"}, {"path": 123})
    assert result is None
    resolve.assert_not_awaited()
    mock_log.warning.assert_not_called()


async def test_read_fingerprint_needs_a_user() -> None:
    with patch("app.agents.middleware.loop_guard.resolve_user_file") as resolve:
        result = await LoopGuardMiddleware._read_fingerprint({}, {"path": "/workspace/x/canvas.md"})
    assert result is None
    resolve.assert_not_awaited()


@pytest.mark.parametrize(
    ("ids", "expected_session"),
    [
        (
            {
                "user_id": "u1",
                "vfs_session_id": "sess-1",
                "conversation_id": "conv-1",
                "thread_id": "thread-1",
            },
            "sess-1",
        ),
        ({"user_id": "u1", "conversation_id": "conv-1"}, "conv-1"),
        ({"user_id": "u1", "thread_id": "thread-1"}, "thread-1"),
    ],
)
async def test_read_fingerprint_uses_the_runs_user_and_session(
    tmp_path: Path, ids: dict[str, str], expected_session: str
) -> None:
    from app.agents.tools.coding._context import canonical_rel

    target = tmp_path / "canvas.md"
    target.write_text("file body")
    with (
        patch("app.agents.middleware.loop_guard.canonical_rel", wraps=canonical_rel) as canonical,
        patch(
            "app.agents.middleware.loop_guard.resolve_user_file",
            AsyncMock(return_value=target),
        ) as resolve,
    ):
        result = await LoopGuardMiddleware._read_fingerprint(
            cast(AgentConfigurable, ids), {"path": "/workspace/x/canvas.md"}
        )

    stat = target.stat()
    assert result == (stat.st_mtime_ns, stat.st_size)
    assert canonical.call_args.kwargs["session_id"] == expected_session
    assert resolve.call_args.args[0] == "u1"
    _, expected_rel = canonical_rel("/workspace/x/canvas.md", session_id=expected_session)
    assert resolve.call_args.args[1] == expected_rel


async def test_a_repeated_retrieval_with_no_activation_since_gets_the_pointer_stub(
    reads_only: AsyncMock,
) -> None:
    del reads_only
    mw = LoopGuardMiddleware()
    args = {"query": "gmail tools"}
    state = {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[{"name": "retrieve_tools", "args": args, "id": "c0"}],
            ),
            ToolMessage(content="docs", tool_call_id="c0", name="retrieve_tools"),
            AIMessage(
                content="",
                tool_calls=[{"name": "retrieve_tools", "args": {"query": "other"}, "id": "c9"}],
            ),
            ToolMessage(content="other docs", tool_call_id="c9", name="retrieve_tools"),
        ]
    }
    handler = AsyncMock(side_effect=_succeeding("docs", name="retrieve_tools", call_id="again"))
    request = _request(name="retrieve_tools", args=args, call_id="again").override(
        state=state, tool=_tool_named("retrieve_tools")
    )

    first = await _wrap(mw, request, handler)
    second = await _wrap(mw, request, handler)

    assert first.content == "docs"
    assert second.content == LOOP_GUARD_UNCHANGED_NOTE
    assert second.additional_kwargs[LOOP_GUARD_POINTER_KWARG] is True
    handler.assert_awaited_once()


async def test_a_retrieval_after_an_activation_runs_again() -> None:
    mw = LoopGuardMiddleware()
    args = {"query": "gmail tools"}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "retrieve_tools", "args": args, "id": "c0"}],
            ),
            ToolMessage(content="docs", tool_call_id="c0", name="retrieve_tools"),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "activate_integration",
                        "args": {"integration_id": "gmail"},
                        "id": "a0",
                    }
                ],
            ),
            ToolMessage(content="activated", tool_call_id="a0", name="activate_integration"),
        ]
    }
    handler = AsyncMock(side_effect=_succeeding("docs", name="retrieve_tools", call_id="again"))
    request = _request(name="retrieve_tools", args=args, call_id="again").override(
        state=state, tool=_tool_named("retrieve_tools")
    )

    def only_retrieve_reads(resolved: ResolvedTool) -> ToolEffect:
        return ToolEffect.WRITE if resolved.name == "activate_integration" else ToolEffect.READ

    with (
        patch(
            "app.agents.middleware.loop_guard.tool_effect",
            AsyncMock(side_effect=only_retrieve_reads),
        ),
        patch(
            "app.agents.middleware.loop_guard.find_tool", AsyncMock(side_effect=_resolve_by_name)
        ),
    ):
        await _wrap(mw, request, handler)
        second = await _wrap(mw, request, handler)

    assert second.content == "docs"
    assert handler.await_count == 2


async def test_a_retrieval_whose_latest_run_failed_runs_again(
    reads_only: AsyncMock,
) -> None:
    del reads_only
    mw = LoopGuardMiddleware()
    args = {"query": "gmail tools"}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "retrieve_tools", "args": args, "id": "c0"}],
            ),
            ToolMessage(
                content="no docs", tool_call_id="c0", name="retrieve_tools", status="error"
            ),
        ]
    }
    handler = AsyncMock(side_effect=_succeeding("docs", name="retrieve_tools", call_id="again"))
    request = _request(name="retrieve_tools", args=args, call_id="again").override(
        state=state, tool=_tool_named("retrieve_tools")
    )

    await _wrap(mw, request, handler)
    second = await _wrap(mw, request, handler)

    assert second.content == "docs"
    assert handler.await_count == 2


def _retrieval_state(*messages: Any) -> State:
    return {"messages": list(messages)}


def _retrieve_call(call_id: str, query: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": "retrieve_tools", "args": {"query": query}, "id": call_id}],
    )


def _retrieve_request(query: str = "a") -> GatedCall:
    return GatedCall(name="retrieve_tools", id="x", args={"query": query})


def test_earlier_retrieval_skips_other_queries_and_names_what_ran_after() -> None:
    state = _retrieval_state(
        _retrieve_call("c0", "a"),
        ToolMessage(content="A", tool_call_id="c0", name="retrieve_tools"),
        _retrieve_call("c1", "b"),
        ToolMessage(content="B", tool_call_id="c1", name="retrieve_tools"),
    )

    found = LoopGuardMiddleware._earlier_live_result(state, _retrieve_request("a"))

    assert found is not None
    assert found.result == "A"
    assert found.folded is False
    assert found.later_tools == frozenset({"retrieve_tools"})


def test_earlier_retrieval_matches_the_result_by_call_id() -> None:
    state = _retrieval_state(
        _retrieve_call("c0", "a"),
        ToolMessage(content="other", tool_call_id="zz", name="retrieve_tools"),
        ToolMessage(content="docs", tool_call_id="c0", name="retrieve_tools"),
    )

    found = LoopGuardMiddleware._earlier_live_result(state, _retrieve_request("a"))

    assert found is not None
    assert found.result == "docs"


def test_earlier_retrieval_without_a_result_is_none() -> None:
    state = _retrieval_state(_retrieve_call("c0", "a"))

    assert LoopGuardMiddleware._earlier_live_result(state, _retrieve_request("a")) is None


def test_earlier_retrieval_latest_failed_is_none() -> None:
    state = _retrieval_state(
        _retrieve_call("c0", "a"),
        ToolMessage(content="no", tool_call_id="c0", name="retrieve_tools", status="error"),
    )

    assert LoopGuardMiddleware._earlier_live_result(state, _retrieve_request("a")) is None


def test_earlier_retrieval_latest_unanswered_is_none() -> None:
    state = _retrieval_state(
        _retrieve_call("c0", "a"),
        ToolMessage(content="old", tool_call_id="c0", name="retrieve_tools"),
        _retrieve_call("c1", "a"),
    )

    assert LoopGuardMiddleware._earlier_live_result(state, _retrieve_request("a")) is None


def test_earlier_live_result_skips_the_pending_call_it_is_answering() -> None:
    state = _retrieval_state(
        _retrieve_call("c0", "a"),
        ToolMessage(content="docs", tool_call_id="c0", name="retrieve_tools"),
        _retrieve_call("again", "a"),
    )

    found = LoopGuardMiddleware._earlier_live_result(
        state, GatedCall(name="retrieve_tools", id="again", args={"query": "a"})
    )

    assert found is not None
    assert found.result == "docs"


def test_earlier_retrieval_finds_a_call_at_the_thread_start() -> None:
    state = _retrieval_state(
        _retrieve_call("c0", "a"),
        ToolMessage(content="docs", tool_call_id="c0", name="retrieve_tools"),
    )

    found = LoopGuardMiddleware._earlier_live_result(state, _retrieve_request("a"))

    assert found is not None
    assert found.result == "docs"
    assert found.folded is False


async def test_a_retrieval_after_a_readonly_call_still_gets_the_pointer_stub(
    reads_only: AsyncMock,
) -> None:
    del reads_only
    mw = LoopGuardMiddleware()
    args = {"query": "gmail tools"}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "retrieve_tools", "args": args, "id": "c0"}],
            ),
            ToolMessage(content="docs", tool_call_id="c0", name="retrieve_tools"),
            AIMessage(
                content="",
                tool_calls=[{"name": "search_memory", "args": {"q": "x"}, "id": "s0"}],
            ),
            ToolMessage(content="memory", tool_call_id="s0", name="search_memory"),
        ]
    }
    handler = AsyncMock(side_effect=_succeeding("docs", name="retrieve_tools", call_id="again"))
    request = _request(name="retrieve_tools", args=args, call_id="again", user_id="u1").override(
        state=state, tool=_tool_named("retrieve_tools")
    )

    with patch(
        "app.agents.middleware.loop_guard.find_tool", AsyncMock(side_effect=_resolve_by_name)
    ) as resolved:
        await _wrap(mw, request, handler)
        second = await _wrap(mw, request, handler)

    assert second.content == LOOP_GUARD_UNCHANGED_NOTE
    handler.assert_awaited_once()
    assert resolved.call_args.args == ("u1", "search_memory")


async def test_repeated_retrieval_resolves_the_tool_for_the_runs_user() -> None:
    mw = LoopGuardMiddleware()
    args = {"query": "gmail tools"}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "retrieve_tools", "args": args, "id": "c0"}],
            ),
            ToolMessage(content="docs", tool_call_id="c0", name="retrieve_tools"),
        ]
    }
    handler = AsyncMock(side_effect=_succeeding("docs", name="retrieve_tools", call_id="again"))
    request = _request(name="retrieve_tools", args=args, call_id="again", user_id="u1").override(
        state=state, tool=_tool_named("retrieve_tools")
    )

    with (
        patch(
            "app.agents.middleware.loop_guard.find_tool", AsyncMock(side_effect=_resolve_by_name)
        ) as resolved,
        patch(
            "app.agents.middleware.loop_guard.tool_effect", AsyncMock(return_value=ToolEffect.READ)
        ),
    ):
        await _wrap(mw, request, handler)
        await _wrap(mw, request, handler)

    assert resolved.call_args.args == ("u1", "retrieve_tools")


@pytest.mark.regression
async def test_a_repeated_activation_gets_the_pointer_stub() -> None:
    mw = LoopGuardMiddleware()
    args = {"integration_id": "gmail"}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "activate_integration", "args": args, "id": "a0"}],
            ),
            ToolMessage(
                content="activated",
                tool_call_id="a0",
                name="activate_integration",
                artifact={"activated_integration": "gmail"},
            ),
            # The executor passes the current AIMessage in the tool request state.
            AIMessage(
                content="",
                tool_calls=[{"name": "activate_integration", "args": args, "id": "again"}],
            ),
        ]
    }
    handler = AsyncMock(
        side_effect=_succeeding("activated", name="activate_integration", call_id="again")
    )
    request = _request(name="activate_integration", args=args, call_id="again").override(
        state=state, tool=_tool_named("activate_integration")
    )

    first = await _wrap(mw, request, handler)
    second = await _wrap(mw, request, handler)

    assert first.content == "activated"
    assert second.content == LOOP_GUARD_UNCHANGED_NOTE
    assert second.additional_kwargs[LOOP_GUARD_POINTER_KWARG] is True
    handler.assert_awaited_once()


@pytest.mark.regression
async def test_a_repeated_activation_folded_into_the_work_log_is_not_run_again() -> None:
    """A fold drops the activation reply; its artifact permits reuse while its APP_GUIDE stays live."""
    mw = LoopGuardMiddleware()
    args = {"integration_id": "gmail"}
    folded = {
        "messages": [
            SystemMessage(content="# App guide: gmail", additional_kwargs={"app_guide": "gmail"}),
            HumanMessage(content="check it", id="request-1"),
        ],
        "work_log": [
            WorkRecord(
                request_id="request-1",
                call={
                    "name": "activate_integration",
                    "args": args,
                    "id": "a0",
                    "type": "tool_call",
                },
                result="activated",
                artifact={"activated_integration": "gmail"},
            )
        ],
    }
    request = _request(name="activate_integration", args=args, call_id="again").override(
        state=folded, tool=_tool_named("activate_integration")
    )
    handler = AsyncMock(
        side_effect=_succeeding("activated", name="activate_integration", call_id="again")
    )

    await _wrap(mw, request, handler)
    result = await _wrap(mw, request, handler)

    handler.assert_awaited_once()
    assert result.content == (
        "[Loop guard: this integration is already active in this run and its tools are still "
        "loaded — use them instead of activating it again.]"
    )
    assert result.name == "activate_integration"
    assert result.tool_call_id == "again"
    assert result.additional_kwargs[LOOP_GUARD_POINTER_KWARG] is True
    assert result.additional_kwargs[LOOP_GUARD_SIGNAL_KWARG] == StallSignal.IDENTICAL_REPEAT.value


@pytest.mark.regression
async def test_a_folded_mid_run_activation_without_app_guide_runs_again() -> None:
    """Without a live APP_GUIDE, blocking re-activation leaves the model with no notes or schemas."""
    mw = LoopGuardMiddleware()
    args = {"integration_id": "gmail"}
    folded = {
        "messages": [HumanMessage(content="check it", id="request-1")],
        "work_log": [
            WorkRecord(
                request_id="request-1",
                call={
                    "name": "activate_integration",
                    "args": args,
                    "id": "a0",
                    "type": "tool_call",
                },
                result="activated",
                artifact={"activated_integration": "gmail"},
            )
        ],
    }
    request = _request(name="activate_integration", args=args, call_id="again").override(
        state=folded, tool=_tool_named("activate_integration")
    )
    handler = AsyncMock(
        side_effect=_succeeding("full schemas", name="activate_integration", call_id="again")
    )

    result = await _wrap(mw, request, handler)
    handler.assert_awaited_once()
    assert result.content == "full schemas"


@pytest.mark.regression
async def test_activation_reuse_follows_a_pointer_to_the_loaded_reply_on_a_third_call() -> None:
    mw = LoopGuardMiddleware()
    args = {"integration_id": "gmail"}
    state: dict[str, Any] = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "activate_integration", "args": args, "id": "a0"}],
            ),
            ToolMessage(
                content="activated",
                tool_call_id="a0",
                name="activate_integration",
                artifact={"activated_integration": "gmail"},
            ),
        ]
    }

    async def handler(_request: ToolCallRequest) -> ToolMessage:
        return ToolMessage(
            content="activated again",
            tool_call_id="c1",
            name="activate_integration",
            artifact={"activated_integration": "gmail"},
        )

    handler_mock = AsyncMock(side_effect=handler)
    result = None
    for call_id in ("c1", "c2", "c3"):
        state["messages"].append(
            AIMessage(
                content="",
                tool_calls=[{"name": "activate_integration", "args": args, "id": call_id}],
            )
        )
        request = _request(name="activate_integration", args=args, call_id=call_id).override(
            state=state, tool=_tool_named("activate_integration")
        )
        result = await _wrap(mw, request, handler_mock)
        state["messages"].append(result)

    assert result is not None
    assert result.content == LOOP_GUARD_UNCHANGED_NOTE
    assert handler_mock.await_count == 1


async def test_a_repeated_activation_connect_prompt_is_not_reused() -> None:
    """An unconnected activation has no ActivationRecord, so a retry must reload after the user connects."""
    mw = LoopGuardMiddleware()
    args = {"integration_id": "gmail"}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "activate_integration", "args": args, "id": "a0"}],
            ),
            ToolMessage(
                content="Gmail is not connected yet",
                tool_call_id="a0",
                name="activate_integration",
            ),
        ]
    }
    handler = AsyncMock(
        side_effect=_succeeding("activated", name="activate_integration", call_id="again")
    )
    request = _request(name="activate_integration", args=args, call_id="again").override(
        state=state, tool=_tool_named("activate_integration")
    )

    await _wrap(mw, request, handler)
    second = await _wrap(mw, request, handler)

    assert second.content == "activated"
    assert handler.await_count == 2


async def test_an_activation_after_an_account_change_runs_again() -> None:
    mw = LoopGuardMiddleware()
    args = {"integration_id": "gmail"}
    state = {
        "messages": [
            HumanMessage(content="check it", id="request-1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "activate_integration", "args": args, "id": "a0"}],
            ),
            ToolMessage(
                content="activated",
                tool_call_id="a0",
                name="activate_integration",
                artifact={"activated_integration": "gmail"},
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "disconnect_integration",
                        "args": {"integration_id": "gmail"},
                        "id": "d0",
                    }
                ],
            ),
            ToolMessage(content="disconnected", tool_call_id="d0", name="disconnect_integration"),
        ]
    }
    handler = AsyncMock(
        side_effect=_succeeding("activated", name="activate_integration", call_id="again")
    )
    request = _request(name="activate_integration", args=args, call_id="again").override(
        state=state, tool=_tool_named("activate_integration")
    )

    await _wrap(mw, request, handler)
    second = await _wrap(mw, request, handler)

    assert second.content == "activated"
    assert handler.await_count == 2


def test_earlier_live_result_unwraps_an_execute_proxy_activation() -> None:
    state = _retrieval_state(
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "execute",
                    "args": {
                        "tool_name": "activate_integration",
                        "data": {"integration_id": "gmail"},
                    },
                    "id": "e0",
                }
            ],
        ),
        ToolMessage(content="activated", tool_call_id="e0", name="execute"),
    )

    found = LoopGuardMiddleware._earlier_live_result(
        state,
        GatedCall(
            name="execute",
            id="e1",
            args={"tool_name": "activate_integration", "data": {"integration_id": "gmail"}},
        ),
    )

    assert found is not None
    assert found.result == "activated"


async def test_a_repeated_call_is_signalled_identical_repeat() -> None:
    mw = LoopGuardMiddleware()
    results = [await _wrap(mw, _request(), _succeeding()) for _ in range(LOOP_GUARD_STOP_REPEAT)]

    assert (
        results[LOOP_GUARD_WARN_REPEAT - 2].additional_kwargs.get(LOOP_GUARD_SIGNAL_KWARG) is None
    )
    for result in (results[LOOP_GUARD_WARN_REPEAT - 1], results[-1]):
        assert result.additional_kwargs[LOOP_GUARD_SIGNAL_KWARG] == StallSignal.IDENTICAL_REPEAT


async def test_failures_are_signalled_by_how_they_repeat() -> None:
    mw = LoopGuardMiddleware()
    identical = await _run(mw, LOOP_GUARD_WARN_IDENTICAL)
    spread = [
        await _wrap(mw, _request(name="lookup", args={"q": str(i)}), _failing(name="lookup"))
        for i in range(LOOP_GUARD_WARN_SAME_TOOL)
    ]

    assert identical[-1].additional_kwargs[LOOP_GUARD_SIGNAL_KWARG] == StallSignal.IDENTICAL_FAILURE
    assert spread[-1].additional_kwargs[LOOP_GUARD_SIGNAL_KWARG] == StallSignal.SAME_TOOL_FAILURE


def _turn(*calls: tuple[str, dict[str, Any]]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": n, "args": a, "id": f"c{i}"} for i, (n, a) in enumerate(calls)],
    )


def test_a_turn_is_named_by_its_calls_not_their_ids_or_order() -> None:
    first = _turn(("read", {"page": 1}), ("send", {"to": "a"}))
    reordered = AIMessage(content="", tool_calls=list(reversed(first.tool_calls)))

    assert turn_signature(first) == turn_signature(reordered)
    assert turn_signature(first) != turn_signature(_turn(("read", {"page": 2})))
    assert turn_signature(AIMessage(content="done")) == turn_signature(AIMessage(content="again"))


@pytest.mark.parametrize(
    ("turns", "signal"),
    [
        pytest.param("AAA", StallSignal.IDENTICAL_REPEAT, id="one-turn-three-times"),
        pytest.param("ABABAB", StallSignal.OSCILLATION, id="period-two"),
        pytest.param("xABCABCABC", StallSignal.OSCILLATION, id="period-three-after-progress"),
        pytest.param("AA", None, id="two-is-not-yet-a-loop"),
        pytest.param("ABABA", None, id="period-two-not-yet-thrice"),
        pytest.param("ABCDABCDABCD", None, id="period-four-is-work"),
        pytest.param("ABCDEF", None, id="all-new"),
    ],
)
def test_the_latest_turns_are_stuck_only_in_a_short_cycle_seen_three_times(
    turns: str, signal: StallSignal | None
) -> None:
    assert stuck_cycle(list(turns)) is signal


def _tool_named(name: str) -> MagicMock:
    tool = MagicMock()
    tool.name = name
    return tool


async def test_a_reused_read_is_named_and_stamped_as_the_call_it_answers(
    reads_only: AsyncMock,
) -> None:
    result = await _wrap(
        LoopGuardMiddleware(), _read_request(_folded_read_state()), _succeeding("unused")
    )

    assert result.name == "GMAIL_FETCH_THREAD"
    assert result.additional_kwargs == {LOOP_GUARD_SIGNAL_KWARG: StallSignal.IDENTICAL_REPEAT.value}


async def test_a_direct_tool_is_judged_as_the_tool_its_name_resolves_to(
    reads_only: AsyncMock,
) -> None:
    """The bound object may be a scout's sampled copy; the canonical tool carries the declaration."""
    fetch = _tool_named("GMAIL_FETCH_THREAD")
    resolved = ResolvedTool("GMAIL_FETCH_THREAD", fetch, True)
    request = _read_request(_folded_read_state()).override(tool=fetch)
    with patch(
        "app.agents.middleware.loop_guard.find_tool", AsyncMock(return_value=resolved)
    ) as resolve:
        await _wrap(LoopGuardMiddleware(), request, _succeeding("unused"))

    resolve.assert_awaited_once_with(None, "GMAIL_FETCH_THREAD")
    reads_only.assert_awaited_once_with(resolved)


def _proxied_read(state: dict[str, Any]) -> ToolCallRequest:
    """Build a read that reaches the guard through the execute proxy, as code mode sends it."""
    return ToolCallRequest(
        tool_call={
            "name": "execute",
            "args": {
                "task_description": "Re-reading the thread",
                "tool_name": "GMAIL_FETCH_THREAD",
                "data": {"thread_ids": ["t1"]},
            },
            "id": "again",
        },
        tool=_tool_named("execute"),
        state=state,
        runtime=_runtime({"configurable": {"thread_id": "thread-1", "user_id": "user-9"}}),
    )


async def test_a_proxied_read_is_judged_as_the_tool_it_really_runs(
    reads_only: AsyncMock,
) -> None:
    fetch = ResolvedTool("GMAIL_FETCH_THREAD", _tool_named("GMAIL_FETCH_THREAD"), True)
    resolved = AsyncMock(return_value=fetch)
    with patch("app.agents.middleware.loop_guard.find_tool", resolved):
        result = await _wrap(
            LoopGuardMiddleware(), _proxied_read(_folded_read_state()), _succeeding("unused")
        )

    resolved.assert_awaited_once_with("user-9", "GMAIL_FETCH_THREAD")
    reads_only.assert_awaited_once_with(fetch)
    assert result.content == f"{_FETCHED}{TOOL_RESULT_NOTE_SEPARATOR}{LOOP_GUARD_REUSED_NOTE}"
    assert result.name == "execute"


async def test_a_proxied_tool_that_no_longer_resolves_is_judged_as_nothing() -> None:
    judged = AsyncMock(return_value=ToolEffect.WRITE)
    handler = AsyncMock(side_effect=_succeeding("fetched again", name="execute"))
    with (
        patch("app.agents.middleware.loop_guard.find_tool", AsyncMock(return_value=None)),
        patch("app.agents.middleware.loop_guard.tool_effect", judged),
    ):
        await _wrap(LoopGuardMiddleware(), _proxied_read(_folded_read_state()), handler)

    judged.assert_not_awaited()
    handler.assert_awaited_once()


def _read_then(later_tool: str) -> dict[str, Any]:
    """Build a run whose fold took both its read and a later call into its work log."""
    state = _folded_read_state()
    later = WorkRecord(
        request_id="request-1",
        call={
            "name": later_tool,
            "args": {"thread_ids": ["t1"]},
            "id": "later",
            "type": "tool_call",
        },
        result="done",
    )
    return {**state, "work_log": [*state["work_log"], later]}


async def _judge_by_name(resolved: ResolvedTool) -> ToolEffect:
    return ToolEffect.WRITE if resolved.name == "GMAIL_TRASH_THREAD" else ToolEffect.READ


async def _resolve_by_name(_user_id: str | None, name: str) -> ResolvedTool:
    return ResolvedTool(name, _tool_named(name), True)


@pytest.mark.parametrize(
    ("later_tool", "reused"),
    [("GMAIL_TRASH_THREAD", False), ("GMAIL_LIST_LABELS", True)],
)
async def test_a_saved_read_is_reused_only_while_nothing_since_has_written(
    later_tool: str, reused: bool
) -> None:
    """A thread trashed after it was read reads differently now, so it is fetched again."""
    handler = AsyncMock(side_effect=_succeeding("fetched again", name="GMAIL_FETCH_THREAD"))
    request = ToolCallRequest(
        tool_call={"name": "GMAIL_FETCH_THREAD", "args": {"thread_ids": ["t1"]}, "id": "again"},
        tool=_tool_named("GMAIL_FETCH_THREAD"),
        state=_read_then(later_tool),
        runtime=_runtime({"configurable": {"thread_id": "thread-1", "user_id": "user-9"}}),
    )
    with (
        patch(
            "app.agents.middleware.loop_guard.find_tool", AsyncMock(side_effect=_resolve_by_name)
        ) as resolve,
        patch(
            "app.agents.middleware.loop_guard.tool_effect", AsyncMock(side_effect=_judge_by_name)
        ),
    ):
        result = await _wrap(LoopGuardMiddleware(), request, handler)

    assert (handler.await_count == 0) is reused
    assert (result.content == "fetched again") is not reused
    assert resolve.await_args_list == [
        call("user-9", "GMAIL_FETCH_THREAD"),
        call("user-9", later_tool),
    ]


async def _registry_down_for_labels(user_id: str | None, name: str) -> ResolvedTool:
    if name == "GMAIL_LIST_LABELS":
        raise RuntimeError("registry down")
    return await _resolve_by_name(user_id, name)


async def test_a_later_tool_that_cannot_be_resolved_means_the_read_runs_again() -> None:
    handler = AsyncMock(side_effect=_succeeding("fetched again", name="GMAIL_FETCH_THREAD"))
    request = _read_request(_read_then("GMAIL_LIST_LABELS")).override(
        tool=_tool_named("GMAIL_FETCH_THREAD")
    )
    with (
        patch(
            "app.agents.tools.execute.resolver.resolve_tool",
            AsyncMock(side_effect=_registry_down_for_labels),
        ),
        patch("app.agents.tools.execute.resolver.log"),
        patch(
            "app.agents.middleware.loop_guard.tool_effect", AsyncMock(side_effect=_judge_by_name)
        ),
    ):
        result = await _wrap(LoopGuardMiddleware(), request, handler)

    handler.assert_awaited_once()
    assert result.content == "fetched again"


async def test_a_saved_success_breaks_the_consecutive_identical_streak(
    reads_only: AsyncMock,
) -> None:
    del reads_only
    mw = LoopGuardMiddleware()
    await _run(mw, LOOP_GUARD_WARN_IDENTICAL - 1)
    reused = await _wrap(mw, _read_request(_folded_read_state()), AsyncMock())
    assert mw._runs[("thread-1", _UNKNOWN_RUN)].last_failure_key is None
    result = await _wrap(mw, _request(), _failing())

    assert str(reused.content).endswith(LOOP_GUARD_REUSED_NOTE)
    # Without the reset this would be the threshold-th consecutive failure.
    assert "loop_guard_warned" not in result.additional_kwargs


async def test_a_workspace_read_under_an_alias_still_runs_again(reads_only: AsyncMock) -> None:
    """The model may name query_json as query-json; the canonical tool decides, not the alias."""
    proxied = {"tool_name": "query-json", "data": {"path": "out.json"}}
    record = WorkRecord(
        request_id="request-1",
        call={"name": "execute", "args": proxied, "id": "early", "type": "tool_call"},
        result="old contents",
    )
    state = {
        "messages": [HumanMessage(content="check the file", id="request-1")],
        "work_log": [record],
    }
    request = ToolCallRequest(
        tool_call={"name": "execute", "args": proxied, "id": "again"},
        tool=_tool_named("execute"),
        state=state,
        runtime=_runtime({"configurable": {"thread_id": "thread-1", "user_id": "user-9"}}),
    )
    handler = AsyncMock(side_effect=_succeeding("current contents", name="execute"))
    resolved = ResolvedTool("query_json", _tool_named("query_json"), False)
    with patch("app.agents.middleware.loop_guard.find_tool", AsyncMock(return_value=resolved)):
        result = await _wrap(LoopGuardMiddleware(), request, handler)

    handler.assert_awaited_once()
    assert result.content == "current contents"
    reads_only.assert_not_awaited()
