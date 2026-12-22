"""How a run's calls and turns are named, and when its latest turns are stuck in a cycle.

The loop guard keys its per-call counters with call_key; the subagent runner names
each model turn with turn_signature and logs the cycle stuck_cycle finds on a
stalled run's wide event. A leaf, so both can read it without importing each other.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
import hashlib
import json

from langchain_core.messages import AIMessage, ToolCall

from app.constants.llm import LOOP_GUARD_CYCLE_MAX_PERIOD, LOOP_GUARD_CYCLE_REPEATS


class StallSignal(StrEnum):
    """What a stuck run was stuck on, as its wide event names it."""

    #: The same call, arguments and all, again and again.
    IDENTICAL_REPEAT = "identical_repeat"
    #: The same call failing again and again.
    IDENTICAL_FAILURE = "identical_failure"
    #: One tool failing again and again, whatever its arguments.
    SAME_TOOL_FAILURE = "same_tool_failure"
    #: Different arguments returning a result the run already had (paging past the end).
    SAME_RESULT = "same_result"
    #: A short cycle of turns repeating (A, B, A, B, A, B).
    OSCILLATION = "oscillation"
    #: Segments that changed nothing, with no sharper signal behind them.
    NO_NEW_STATE = "no_new_state"


#: A turn that called no tool: a plain reply the graph sent back rather than ended on.
_REPLY_TURN = "reply"


def call_key(args: object) -> str:
    """Return a stable key for a call's arguments, whatever their key order."""
    try:
        serialized = json.dumps(args, sort_keys=True, default=str)
    except (TypeError, ValueError):
        serialized = str(args)
    # Equivalent under mutation: usedforsecurity changes no digest, only FIPS policy.
    return hashlib.md5(serialized.encode(), usedforsecurity=False).hexdigest()  # nosec B324 # pragma: no mutate


def turn_signature(message: AIMessage) -> str:
    """Name one model turn by the calls it made, so a repeated turn reads as the same."""
    calls = sorted(_call_signature(c) for c in message.tool_calls)
    # Equivalent under mutation: signatures are only compared, so any separator works.
    return "|".join(calls) or _REPLY_TURN  # pragma: no mutate


def _call_signature(call: ToolCall) -> str:
    return f"{call['name']}:{call_key(call['args'])}"


def stuck_cycle(turns: Sequence[str]) -> StallSignal | None:
    """Name the cycle the latest turns repeat, if they repeat one.

    Period 1 is the identical repeat (a refused finish never reaches the loop
    guard's per-call counters); periods 2 and 3 are an oscillation.
    """
    for period in range(1, LOOP_GUARD_CYCLE_MAX_PERIOD + 1):
        span = period * LOOP_GUARD_CYCLE_REPEATS
        if len(turns) < span:
            return None
        tail = turns[-span:]
        if all(tail[i] == tail[i % period] for i in range(span)):
            return StallSignal.IDENTICAL_REPEAT if period == 1 else StallSignal.OSCILLATION
    return None
