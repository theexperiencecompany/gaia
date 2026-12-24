"""The five-question learn: one model call picks calls, code drops the wrong ones and keeps what answers.

Faked seams: the model's answer (learn._decide) and the replay of each test run
(learn.replay_scout_calls). Everything between them, the checks, the lookups, the reading of
each answer and the shared-recipe rule, is the real code.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Literal
from unittest.mock import AsyncMock

from langchain_core.tools import BaseTool, StructuredTool, tool
import pytest
import time_machine

from app.agents.llm.client import StructuredCallOptions
from app.agents.prompts.scout_prompts import SCOUT_LISTING, SCOUT_PREFERENCES
from app.constants.llm import ModelUse, ReasoningLevel
from app.constants.scouts import SCOUT_LEARN_LABEL
from app.models.playbook_models import ForEachStep, PickStep, PlaybookBody, ToolStep
from app.models.scout_models import LearnQuestion
from app.services.briefing.scouts import learn
from app.services.briefing.scouts.args import CallContext
from app.services.briefing.scouts.learn import (
    LearnAnswer,
    LearnedCall,
    LearnLookup,
    learn_prompt,
    learn_scout,
    reads_own_output,
)
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools
from app.services.briefing.scouts.watch import ScoutSourceFailed
from app.services.workflow.playbook.evaluator import PlaybookUser

_NOW = datetime(2026, 12, 19, 3, 0, tzinfo=UTC)
ADA = PlaybookUser(email="ada@example.com", name="Ada Lovelace", timezone="UTC")
TWITTER = ScoutIntegration(
    integration_id="twitter", name="Twitter", account={"username": "adalove", "user_id": "991"}
)


@tool
def recent_search(query: str, start_time: str | None = None) -> str:
    """Search recent posts."""
    return query


@tool
def get_dm_events() -> str:
    """List recent direct messages."""
    return ""


@tool
def list_inboxes() -> str:
    """List the user's inboxes."""
    return ""


@tool
def list_threads(inbox_id: str, status: Literal["open", "closed"] = "open") -> str:
    """List an inbox's threads."""
    return inbox_id


@tool
def exec_read(command: str, context: str) -> str:
    """Run a read command."""
    return command + context


def _tools(*tools: BaseTool) -> ScoutTools:
    return ScoutTools(
        integration_id="twitter",
        read_only={t.name: t for t in tools},
        total=len(tools) + 1,
        fingerprint="fp-1",
    )


def _call(
    name: str,
    tool_name: str,
    args: dict[str, object],
    question: LearnQuestion = LearnQuestion.NEEDS_ME,
    each: str | None = None,
) -> LearnedCall:
    return LearnedCall.model_validate(
        {
            "question": question,
            "name": name,
            "tool": tool_name,
            "args": args,
            "each": each,
            "kind": name.replace("_", " "),
        }
    )


@dataclass
class Apps:
    """What each tool answers in a test run, by tool name; an exception is a failed call."""

    answers: dict[str, object] = field(default_factory=dict)
    fanned: dict[str, list[object]] = field(default_factory=dict)
    played: list[PlaybookBody] = field(default_factory=list)
    decided: LearnAnswer = field(
        default_factory=lambda: LearnAnswer(utility=True, lookups=[], calls=[])
    )
    prompts: list[str] = field(default_factory=list)

    async def replay(
        self,
        user: PlaybookUser,
        user_id: str,
        integration: ScoutIntegration,
        playbook: PlaybookBody,
        tools: Mapping[str, BaseTool],
    ) -> dict[str, object]:
        self.played.append(playbook)
        values: dict[str, object] = {}
        for step in _calls(playbook):
            if isinstance(step, ForEachStep):
                values[step.label] = self.fanned[step.tool]
                continue
            answer = self.answers[step.tool]
            if isinstance(answer, Exception):
                raise answer
            values[step.label] = answer
        return values


@pytest.fixture
def apps(monkeypatch: pytest.MonkeyPatch) -> Iterator[Apps]:
    found = Apps()

    async def decide(run: object, prompt: str) -> LearnAnswer:
        assert isinstance(run, learn._Run)
        found.prompts.append(prompt)
        return found.decided

    monkeypatch.setattr(learn, "_decide", decide)
    monkeypatch.setattr(learn, "replay_scout_calls", found.replay)
    monkeypatch.setattr(
        learn,
        "one_shot_lane",
        lambda use: SimpleNamespace(model="luna" if use is ModelUse.HELPER else None),
    )
    with time_machine.travel(_NOW, tick=False):
        yield found


def _calls(playbook: PlaybookBody) -> list[ToolStep | ForEachStep]:
    """Return what a scout calls: it has no model to make a choice with."""
    return [step for step in playbook.steps if not isinstance(step, PickStep)]


def _played_args(apps: Apps, tool_name: str) -> dict[str, object]:
    return next(s.args for p in apps.played for s in _calls(p) if s.tool == tool_name)


class TestTheVerdict:
    async def test_an_app_that_answers_no_question_is_a_utility_kept_for_this_user_only(
        self, apps: Apps
    ) -> None:
        learned = await learn_scout(ADA, "u1", TWITTER, _tools(recent_search))

        assert learned.signals == []
        assert learned.recipe is not None
        assert (learned.recipe.watch, learned.recipe.user_id) == (None, "u1")
        assert apps.played == []

    async def test_when_no_picked_call_answers_the_app_is_not_learned(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False, lookups=[], calls=[_call("dms", "get_dm_events", {})]
        )
        apps.answers["get_dm_events"] = ScoutSourceFailed(message="503")

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

        assert learned.recipe is None
        assert learned.problem == "no call the model picked answered"
        assert learned.dropped["dms"].startswith("failed:")


class TestTheChecks:
    async def test_a_call_that_reads_the_users_own_posts_is_dropped(self, apps: Apps) -> None:
        """Dec 18: Twitter's recipe read the founder's own timeline, which is never news to him."""
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[],
            calls=[
                _call("own_posts", "recent_search", {"query": "from:$account.handle"}),
                _call(
                    "mentions",
                    "recent_search",
                    {"query": "@$account.handle -from:$account.handle", "start_time": "$since"},
                ),
            ],
        )
        apps.answers["recent_search"] = {"data": [{"id": "t1", "text": "@adalove are you in?"}]}

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(recent_search))

        assert learned.dropped == {"own_posts": "it reads the user's own output"}
        assert learned.recipe is not None and learned.recipe.watch is not None
        assert [c.step_id for c in learned.recipe.watch.calls] == ["mentions"]
        assert [(s.external_id, s.question) for s in learned.signals] == [
            ("t1", LearnQuestion.NEEDS_ME)
        ]

    @pytest.mark.parametrize(
        ("args", "question", "own"),
        [
            ({"query": "from:$account.handle"}, LearnQuestion.CHANGED, True),
            ({"author": "$account.id"}, LearnQuestion.NEEDS_ME, True),
            ({"creator": "me"}, LearnQuestion.COMING_UP, True),
            ({"q": "is:open author:@me"}, LearnQuestion.NEEDS_ME, True),
            ({"q": "is:open author:@me status:failure"}, LearnQuestion.BROKEN, False),
            ({"query": "@$account.handle -from:$account.handle"}, LearnQuestion.NEEDS_ME, False),
            ({"q": "review-requested:@me"}, LearnQuestion.NEEDS_ME, False),
        ],
    )
    def test_own_output_is_told_apart_from_what_reaches_the_user(
        self, args: dict[str, object], question: LearnQuestion, own: bool
    ) -> None:
        assert reads_own_output(_call("c", "recent_search", args, question)) is own

    async def test_a_tool_the_app_does_not_have_is_dropped(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[],
            calls=[_call("ghost", "list_everything", {}), _call("dms", "get_dm_events", {})],
        )
        apps.answers["get_dm_events"] = [{"id": "d1", "text": "hi"}]

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

        assert "ghost" in learned.dropped
        assert [s.external_id for s in learned.signals] == ["d1"]

    async def test_a_call_whose_answer_holds_rows_it_cannot_read_is_dropped(
        self, apps: Apps
    ) -> None:
        apps.decided = LearnAnswer(
            utility=False, lookups=[], calls=[_call("dms", "get_dm_events", {})]
        )
        apps.answers["get_dm_events"] = {"events": [{"weird": 1}]}

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

        assert learned.dropped == {"dms": "its answer holds no record GAIA can read (keys: events)"}

    async def test_a_call_that_answers_empty_is_kept_and_read_by_its_keys_later(
        self, apps: Apps
    ) -> None:
        """Adspo holds nothing yet: a quiet app, never a broken one."""
        apps.decided = LearnAnswer(
            utility=False, lookups=[], calls=[_call("dms", "get_dm_events", {})]
        )
        apps.answers["get_dm_events"] = {"data": {"events": []}, "successful": True}

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

        assert learned.recipe is not None and learned.recipe.watch is not None
        [call] = learned.recipe.watch.calls
        assert (call.source, learned.signals) == (None, [])


class TestPlaceholders:
    async def test_the_test_run_fills_the_account_and_times_the_recipe_keeps(
        self, apps: Apps
    ) -> None:
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[],
            calls=[
                _call(
                    "mentions",
                    "recent_search",
                    {"query": "@$account.handle", "start_time": "$since"},
                )
            ],
        )
        apps.answers["recent_search"] = []

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(recent_search))

        assert _played_args(apps, "recent_search") == {
            "query": "@adalove",
            "start_time": "2026-12-18T03:00:00+00:00",
        }
        assert learned.recipe is not None and learned.recipe.watch is not None
        assert learned.recipe.watch.calls[0].steps[0].args == {
            "query": "@$account.handle",
            "start_time": "$since",
        }

    async def test_a_recipe_of_placeholders_only_is_shared(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[],
            calls=[_call("mentions", "recent_search", {"query": "@$account.handle"})],
        )
        apps.answers["recent_search"] = []

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(recent_search))

        assert learned.recipe is not None and learned.recipe.user_id is None

    async def test_a_recipe_that_names_the_users_handle_stays_theirs(self, apps: Apps) -> None:
        """Dec 18: a shared Twitter recipe carried another user's handle into the founder's brief."""
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[],
            calls=[_call("mentions", "recent_search", {"query": "@adalove"})],
        )
        apps.answers["recent_search"] = []

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(recent_search))

        assert learned.recipe is not None and learned.recipe.user_id == "u1"


class TestLookups:
    async def test_a_call_fans_out_over_what_its_lookup_lists(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[LearnLookup(name="inboxes", tool="list_inboxes", args={})],
            calls=[_call("threads", "list_threads", {"inbox_id": "$each.inboxId"}, each="inboxes")],
        )
        apps.answers["list_inboxes"] = {"inboxes": [{"inboxId": "i1", "name": "Sales"}]}
        apps.fanned["list_threads"] = [
            {"threads": [{"id": "th1", "subject": "Quote?"}]},
            {"threads": [{"id": "th2", "subject": "Invoice"}]},
        ]

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(list_inboxes, list_threads))

        assert learned.recipe is not None and learned.recipe.watch is not None
        [call] = learned.recipe.watch.calls
        lookup, each = call.steps
        assert lookup == ToolStep(id="inboxes", tool="list_inboxes", args={})
        assert isinstance(each, ForEachStep)
        assert (each.for_each, each.args) == (
            "$steps.inboxes.inboxes",
            {"inbox_id": "$item.inboxId"},
        )
        assert [s.title for s in learned.signals] == ["Quote?", "Invoice"]

    async def test_a_call_whose_lookup_failed_is_dropped(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[LearnLookup(name="inboxes", tool="list_inboxes", args={})],
            calls=[
                _call("threads", "list_threads", {"inbox_id": "$each.id"}, each="inboxes"),
                _call("dms", "get_dm_events", {}),
            ],
        )
        apps.answers["list_inboxes"] = ScoutSourceFailed(message="500")
        apps.answers["get_dm_events"] = [{"id": "d1", "text": "hi"}]

        learned = await learn_scout(
            ADA, "u1", TWITTER, _tools(list_inboxes, list_threads, get_dm_events)
        )

        assert learned.dropped["threads"] == "its lookup 'inboxes' did not run"
        assert learned.dropped["inboxes"].startswith("lookup failed")
        assert [s.external_id for s in learned.signals] == ["d1"]


class TestThePrompt:
    def test_tools_show_their_arguments_and_allowed_values_and_the_account_its_keys(
        self, apps: Apps
    ) -> None:
        prompt = learn_prompt(TWITTER, {"list_threads": list_threads}, None, [])

        assert "- list_threads: List an inbox's threads." in prompt
        assert "inbox_id" in prompt and "open" in prompt and "closed" in prompt
        assert "$account.handle: adalove" in prompt
        assert "$account.handle, $account.id, $account.user_id, $account.username" in prompt

    def test_the_prompt_names_the_model_the_learn_runs_on(self, apps: Apps) -> None:
        prompt = learn_prompt(TWITTER, {"get_dm_events": get_dm_events}, None, [])

        assert 'asks for is "luna"' in prompt

    def test_a_section_the_app_lacks_leaves_nothing_behind(self, apps: Apps) -> None:
        tools = {"exec_read": exec_read}
        bare = learn_prompt(TWITTER, tools, None, [])
        full = learn_prompt(TWITTER, tools, "tools: list them", ["only DMs"])
        listing = SCOUT_LISTING.format(tool="exec_read", listing="tools: list them")
        preferences = SCOUT_PREFERENCES.format(preferences="- only DMs")

        assert full.replace(listing, "").replace(preferences, "") == bare

    def test_a_tool_with_no_description_shows_its_name_alone(self) -> None:
        nameless = StructuredTool.from_function(
            func=lambda: "", name="ping", description="", args_schema=None
        )

        assert learn.tool_card(nameless).splitlines()[0] == "- ping: "

    def test_the_users_own_wishes_for_the_app_reach_the_learn(self, apps: Apps) -> None:
        prompt = learn_prompt(TWITTER, {"get_dm_events": get_dm_events}, None, ["only DMs"])

        assert "- only DMs" in prompt

    async def test_a_command_style_server_is_learned_from_its_own_listing(self, apps: Apps) -> None:
        """PostHog's exec-read runs every read as a command and also requires a context note (Dec 19 live)."""
        apps.answers["exec_read"] = "inbox-reports-list: list inbox reports"
        posthog = ScoutIntegration(integration_id="posthog", name="PostHog")

        await learn_scout(ADA, "u1", posthog, _tools(exec_read))

        assert _played_args(apps, "exec_read") == {
            "command": "tools",
            "context": "list what GAIA can read for the user's daily brief",
        }
        assert "inbox-reports-list: list inbox reports" in apps.prompts[0]
        assert [s.label for p in apps.played for s in _calls(p) if s.tool == "exec_read"] == [
            "listing"
        ]


async def test_a_call_with_a_blank_kind_is_named_by_the_call_and_kept(apps: Apps) -> None:
    """Dec 19 live learn: Resend's model wrote kind "" and the whole app failed to learn."""
    blank = _call("bounces", "get_dm_events", {}).model_copy(update={"kind": " "})
    apps.decided = LearnAnswer(utility=False, lookups=[], calls=[blank])
    apps.answers["get_dm_events"] = []

    learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

    assert learned.recipe is not None and learned.recipe.watch is not None
    assert learned.recipe.watch.calls[0].kind == "bounces"


async def test_a_blank_kind_reads_the_calls_name_as_words(apps: Apps) -> None:
    blank = _call("open_bounces", "get_dm_events", {}).model_copy(update={"kind": ""})
    apps.decided = LearnAnswer(utility=False, lookups=[], calls=[blank])
    apps.answers["get_dm_events"] = []

    learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

    assert learned.recipe is not None and learned.recipe.watch is not None
    assert learned.recipe.watch.calls[0].kind == "open bounces"


async def test_a_second_call_by_the_same_name_is_dropped(apps: Apps) -> None:
    apps.decided = LearnAnswer(
        utility=False,
        lookups=[],
        calls=[_call("dms", "get_dm_events", {}), _call("dms", "recent_search", {"query": "x"})],
    )
    apps.answers["get_dm_events"] = [{"id": "d1", "text": "hi"}]

    learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events, recent_search))

    assert learned.dropped == {"dms": "no such tool, or a name that is not a short lowercase word"}
    assert learned.recipe is not None and learned.recipe.watch is not None
    assert [c.steps[-1].tool for c in learned.recipe.watch.calls] == ["get_dm_events"]


@pytest.mark.parametrize("returned_by", ["lookup", "call"])
async def test_a_recipe_naming_an_id_a_test_run_returned_is_the_learners_alone(
    apps: Apps, returned_by: str
) -> None:
    """An id only this user's run returned (their inbox) must never reach another user's recipe."""
    apps.decided = LearnAnswer(
        utility=False,
        lookups=[LearnLookup(name="inboxes", tool="list_inboxes", args={})],
        calls=[
            _call("threads", "list_threads", {"inbox_id": "$each.inboxId"}, each="inboxes"),
            _call("dms", "get_dm_events", {}),
            _call("sales", "recent_search", {"query": "sales"}),
        ],
    )
    inbox = {"inboxId": "sales", "name": "Sales"}
    apps.answers["list_inboxes"] = {"inboxes": [inbox if returned_by == "lookup" else {}]}
    apps.fanned["list_threads"] = [{"threads": [{"id": "th1", "subject": "Quote?"}]}]
    apps.answers["get_dm_events"] = [
        {"id": "d1", "text": "hi", **({"inbox_id": "sales"} if returned_by == "call" else {})}
    ]
    apps.answers["recent_search"] = [{"id": "r1", "text": "deal"}]

    learned = await learn_scout(
        ADA, "u1", TWITTER, _tools(list_inboxes, list_threads, get_dm_events, recent_search)
    )

    assert learned.recipe is not None and learned.recipe.user_id == "u1"


async def test_a_dropped_call_says_what_the_app_answered(apps: Apps) -> None:
    apps.decided = LearnAnswer(utility=False, lookups=[], calls=[_call("dms", "get_dm_events", {})])
    apps.answers["get_dm_events"] = ScoutSourceFailed(message="stopped", why="401 invalid token")

    learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

    assert learned.dropped == {"dms": "failed: stopped: 401 invalid token"}


async def test_a_utility_answer_that_still_picks_calls_is_learned_by_its_calls(apps: Apps) -> None:
    """Dec 19 live: Manufact came back utility at low effort although its own servers answer."""
    apps.decided = LearnAnswer(utility=True, lookups=[], calls=[_call("dms", "get_dm_events", {})])
    apps.answers["get_dm_events"] = [{"id": "d1", "text": "hi"}]

    learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

    assert learned.recipe is not None and learned.recipe.watch is not None
    assert [s.external_id for s in learned.signals] == ["d1"]


async def test_a_command_named_as_a_tool_runs_through_the_servers_one_command_tool(
    apps: Apps,
) -> None:
    """Dec 19 live: PostHog's learn named alerts-list as a tool; only exec-read exists."""
    apps.answers["exec_read"] = (
        '{"results": [{"id": "a1", "name": "Signups dropped", "state": "firing"}]}'
    )
    apps.decided = LearnAnswer(
        utility=False,
        lookups=[],
        calls=[_call("alerts", "alert-list", {"limit": 5}, LearnQuestion.BROKEN)],
    )
    posthog = ScoutIntegration(integration_id="posthog", name="PostHog")

    learned = await learn_scout(ADA, "u1", posthog, _tools(exec_read))

    assert learned.recipe is not None and learned.recipe.watch is not None
    assert learned.recipe.watch.calls[0].steps[0].args == {
        "command": 'call --json alert-list {"limit": 5}',
        "context": "alerts",
    }
    assert [s.title for s in learned.signals] == ["Signups dropped"]


async def test_a_fanned_out_call_runs_over_the_list_that_holds_the_field_it_reads(
    apps: Apps,
) -> None:
    """Dec 19 live: Manufact groups servers by organization; the longest list held no serverId."""
    apps.decided = LearnAnswer(
        utility=False,
        lookups=[LearnLookup(name="servers", tool="list_inboxes", args={})],
        calls=[_call("threads", "list_threads", {"inbox_id": "$each.serverId"}, each="servers")],
    )
    apps.answers["list_inboxes"] = {
        "organizations": [
            {"id": "o1", "servers": [{"serverId": "s1"}]},
            {"id": "o2", "servers": []},
            {"id": "o3", "servers": []},
        ]
    }
    apps.fanned["list_threads"] = [{"threads": [{"id": "i1", "title": "Error rate up"}]}]

    learned = await learn_scout(ADA, "u1", TWITTER, _tools(list_inboxes, list_threads))

    assert learned.recipe is not None and learned.recipe.watch is not None
    each = learned.recipe.watch.calls[0].steps[1]
    assert isinstance(each, ForEachStep)
    assert each.for_each == "$steps.servers.organizations.0.servers"


async def test_a_lookup_whose_records_lack_the_field_named_still_runs_over_its_list(
    apps: Apps,
) -> None:
    """Dec 19 live: Manicule's learn read $each.brandId where the brands list said id."""
    apps.decided = LearnAnswer(
        utility=False,
        lookups=[LearnLookup(name="brands", tool="list_inboxes", args={})],
        calls=[_call("threads", "list_threads", {"inbox_id": "$each.brandId"}, each="brands")],
    )
    apps.answers["list_inboxes"] = {"brands": [{"id": "b1", "name": "GAIA"}]}
    apps.fanned["list_threads"] = [[]]

    learned = await learn_scout(ADA, "u1", TWITTER, _tools(list_inboxes, list_threads))

    assert "brands" not in learned.dropped
    assert learned.recipe is not None and learned.recipe.watch is not None


def test_the_same_tools_in_any_order_give_the_same_prompt(apps: Apps) -> None:
    """Dec 19 live: verdicts varied run to run; an MCP may list its tools in any order."""
    forward = {"get_dm_events": get_dm_events, "recent_search": recent_search}
    backward = {"recent_search": recent_search, "get_dm_events": get_dm_events}

    assert learn_prompt(TWITTER, forward, None, []) == learn_prompt(TWITTER, backward, None, [])


class TestWhatTheLearnIsShown:
    def test_a_tool_card_names_the_tool_then_indents_each_argument(self) -> None:
        card = learn.tool_card(list_threads).splitlines()

        assert card[0] == "- list_threads: List an inbox's threads."
        assert all(line.startswith("    ") for line in card[1:])
        assert any("inbox_id" in line for line in card[1:]) and len(card) >= 3

    def test_the_prompt_names_the_app_its_limits_the_model_and_every_card_in_order(
        self, apps: Apps
    ) -> None:
        prompt = learn_prompt(
            TWITTER, {"recent_search": recent_search, "get_dm_events": get_dm_events}, None, []
        )

        cards = learn.tool_card(get_dm_events) + "\n" + learn.tool_card(recent_search)
        assert cards in prompt
        assert "reads the user's Twitter account" in prompt
        assert "At most 8\n  calls in all" in prompt
        assert "at most 3 lookups" in prompt and "each of the first 5 records" in prompt
        assert 'Any model name an\n  argument asks for is "luna".' in prompt
        assert "$account.handle: adalove\n- $account.id: 991" in prompt
        assert "THE COMMANDS" not in prompt and "WHAT THE USER ASKED" not in prompt

    def test_a_command_listing_and_the_users_wishes_are_shown_only_when_there_are_any(
        self, apps: Apps
    ) -> None:
        with_listing = learn_prompt(
            TWITTER, {"exec_read": exec_read}, "alerts-list", ["only DMs", "hide deploys"]
        )
        no_command = learn_prompt(TWITTER, {"get_dm_events": get_dm_events}, "alerts-list", [])

        assert "THE COMMANDS exec_read RUNS" in with_listing and "alerts-list" in with_listing
        assert "- only DMs\n- hide deploys" in with_listing
        assert "THE COMMANDS" not in no_command

    def test_a_model_the_lane_cannot_name_is_called_unknown(
        self, apps: Apps, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(learn, "one_shot_lane", lambda _use: SimpleNamespace(model=None))

        assert 'is "unknown".' in learn_prompt(TWITTER, {"get_dm_events": get_dm_events}, None, [])

    @pytest.mark.parametrize(
        ("answer", "said"),
        [
            ({"events": [], "next": None}, "keys: events, next"),
            ([{"id": 1, "weird": 2}], "a list of objects with keys: id, weird"),
            ([1, 2], "a list"),
            ([], "a list"),
            ("oops", "a str"),
        ],
    )
    def test_an_unreadable_answer_is_named_by_its_shape(self, answer: object, said: str) -> None:
        assert learn._shape(answer) == said


class TestWhatTheLearnRuns:
    async def test_the_test_runs_run_as_the_user_on_the_apps_read_only_tools(
        self, apps: Apps, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        apps.decided = LearnAnswer(
            utility=False, lookups=[], calls=[_call("dms", "get_dm_events", {})]
        )
        apps.answers["get_dm_events"] = []
        seen: list[tuple[object, ...]] = []
        replay = apps.replay

        async def recording(
            user: PlaybookUser,
            user_id: str,
            integration: ScoutIntegration,
            playbook: PlaybookBody,
            tools: Mapping[str, BaseTool],
        ) -> dict[str, object]:
            seen.append((user, user_id, integration, dict(tools)))
            return await replay(user, user_id, integration, playbook, tools)

        monkeypatch.setattr(learn, "replay_scout_calls", recording)

        await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events), ["only DMs"])

        assert seen == [(ADA, "u1", TWITTER, {"get_dm_events": get_dm_events})]
        assert "- only DMs" in apps.prompts[0]

    async def test_a_lookup_runs_with_its_args_and_a_fanned_out_call_keeps_its_name(
        self, apps: Apps
    ) -> None:
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[LearnLookup(name="inboxes", tool="list_inboxes", args={"limit": 3})],
            calls=[_call("my_threads", "list_threads", {"inbox_id": "$each.id"}, each="inboxes")],
        )
        apps.answers["list_inboxes"] = {"inboxes": [{"id": "i1"}]}
        apps.fanned["list_threads"] = [[]]

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(list_inboxes, list_threads))

        assert _played_args(apps, "list_inboxes") == {"limit": 3}
        assert learned.recipe is not None and learned.recipe.watch is not None
        [call] = learned.recipe.watch.calls
        assert [step.label for step in call.steps] == ["inboxes", "my_threads"]
        assert call.kind == "my threads"

    async def test_a_lookup_that_lists_nothing_says_so(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[LearnLookup(name="inboxes", tool="list_inboxes", args={})],
            calls=[_call("dms", "get_dm_events", {})],
        )
        apps.answers["list_inboxes"] = {"inboxes": []}
        apps.answers["get_dm_events"] = []

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(list_inboxes, get_dm_events))

        assert learned.dropped == {"inboxes": "the lookup listed nothing to run over"}

    async def test_a_call_whose_sample_reads_keeps_the_mapping_it_read_by(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False, lookups=[], calls=[_call("dms", "get_dm_events", {})]
        )
        apps.answers["get_dm_events"] = [{"id": "d1", "text": "hi"}]

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

        assert learned.recipe is not None and learned.recipe.watch is not None
        source = learned.recipe.watch.calls[0].source
        assert source is not None and (source.fields.external_id, source.fields.title) == (
            "id",
            "text",
        )

    @pytest.mark.parametrize(
        ("lookups", "call", "dropped"),
        [
            ([], _call("ghost", "no_such_tool", {}), "ghost"),
            ([], _call("Bad Name", "get_dm_events", {}), "Bad Name"),
            (
                [LearnLookup(name="dms", tool="get_dm_events", args={})],
                _call("dms", "get_dm_events", {}),
                "dms",
            ),
            (
                [LearnLookup(name="Bad Name", tool="get_dm_events", args={})],
                _call("ok", "get_dm_events", {}),
                "Bad Name",
            ),
            (
                [LearnLookup(name="gone", tool="nope", args={})],
                _call("ok", "get_dm_events", {}),
                "gone",
            ),
        ],
        ids=[
            "unknown-tool",
            "bad-name",
            "name-taken-by-a-lookup",
            "bad-lookup-name",
            "unknown-lookup-tool",
        ],
    )
    async def test_what_cannot_run_is_dropped_and_said(
        self, apps: Apps, lookups: list[LearnLookup], call: LearnedCall, dropped: str
    ) -> None:
        apps.decided = LearnAnswer(utility=False, lookups=lookups, calls=[call])
        apps.answers["get_dm_events"] = []

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

        assert (
            learned.dropped[dropped] == "no such tool, or a name that is not a short lowercase word"
        )

    async def test_a_utility_says_what_it_dropped(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(utility=True, lookups=[], calls=[_call("ghost", "nope", {})])

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

        assert (learned.signals, learned.dropped) == (
            [],
            {"ghost": "no such tool, or a name that is not a short lowercase word"},
        )

    async def test_a_learn_whose_calls_all_fail_reads_nothing(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False, lookups=[], calls=[_call("dms", "get_dm_events", {})]
        )
        apps.answers["get_dm_events"] = ScoutSourceFailed(message="503")

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(get_dm_events))

        assert learned.signals == []

    async def test_an_id_a_lookup_returned_keeps_the_recipe_the_users_own(self, apps: Apps) -> None:
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[LearnLookup(name="inboxes", tool="list_inboxes", args={})],
            calls=[_call("threads", "list_threads", {"inbox_id": "inb-77a9b2c1"})],
        )
        apps.answers["list_inboxes"] = {"inboxes": [{"id": "inb-77a9b2c1"}]}
        apps.answers["list_threads"] = []

        learned = await learn_scout(ADA, "u1", TWITTER, _tools(list_inboxes, list_threads))

        assert learned.recipe is not None and learned.recipe.user_id == "u1"

    async def test_a_lookup_named_as_a_command_runs_through_the_command_tool(
        self, apps: Apps
    ) -> None:
        apps.answers["exec_read"] = '{"results": [{"id": "p1", "name": "Signups"}]}'
        apps.decided = LearnAnswer(
            utility=False,
            lookups=[LearnLookup(name="projects", tool="project-list", args={"limit": 2})],
            calls=[_call("alerts", "alert-list", {"project": "$each.id"}, each="projects")],
        )
        apps.fanned["exec_read"] = [[]]
        posthog = ScoutIntegration(integration_id="posthog", name="PostHog")

        learned = await learn_scout(ADA, "u1", posthog, _tools(exec_read))

        assert learned.recipe is not None and learned.recipe.watch is not None
        lookup = learned.recipe.watch.calls[0].steps[0]
        assert (lookup.tool, lookup.args) == (
            "exec_read",
            {"command": 'call --json project-list {"limit": 2}', "context": "projects"},
        )


def test_each_field_a_fanned_out_call_reads_is_named_by_its_first_part() -> None:
    calls = [
        _call("a", "list_threads", {"x": "$each.org.id", "y": "$each.slug"}, each="orgs"),
        _call("b", "list_threads", {"x": "$each.other"}, each="teams"),
    ]

    assert learn._each_fields("orgs", calls) == frozenset({"org", "slug"})


def test_the_fields_of_every_call_over_one_lookup_are_gathered() -> None:
    calls = [
        _call("a", "list_threads", {"x": "$each.id"}, each="orgs"),
        _call("b", "list_threads", {"x": "$each.slug"}, each="orgs"),
    ]

    assert learn._each_fields("orgs", calls) == frozenset({"id", "slug"})


def test_own_output_is_read_only_from_a_text_arg() -> None:
    assert reads_own_output(_call("c", "recent_search", {"from": 7})) is False
    assert reads_own_output(_call("c", "recent_search", {"limit": 5, "from": "me"})) is True
    assert reads_own_output(_call("c", "list_issues", {"assignee": "$account.id"})) is False
    assert reads_own_output(_call("c", "recent_search", {"note": "by:me"})) is False


async def test_the_learn_is_one_light_helper_call_metered_to_the_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = AsyncMock(return_value=LearnAnswer(utility=True, lookups=[], calls=[]))
    monkeypatch.setattr(learn, "ainvoke_structured", asked)
    monkeypatch.setattr(learn, "metered_config", lambda user_id: {"metered": user_id})
    run = learn._Run(ADA, "u1", TWITTER, {}, CallContext({}, _NOW))

    await learn._decide(run, "the prompt")

    asked.assert_awaited_once_with(
        LearnAnswer,
        "the prompt",
        label=SCOUT_LEARN_LABEL,
        config={"metered": "u1"},
        options=StructuredCallOptions(use=ModelUse.HELPER, reasoning=ReasoningLevel.LIGHT),
    )
