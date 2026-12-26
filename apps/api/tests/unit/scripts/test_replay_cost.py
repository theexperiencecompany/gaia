"""The replay prices recorded runs, so a wrong cache rule or a text field in the export is a wrong answer.

Prices are gpt-6-luna's per 1M tokens: 0.10 plain, 0.01 read, 0.125 written for 30 minutes,
0.25 written for 12 hours. 4.35 characters make a token, so 4350 characters are 1000 tokens.
"""

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ValidationError
import pytest
from scripts.replay_cost.cache import STATIC_LIFETIME_SECONDS, Block, PrefixCache
from scripts.replay_cost.export import Shaper
from scripts.replay_cost.replay import CapResults, replay
from scripts.replay_cost.shapes import RUNS, Call, Kind, Message, Run

from app.agents.context.slots import PromptSlot
from app.constants.graphs import GraphName

pytestmark = pytest.mark.unit

ROOT = ("gpt-6-luna", "executor_agent")


def _id(number: int) -> str:
    return f"{number:012x}"


def _message(number: int, chars: int, kind: Kind = Kind.HUMAN, call: Call | None = None) -> Message:
    slot = PromptSlot.STATIC if kind == Kind.SYSTEM else PromptSlot.CONVERSATION
    return Message(
        kind=kind, id=_id(number), slot=slot, chars=chars, fingerprint=_id(number), call=call
    )


def _call(at: float, input_tokens: int) -> Call:
    return Call(
        model="gpt-6-luna",
        at=at,
        input_tokens=input_tokens,
        output_tokens=0,
        cached_tokens=0,
        cache_write_tokens=0,
        cost_usd=0.0,
    )


def _run(*messages: Message) -> list[Run]:
    return [Run(agent=GraphName.EXECUTOR, messages=list(messages))]


def test_a_second_identical_request_reads_what_the_first_wrote() -> None:
    cache = PrefixCache()
    blocks = [Block("static", 1000, STATIC_LIFETIME_SECONDS), Block("hello", 500)]

    first = cache.send(ROOT, 100, blocks, at=0)
    second = cache.send(ROOT, 100, blocks, at=60)

    assert (first.cached_tokens, first.long_written_tokens) == (0, 1100)
    assert (second.cached_tokens, second.long_written_tokens) == (1600, 0)


def test_a_prefix_lives_half_an_hour_from_its_last_read() -> None:
    cache = PrefixCache()
    opening = Block("opening", 1000)
    cache.send(ROOT, 0, [opening], at=0)

    read_at_1000 = cache.send(ROOT, 0, [opening, Block("a", 10)], at=1000)
    read_at_2500 = cache.send(ROOT, 0, [opening, Block("b", 10)], at=2500)
    after_a_gap = cache.send(ROOT, 0, [opening, Block("c", 10)], at=2500 + 1801)

    assert read_at_1000.cached_tokens == 1000
    assert read_at_2500.cached_tokens == 1000
    assert after_a_gap.cached_tokens == 0


def test_a_removed_message_loses_the_cache_from_its_place_on() -> None:
    static, asked = _message(1, 4350, Kind.SYSTEM), _message(2, 435)
    reply = _message(3, 435, Kind.AI, _call(0, 1100))
    last = _message(5, 435, Kind.AI, _call(60, 1300))
    removal = Message(kind=Kind.REMOVE, id=asked.id)

    kept = replay(_run(static, asked, reply, _message(4, 435), last))
    removed = replay(_run(static, asked, reply, removal, _message(4, 435), last))

    assert kept[GraphName.EXECUTOR].replayed_cached_tokens == pytest.approx(1100)
    assert removed[GraphName.EXECUTOR].replayed_cached_tokens == pytest.approx(1000)


def test_capping_results_lowers_the_price_of_only_the_calls_that_carry_them() -> None:
    before = (
        _message(1, 4350, Kind.SYSTEM),
        _message(2, 435),
        _message(3, 435, Kind.AI, _call(0, 1100)),
    )
    after = (_message(4, 8700, Kind.TOOL), _message(5, 435, Kind.AI, _call(60, 3200)))
    cap = CapResults(chars=435)

    def usd(runs: list[Run], change: CapResults | None = None) -> float:
        return replay(runs, change)[GraphName.EXECUTOR].replayed_usd

    # Call 1: 1000 tokens written for 12h (0.00025) and 100 for 30m (0.0000125).
    assert usd(_run(*before), cap) == usd(_run(*before)) == pytest.approx(0.0002625)
    # Call 2 reads 1100 (0.000011) and writes 2100 (0.0002625), or 200 once capped (0.000025).
    assert usd(_run(*before, *after)) == pytest.approx(0.0002625 + 0.0002735)
    assert usd(_run(*before, *after), cap) == pytest.approx(0.0002625 + 0.000036)


@pytest.mark.parametrize(
    "extra",
    [{"text": "the message itself"}, {"fingerprint": "the message itself"}],
    ids=["unknown field", "text in a digest"],
)
def test_the_export_format_has_no_room_for_text(extra: dict[str, str]) -> None:
    message = {"kind": "human", "id": _id(1), **extra}

    with pytest.raises(ValidationError):
        RUNS.validate_python([{"agent": "comms_agent", "messages": [message]}])


def _reply(generation: str, call_id: str, tool: str) -> AIMessage:
    return AIMessage(
        "",
        id=f"run-{generation}",
        tool_calls=[{"name": tool, "args": {}, "id": call_id}],
        response_metadata={"id": generation},
        usage_metadata={"input_tokens": 1100, "output_tokens": 20, "total_tokens": 1120},
    )


def test_each_reply_takes_its_own_bill_once() -> None:
    first, second = _call(0, 1100), _call(60, 1100)
    bills = {"resp_a": first, "resp_b": second}
    shaper = Shaper()

    shaped = [
        shaper.shape(_reply(generation, "c1", "read"), bills).call
        for generation in ("resp_b", "resp_a", "resp_b", "resp_old")
    ]

    assert shaped == [second, first, None, None]


def test_messages_the_provider_tells_apart_never_share_a_fingerprint() -> None:
    shaper = Shaper()
    messages = [
        _reply("a", "c1", "read"),
        _reply("a", "c1", "write"),
        _reply("a", "c2", "read"),
        ToolMessage("done", tool_call_id="c1", id="t1"),
        ToolMessage("done", tool_call_id="c2", id="t2"),
    ]

    fingerprints = [shaper.shape(message, {}).fingerprint for message in messages]

    assert len(set(fingerprints)) == len(messages)


@pytest.mark.parametrize(("openings", "cached"), [(1, 2000), (2, 3000), (3, 3000)])
def test_openings_end_breakpoints_as_production_places_them(openings: int, cached: int) -> None:
    """A run that shares the openings but not what follows reads up to the last breakpoint, two at most."""
    static = _message(1, 4350, Kind.SYSTEM)
    # A request keeps every app guide but only the latest block about the user.
    slots = [PromptSlot.APP_GUIDE] * (openings - 1) + [PromptSlot.DYNAMIC_STABLE]
    shared = [
        _message(10 + n, 4350, Kind.SYSTEM).model_copy(update={"slot": slot})
        for n, slot in enumerate(slots)
    ]
    # No unseen head: each cached token below is one of the 1000-token messages above.
    asked = [
        [static, *shared, _message(n, 435), _message(n + 1, 435, Kind.AI, _call(n, 0))]
        for n in (20, 40)
    ]

    totals = replay([Run(agent=GraphName.EXECUTOR, messages=messages) for messages in asked])

    assert totals[GraphName.EXECUTOR].replayed_cached_tokens == pytest.approx(cached)
