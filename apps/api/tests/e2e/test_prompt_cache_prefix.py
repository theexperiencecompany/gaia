"""Every user's request opens on the same bytes, and each call of a run extends the one before it.

OpenAI bills a token read from its prompt cache at a tenth, and reads only a prefix some
earlier request ended a breakpoint at, byte for byte. Caching was fixed here several times
and broke again unseen, so these read the request bodies the real client builds for the real
graphs. A failure names the first thing that differs: move it after the static prompt, or
load it mid-run, rather than editing the test.
"""

from datetime import timedelta
from itertools import pairwise
import json
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
import pytest

from app.agents.context.tiers import AgentTier
from tests._harness.context_chain import FIXED_NOW, seed_only
from tests._harness.openai_responses import Turn
from tests.e2e._harness.agent_requests import (
    ADA,
    AGENTS,
    BO,
    DONE,
    Asker,
    agent_requests,
    load,
    resumed_requests,
)
from tests.e2e._harness.graph_run import call

pytestmark = pytest.mark.e2e

HANDOFF: dict[str, object] = call("call_executor", {"task": "check the inbox"})["args"]


def _shared_prefix(body: dict[str, Any]) -> dict[str, Any]:
    """Return all that decides what a request can read from another's cache: its settings, tools and marked opening."""
    items = body["input"]
    marked = [n for n, item in enumerate(items) if "prompt_cache_breakpoint" in json.dumps(item)]
    assert marked == [0], f"the breakpoint sits on input items {marked}, not on the static prompt"
    return {**body, "input": items[: marked[0] + 1]}


def _assert_extends(earlier: dict[str, Any], later: dict[str, Any]) -> None:
    """Assert later opens with earlier, whole: anything else re-bills what follows the difference."""
    assert {**later, "input": []} == {**earlier, "input": []}
    assert later["input"][: len(earlier["input"])] == earlier["input"]
    assert len(later["input"]) > len(earlier["input"])


@pytest.mark.parametrize("tier", AGENTS)
async def test_two_users_requests_are_the_same_up_to_the_breakpoint(tier: AgentTier) -> None:
    (adas, *_) = await agent_requests(tier, ["Hi."])
    (bos, *_) = await agent_requests(tier, ["Hi."], asker=BO, loaded=["get_weather"])

    assert json.dumps(_shared_prefix(adas)) == json.dumps(_shared_prefix(bos))
    # The users really differ, so equal bytes above are the prefix's doing.
    assert adas["input"][1:] != bos["input"][1:]


@pytest.mark.parametrize("tier", [AgentTier.EXECUTOR, AgentTier.SPAWN])
async def test_a_tool_loaded_mid_run_extends_the_request_instead_of_changing_it(
    tier: AgentTier,
) -> None:
    """Regression: a loaded tool joined the tools list, so the next call read nothing from the cache."""
    weather, pages = load("get_weather"), load("fetch_webpages")

    bodies = await agent_requests(tier, [weather, pages, weather, DONE])

    assert len(bodies) == 4
    for earlier, later in pairwise(bodies):
        _assert_extends(earlier, later)
    loaded = [
        [tool["name"] for tool in item["tools"]]
        for item in bodies[-1]["input"]
        if item.get("type") == "additional_tools"
    ]
    assert loaded == [["get_weather"], ["fetch_webpages"]]


async def _next_turn(tier: AgentTier, asker: Asker, query: str) -> list[AnyMessage]:
    """Return what the next turn adds to the thread: its own context, words and clock."""
    return await seed_only(
        tier,
        user=asker.user,
        sources=asker.knows,
        query=query,
        now=FIXED_NOW + timedelta(minutes=9),
    )


@pytest.mark.parametrize(
    ("tier", "script"),
    [
        (AgentTier.EXECUTOR, [load("get_weather"), DONE, DONE]),
        (AgentTier.COMMS, [[("call_executor", HANDOFF)], "On it.", "Done."]),
    ],
    ids=["executor", "comms"],
)
async def test_the_next_turn_on_a_thread_extends_the_last_one(
    tier: AgentTier, script: list[Turn]
) -> None:
    """Comms' relay of a result reads its question back; a loaded tool stays where the checkpoint says."""
    relay = await _next_turn(tier, ADA, "the work is finished: tell Ada")

    bodies = await agent_requests(tier, script, follow_ups=[relay])

    before, after = bodies[1], bodies[-1]
    assert "the work is finished" in json.dumps(after["input"])
    _assert_extends(before, after)


async def test_a_run_cut_off_and_resumed_goes_on_from_the_request_it_had() -> None:
    """A long run pauses at its time slot and resumes from its checkpoint, loaded tools included."""
    script = [load("get_weather"), load("fetch_webpages"), DONE]

    whole = await agent_requests(AgentTier.EXECUTOR, script)
    resumed = await resumed_requests(AgentTier.EXECUTOR, script, cut_after=2)

    assert len(resumed) == len(whole)
    assert [body["tools"] for body in resumed] == [body["tools"] for body in whole]
    for earlier, later in pairwise(resumed):
        _assert_extends(earlier, later)


async def test_a_run_handed_an_app_makes_its_first_call_holding_the_apps_tools() -> None:
    """Regression: a run told to use an app spent a search and an activation to reach its tools."""
    (plain, *_) = await agent_requests(AgentTier.EXECUTOR, [DONE])

    (first, *_) = await agent_requests(
        AgentTier.EXECUTOR, [DONE], opens_with=["gaia_knowledge_guide"]
    )

    # The same opening as any run's, then the activation, its notes and the tools it loaded.
    assert first["input"][: len(plain["input"])] == plain["input"]
    call, reply, loaded = first["input"][len(plain["input"]) :]
    assert json.loads(call["arguments"]) == {"integration_id": "gaia_knowledge_guide"}
    assert "## gaia_knowledge_guide: how it works" in json.dumps(reply)
    assert "fetch_webpages" in [tool["name"] for tool in loaded["tools"]]


async def test_a_spawn_is_offered_its_parents_tools_after_the_prefix_every_spawn_shares() -> None:
    (body, *_) = await agent_requests(
        AgentTier.SPAWN, [DONE], loaded=["get_weather", "fetch_webpages"]
    )

    assert not {"get_weather", "fetch_webpages"} & {tool["name"] for tool in body["tools"]}
    assert [tool["name"] for tool in body["input"][-1]["tools"]] == [
        "get_weather",
        "fetch_webpages",
    ]


async def test_a_fold_reads_the_run_back_and_the_run_goes_on_from_what_it_kept() -> None:
    """The summary call extends the run's request, and the call after it opens with the run's first one."""
    thread = [
        message
        for page in range(12)
        for message in (
            AIMessage(
                "", id=f"ai{page}", tool_calls=[{"name": "read", "args": {}, "id": f"p{page}"}]
            ),
            ToolMessage("row " * 5_000, tool_call_id=f"p{page}", id=f"page{page}"),
        )
    ]

    fresh, before, fold, after = await agent_requests(
        AgentTier.EXECUTOR,
        [load("get_weather"), DONE, "The record.", DONE],
        follow_ups=[thread],
    )

    assert "no longer fits in memory" in json.dumps(fold["input"][-1])
    # Same tools, prompt and history; only the ask is new, and nothing is callable.
    assert fold["input"][: len(before["input"])] == before["input"]
    assert fold["tools"] == before["tools"]
    assert fold["tool_choice"] == "none"
    assert "The record." in json.dumps(after["input"])
    assert after["input"][: len(fresh["input"])] == fresh["input"]
