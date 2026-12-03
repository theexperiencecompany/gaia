"""How a run's calls and turns are named, and when its latest turns are stuck in a cycle.

The loop guard keys its per-call counters with call_key; the subagent runner names
each model turn with turn_signature and ends a segment whose turns stuck_cycle
finds repeating. A leaf, so both can read it without importing each other.
"""

from __future__ import annotations

from collections.abc import Sequence
import hashlib
import json

from langchain_core.messages import AIMessage

from app.constants.llm import LOOP_GUARD_CYCLE_MAX_PERIOD, LOOP_GUARD_CYCLE_REPEATS
from shared.py.analytics.catalog.agents import StallSignal

#: A turn that called no tool: a plain reply the graph sent back rather than ended on.
_REPLY_TURN = "reply"


def call_key(args: object) -> str:
    """Return a stable key for a call's arguments, whatever their key order."""
    try:
        serialized = json.dumps(args, sort_keys=True, default=str)
    except (TypeError, ValueError):
        serialized = str(args)
    return hashlib.md5(serialized.encode(), usedforsecurity=False).hexdigest()  # nosec B324


def turn_signature(message: AIMessage) -> str:
    """Name one model turn by the calls it made, so a repeated turn reads as the same."""
    calls = sorted(f"{c['name']}:{call_key(c['args'])}" for c in message.tool_calls)
    return "|".join(calls) or _REPLY_TURN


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
