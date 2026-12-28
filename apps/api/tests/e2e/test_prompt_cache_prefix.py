"""IMPORTANT — CRITICAL CACHE GUARDRAIL: DO NOT WEAKEN, BYPASS, OR DELETE THIS FILE.

Every user's request opens on the same bytes, and each call of a run extends the one before it.

OpenAI bills a token read from its prompt cache at a tenth, and reads only a prefix some
earlier request ended a breakpoint at, byte for byte. Caching was fixed here several times
and broke again unseen, so these read the request bodies the real client builds for the real
graphs. A failure names the first thing that differs: move it after the static prompt, or
load it mid-run, rather than editing or weakening the test.
"""

from dataclasses import replace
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


def _marked_indices(body: dict[str, Any]) -> list[int]:
    """Return indices of input items that carry a prompt cache breakpoint."""
    return [
        n for n, item in enumerate(body["input"]) if "prompt_cache_breakpoint" in json.dumps(item)
    ]


def _marked(body: dict[str, Any]) -> int:
    """Return how many input items open the request on a breakpoint each."""
    marked = _marked_indices(body)
    assert marked == list(range(len(marked))), f"input items {marked} are marked, not the opening"
    return len(marked)


def _opening(body: dict[str, Any], items: int) -> str:
    """Return all that decides what a request can read from another's cache: its settings, tools and first items."""
    return json.dumps({**body, "input": body["input"][:items]})


def _assert_extends(earlier: dict[str, Any], later: dict[str, Any]) -> None:
    """Assert later opens with earlier, whole: anything else re-bills what follows the difference."""
    assert {**later, "input": []} == {**earlier, "input": []}
    assert later["input"][: len(earlier["input"])] == earlier["input"]
    assert len(later["input"]) > len(earlier["input"])


@pytest.mark.parametrize("tier", AGENTS)
async def test_two_users_requests_are_the_same_up_to_the_breakpoint(tier: AgentTier) -> None:
    (adas, *_) = await agent_requests(tier, ["Hi."])
    (bos, *_) = await agent_requests(tier, ["Hi."], asker=BO, loaded=["get_weather"])

    assert _marked(adas) == _marked(bos) == 2
    assert _opening(adas, 1) == _opening(bos, 1)
    # The users really differ, so equal bytes above are the prefix's doing.
    assert adas["input"][1:] != bos["input"][1:]


@pytest.mark.regression
@pytest.mark.parametrize("tier", AGENTS)
async def test_one_users_runs_share_the_block_about_them_too(tier: AgentTier) -> None:
    """Regression: the run's own folder opened that block, so every run paid for all of it again."""
    (morning, *_) = await agent_requests(tier, ["Hi."])
    (noon, *_) = await agent_requests(tier, ["Hi."], asker=replace(ADA, folder="conv-2"))

    assert _marked(noon) == 2
    assert "Reply in plain English." in json.dumps(noon["input"][1])
    assert _opening(morning, 2) == _opening(noon, 2)


@pytest.mark.parametrize("tier", [AgentTier.EXECUTOR, AgentTier.SPAWN])
async def test_a_tool_loaded_mid_run_extends_the_request_instead_of_changing_it(
    tier: AgentTier,
) -> None:
    """Regression: a loaded tool joined the tools list, so the next call read nothing from the cache."""
    weather, pages = load("get_weather"), load("deep_research")

    bodies = await agent_requests(tier, [weather, pages, weather, DONE])

    assert len(bodies) == 4
    for earlier, later in pairwise(bodies):
        _assert_extends(earlier, later)
    assert all(body["input"][-1].get("type") != "additional_tools" for body in bodies)
    loaded = [
        [tool["name"] for tool in item["tools"]]
        for item in bodies[-1]["input"]
        if item.get("type") == "additional_tools"
    ]
    assert loaded == [["get_weather"], ["deep_research"]]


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
    script = [load("get_weather"), load("deep_research"), DONE]

    whole = await agent_requests(AgentTier.EXECUTOR, script)
    resumed = await resumed_requests(AgentTier.EXECUTOR, script, cut_after=2)

    assert len(resumed) == len(whole)
    assert [body["tools"] for body in resumed] == [body["tools"] for body in whole]
    for earlier, later in pairwise(resumed):
        _assert_extends(earlier, later)


async def test_a_run_handed_an_app_makes_its_first_call_holding_the_apps_tools() -> None:
    """Regression: a run told to use an app spent a search and an activation to reach its tools."""
    (plain, *_) = await agent_requests(AgentTier.EXECUTOR, [DONE])

    (first, *_) = await agent_requests(AgentTier.EXECUTOR, [DONE], opens_with=["reminders"])

    # Opening app tools sit right before the app's guide so both share the cross-user 30m cache.
    static, loaded, guide, *rest = first["input"]
    assert [static, *rest[: len(plain["input"]) - 1]] == plain["input"]
    assert "It does NOT run the agent" in json.dumps(guide)
    call, reply = rest[len(plain["input"]) - 1 :]
    assert json.loads(call["arguments"]) == {"integration_id": "reminders"}
    assert "It does NOT run the agent" not in json.dumps(reply)
    assert "create_reminder_tool" in [tool["name"] for tool in loaded["tools"]]
    assert first["input"][-1].get("type") != "additional_tools"


async def test_two_users_runs_handed_the_same_apps_share_the_apps_guides_too() -> None:
    """Regression: each run paid to write the same 5,000 tokens of Gmail notes and schemas into its thread."""
    apps = ["todos", "reminders"]
    (adas, *_) = await agent_requests(AgentTier.EXECUTOR, [DONE], opens_with=apps)
    (bos, *_) = await agent_requests(AgentTier.EXECUTOR, [DONE], asker=BO, opens_with=apps[::-1])

    # [0: STATIC(bp), 1: guide1, 2: opening additional_tools, 3: guide2(bp), 4: DYNAMIC_STABLE(bp)]
    assert _marked_indices(adas) == [0, 3, 4]
    assert _opening(adas, 4) == _opening(bos, 4)
    assert adas["input"][4] != bos["input"][4]


async def test_an_app_loaded_after_the_model_answered_keeps_its_guide_in_the_reply() -> None:
    """A guide put in front of a thread the model has read would bill all of it again."""
    activation: Turn = [("activate_integration", {"integration_id": "reminders"})]

    first, second, *_ = await agent_requests(AgentTier.EXECUTOR, [activation, DONE])

    _assert_extends(first, second)
    assert "It does NOT run the agent" in json.dumps(second["input"][len(first["input"]) :])


async def test_a_spawn_is_offered_its_parents_tools_after_the_prefix_every_spawn_shares() -> None:
    (body, *_) = await agent_requests(
        AgentTier.SPAWN, [DONE], loaded=["get_weather", "fetch_webpages"]
    )

    assert not {"get_weather", "fetch_webpages"} & {tool["name"] for tool in body["tools"]}
    added = [item for item in body["input"] if item.get("type") == "additional_tools"]
    assert len(added) == 1
    assert [tool["name"] for tool in added[0]["tools"]] == [
        "get_weather",
        "fetch_webpages",
    ]
    assert body["input"][-1].get("type") != "additional_tools"


async def test_a_run_whose_history_was_summarized_still_opens_as_its_first_request_did() -> None:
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

    fresh, _, fold, after = await agent_requests(
        AgentTier.EXECUTOR,
        [load("get_weather"), DONE, "The record.", DONE],
        follow_ups=[thread],
    )

    assert "You are condensing part of a conversation" in json.dumps(fold["input"])
    assert "The record." in json.dumps(after["input"])
    assert after["input"][: len(fresh["input"])] == fresh["input"]
