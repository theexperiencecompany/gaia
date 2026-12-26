"""Rebuild each recorded call's request from its shapes and price it, with or without a change."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import override

from app.agents.context.slots import (
    LEADING_SLOTS,
    MAX_OPENING_BREAKPOINTS,
    PromptSlot,
)
from app.config.model_pricing import BilledTokens, calculate_token_cost
from app.constants.graphs import GraphName

from .cache import LIFETIME_SECONDS, STATIC_LIFETIME_SECONDS, Block, PrefixCache
from .shapes import Call, Kind, Message, Run

CHARS_PER_TOKEN = 4.35


@dataclass(frozen=True)
class CapResults:
    """Cut every tool result to at most chars, except those the model needs whole."""

    chars: int

    @override
    def __str__(self) -> str:
        return f"cap tool results at {self.chars} chars"

    def size(self, message: Message, _agent: GraphName) -> float:
        """Return how long message is under this change."""
        capped = message.kind == Kind.TOOL and not message.kept_whole
        return min(message.chars, self.chars) if capped else message.chars


@dataclass(frozen=True)
class ShrinkSlot:
    """Scale the text in one prompt slot, for one agent or all of them."""

    slot: PromptSlot
    factor: float
    agent: GraphName | None = None

    @override
    def __str__(self) -> str:
        return f"{self.slot.name} x{self.factor} for {self.agent or 'every agent'}"

    def size(self, message: Message, agent: GraphName) -> float:
        """Return how long message is under this change."""
        hit = message.slot == self.slot and self.agent in (None, agent)
        return message.chars * self.factor if hit else message.chars


Change = CapResults | ShrinkSlot


@dataclass
class Totals:
    """One agent's calls, what they really cost and what the replay says they cost."""

    calls: int = 0
    real_usd: float = 0.0
    replayed_usd: float = 0.0
    input_tokens: int = 0
    real_cached_tokens: int = 0
    replayed_cached_tokens: float = 0.0


@dataclass(frozen=True)
class _Recorded:
    call: Call
    run: int
    agent: GraphName
    thread: tuple[Message, ...]


def request_of(thread: Sequence[Message]) -> list[Message]:
    """Order a thread as it is sent: leading slots first, latest copy of each but every app guide."""
    latest: dict[PromptSlot, Message] = {}
    guides: list[Message] = []
    body: list[Message] = []
    for message in thread:
        if message.slot == PromptSlot.APP_GUIDE:
            guides.append(message)
        elif message.slot in LEADING_SLOTS:
            latest[message.slot] = message
        else:
            body.append(message)
    leading = sorted([*latest.values(), *guides], key=lambda m: (m.slot or 0))
    return [*leading, *body]


def _lifetimes(request: Sequence[Message]) -> list[int | None]:
    """Return how long the breakpoint after each message is kept, placed as production places them."""
    last_guide: int | None = None
    dynamic: int | None = None
    for place, message in enumerate(request):
        if place == 0:
            continue
        if message.slot == PromptSlot.APP_GUIDE:
            last_guide = place
        elif message.slot == PromptSlot.DYNAMIC_STABLE:
            dynamic = place
        elif message.slot != PromptSlot.ONBOARDING:
            break
    opening_places = {p for p in (last_guide, dynamic) if p is not None}
    if len(opening_places) > MAX_OPENING_BREAKPOINTS:
        opening_places = set(sorted(opening_places)[:MAX_OPENING_BREAKPOINTS])
    return [
        STATIC_LIFETIME_SECONDS
        if message.slot == PromptSlot.STATIC
        else LIFETIME_SECONDS
        if place in opening_places
        else None
        for place, message in enumerate(request)
    ]


def _recorded_calls(runs: Sequence[Run]) -> list[_Recorded]:
    """Return every call with its thread as it stood then, oldest first."""
    recorded: list[_Recorded] = []
    for index, run in enumerate(runs):
        thread: dict[str, Message] = {}
        for message in run.messages:
            if message.call is not None:
                recorded.append(_Recorded(message.call, index, run.agent, tuple(thread.values())))
            if message.kind == Kind.REMOVE_ALL:
                thread.clear()
            elif message.kind == Kind.REMOVE:
                thread.pop(message.id, None)
            else:
                thread[message.id] = message
    return sorted(recorded, key=lambda r: r.call.at)


def replay(runs: Sequence[Run], change: Change | None = None) -> dict[GraphName, Totals]:
    """Price every recorded call in the order it was made, against one cache."""
    cache = PrefixCache()
    tool_tokens: dict[int, float] = {}
    totals: defaultdict[GraphName, Totals] = defaultdict(Totals)
    for recorded in _recorded_calls(runs):
        call, request = recorded.call, request_of(recorded.thread)
        # What the provider counted beyond the messages is tool schemas; a run's first call sets it.
        unseen = call.input_tokens - sum(m.chars for m in request) / CHARS_PER_TOKEN
        head = tool_tokens.setdefault(recorded.run, max(0.0, unseen))
        blocks = [
            Block(
                fingerprint=message.fingerprint or "",
                tokens=(change.size(message, recorded.agent) if change else message.chars)
                / CHARS_PER_TOKEN,
                lifetime_seconds=lifetime,
            )
            for message, lifetime in zip(request, _lifetimes(request), strict=True)
        ]
        # An agent offers the same tools on every call: one loaded mid-run is an item of its own.
        read = cache.send((call.model, recorded.agent), head, blocks, call.at)
        cost = calculate_token_cost(
            call.model,
            BilledTokens(
                input_tokens=round(read.input_tokens),
                output_tokens=call.output_tokens,
                cached_tokens=round(read.cached_tokens),
                cache_write_tokens=round(read.input_tokens - read.cached_tokens),
                cache_write_12h_tokens=round(read.long_written_tokens),
            ),
        )
        if cost is None:
            raise ValueError(f"No price for {call.model} in app/config/model_pricing.py")
        total = totals[recorded.agent]
        total.calls += 1
        total.real_usd += call.cost_usd
        total.replayed_usd += cost.total_cost
        total.input_tokens += call.input_tokens
        total.real_cached_tokens += call.cached_tokens
        total.replayed_cached_tokens += read.cached_tokens
    return dict(totals)
