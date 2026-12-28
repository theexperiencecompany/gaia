"""IMPORTANT — CRITICAL COST GUARDRAIL: DO NOT WEAKEN, BYPASS, OR DELETE THIS FILE.

What GAIA's everyday work costs to read, priced from the requests the real graphs send.

Every job runs on a scripted model, so a price moves only when our own code changes what is
sent: a cache that stopped matching, a longer prompt, a bigger result, one more step. Over the
tag, fix the regression in production code — never loosen SLACK, hardcode higher tags, or
skip this test to get CI green. Under it, lower the tag in harness-budgets.txt so the saving
cannot slip away unseen.
"""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
import json
from typing import Any, NamedTuple

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
import pytest

from app.agents.context.tiers import AgentTier
from app.constants.llm import COMMS_MODEL_NAME, OPENAI_AGENT_MODEL_NAME
from tests._harness.context_chain import FIXED_NOW, seed_only
from tests._harness.prompt_cache import PromptCache
from tests.e2e._harness.agent_requests import ADA, BO, DONE, Asker, agent_requests, load
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.harness_budgets import harness_budget

pytestmark = pytest.mark.e2e

Bodies = list[dict[str, Any]]

#: Someone GAIA has known for a while: as much standing text as a regular user's runs carry.
REGULAR = replace(
    ADA,
    knows=replace(
        ADA.knows,
        core_memory="- Runs a bakery in Pune.\n" * 40,
        skills="## Available skills\n" + "- inbox-triage: sort what came in overnight\n" * 80,
        global_instructions="Reply in plain English and never book before ten.\n" * 60,
    ),
)
_HANDOFF = call("call_executor", {"task": "check the inbox", "ack": "Checking your inbox."})["args"]


async def _next(asker: Asker, tier: AgentTier, words: str) -> list[AnyMessage]:
    later = FIXED_NOW + timedelta(minutes=9)
    return await seed_only(tier, user=asker.user, sources=asker.knows, query=words, now=later)


async def _quick_reply() -> Bodies:
    return await agent_requests(AgentTier.COMMS, ["Sure."], asker=REGULAR)


async def _handed_off() -> Bodies:
    relay = await _next(REGULAR, AgentTier.COMMS, "the work is finished: tell Ada")
    script = [[("call_executor", _HANDOFF)], "Done."]
    return await agent_requests(AgentTier.COMMS, script, asker=REGULAR, follow_ups=[relay])


async def _lookup() -> Bodies:
    script = [load("get_weather"), load("deep_research"), DONE]
    return await agent_requests(AgentTier.EXECUTOR, script, asker=REGULAR)


async def _twelve_pages() -> Bodies:
    pages: list[AnyMessage] = []
    for page in range(12):
        read = {"name": "read", "args": {}, "id": f"p{page}"}
        pages += [
            AIMessage("", id=f"ai{page}", tool_calls=[read]),
            ToolMessage("row " * 5_000, tool_call_id=f"p{page}", id=f"page{page}"),
        ]
    script = [load("get_weather"), DONE, "The record.", DONE]
    return await agent_requests(AgentTier.EXECUTOR, script, asker=REGULAR, follow_ups=[pages])


async def _two_runs() -> Bodies:
    script = [load("get_weather"), DONE]
    morning = await agent_requests(AgentTier.EXECUTOR, script, asker=REGULAR)
    noon = await agent_requests(AgentTier.EXECUTOR, script, asker=replace(REGULAR, folder="conv-2"))
    return [*morning, *noon]


class Job(NamedTuple):
    """A piece of everyday work: who does it, how it runs, and its price in millionths of a dollar."""

    tier: AgentTier
    run: Callable[[], Awaitable[Bodies]]
    tag: int


JOBS = {
    "a quick chat reply": Job(
        AgentTier.COMMS, _quick_reply, harness_budget("price_microusd.quick_chat_reply")
    ),
    "a request handed off and reported": Job(
        AgentTier.COMMS,
        _handed_off,
        harness_budget("price_microusd.request_handed_off_and_reported"),
    ),
    "a lookup with two tools loaded": Job(
        AgentTier.EXECUTOR,
        _lookup,
        harness_budget("price_microusd.lookup_with_two_tools_loaded"),
    ),
    "two runs for one person": Job(
        AgentTier.EXECUTOR, _two_runs, harness_budget("price_microusd.two_runs_for_one_person")
    ),
    "a long run that is summarized": Job(
        AgentTier.EXECUTOR,
        _twelve_pages,
        harness_budget("price_microusd.long_run_summarized"),
    ),
}
#: How far a price may move before its tag has to.
SLACK = 0.03


async def _price(job: Job, mistake: Callable[[Bodies], Bodies] = list) -> float:
    """Return a job's price once someone else's run has warmed what every user shares."""
    model = COMMS_MODEL_NAME if job.tier is AgentTier.COMMS else OPENAI_AGENT_MODEL_NAME
    cache = PromptCache()
    warm = await agent_requests(job.tier, [DONE], asker=BO)
    cache.price(mistake(warm), model)
    return cache.price(mistake(await job.run()), model)


@pytest.mark.parametrize("name", JOBS)
async def test_everyday_work_costs_what_its_tag_says(name: str) -> None:
    job = JOBS[name]
    price = await _price(job)
    assert price == pytest.approx(job.tag, rel=SLACK), f"{name} costs {price:.0f}, not {job.tag}"


def _clock_in_the_prompt(bodies: Bodies) -> Bodies:
    """Put a time in the static prompt, so no request can read another's."""
    return [
        {**body, "input": [{"role": "system", "content": f"now {id(body)}"}, *body["input"]]}
        for body in bodies
    ]


def _loaded_tools_up_front(bodies: Bodies) -> Bodies:
    """Put a tool loaded mid-run in the tools list, which opens the request."""
    moved = []
    for body in bodies:
        late = [i for i in body["input"] if i.get("type") == "additional_tools"]
        kept = [i for i in body["input"] if i.get("type") != "additional_tools"]
        tools = [*body["tools"], *(tool for item in late for tool in item["tools"])]
        moved.append({**body, "tools": tools, "input": kept})
    return moved


def _huge_result(bodies: Bodies) -> Bodies:
    """Let a tool result reach the model whole."""
    result = {"type": "function_call_output", "call_id": "x", "output": "row " * 5_000}
    return [*bodies[:-1], {**bodies[-1], "input": [*bodies[-1]["input"], result]}]


def _one_more_step(bodies: Bodies) -> Bodies:
    """Ask the model once more than the run needs."""
    result = {"type": "function_call_output", "call_id": "x", "output": "ok"}
    return [*bodies, {**bodies[-1], "input": [*bodies[-1]["input"], result]}]


@pytest.mark.parametrize(
    "mistake", [_clock_in_the_prompt, _loaded_tools_up_front, _huge_result, _one_more_step]
)
async def test_mistakes_that_shipped_before_would_break_a_tag(
    mistake: Callable[[Bodies], Bodies],
) -> None:
    job = JOBS["a lookup with two tools loaded"]
    assert await _price(job, mistake) > job.tag * (1 + SLACK)


async def test_the_priced_requests_are_the_ones_a_regular_user_sends() -> None:
    (body,) = await _quick_reply()
    assert "never book before ten" in json.dumps(body["input"])


def test_a_block_kept_for_12_hours_is_billed_without_the_prefix_read_before_it() -> None:
    def item(text: str, ttl: str) -> dict[str, object]:
        block = {"type": "input_text", "text": text, "prompt_cache_breakpoint": {"ttl": ttl}}
        return {"role": "system", "content": [block]}

    shared, person = item("rule " * 800, "30m"), item("fact " * 400, "12h")
    cache = PromptCache()
    cache.bill({"model": COMMS_MODEL_NAME, "input": [shared]})

    billed = cache.bill({"model": COMMS_MODEL_NAME, "input": [shared, person]})

    assert billed.cached_tokens > 900
    assert billed.cache_write_12h_tokens == pytest.approx(billed.cache_write_tokens, abs=1)
