"""A replay runs each call on its own: one call that fails costs only its records, never the app's."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from langchain_core.tools import BaseTool
import pytest

from app.constants.scouts import SCOUT_SIGNAL_CEILING
from app.models.playbook_models import ForEachStep, PickStep, PlaybookBody, ToolStep
from app.models.scout_models import (
    LearnQuestion,
    RecipeCall,
    ScoutWatch,
    SignalFields,
    SignalSource,
)
from app.services.briefing.scouts import watch as watch_module
from app.services.briefing.scouts.args import CallContext
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.briefing.scouts.watch import FrozenWatch, ScoutSourceFailed, watch
from app.services.workflow.playbook.evaluator import PlaybookUser

ADA = PlaybookUser(email="ada@example.com", name="Ada", timezone="UTC")
RESEND = ScoutIntegration(integration_id="resend", name="Resend", account={"username": "ada"})
_NOW = datetime(2026, 12, 19, 3, 0, tzinfo=UTC)


def _call(name: str, question: LearnQuestion, *steps: ToolStep | ForEachStep) -> RecipeCall:
    return RecipeCall(
        question=question, kind=name, steps=list(steps) or [ToolStep(id=name, tool=name)]
    )


def _frozen(*calls: RecipeCall) -> FrozenWatch:
    return FrozenWatch(RESEND, ScoutWatch(calls=list(calls)), CallContext(RESEND.account, _NOW))


@dataclass
class Replays:
    by_tool: dict[str, object] = field(default_factory=dict)
    played: list[PlaybookBody] = field(default_factory=list)
    seen: list[tuple[object, ...]] = field(default_factory=list)


@pytest.fixture
def replays(monkeypatch: pytest.MonkeyPatch) -> Replays:
    found = Replays()

    async def replay(
        _user: PlaybookUser,
        _uid: str,
        _integration: ScoutIntegration,
        playbook: PlaybookBody,
        _tools: Mapping[str, BaseTool],
    ) -> dict[str, object]:
        found.played.append(playbook)
        found.seen.append((_user, _uid, _integration, dict(_tools)))
        step = playbook.steps[-1]
        assert not isinstance(step, PickStep)
        answer = found.by_tool[step.tool]
        if isinstance(answer, Exception):
            raise answer
        return {step.label: answer}

    monkeypatch.setattr(watch_module, "replay_scout_calls", replay)
    return found


async def test_one_failing_call_costs_only_its_own_records(replays: Replays) -> None:
    """Dec 11-15: one failed call named the whole app unread."""
    replays.by_tool["bounces"] = ScoutSourceFailed(message="503")
    replays.by_tool["received"] = "ID: em_1\nSubject: Invoice question\nStatus: unread"

    watched = await watch(
        ADA,
        "u1",
        _frozen(_call("bounces", LearnQuestion.BROKEN), _call("received", LearnQuestion.NEEDS_ME)),
        {},
    )

    assert [(s.external_id, s.question) for s in watched.signals] == [
        ("em_1", LearnQuestion.NEEDS_ME)
    ]
    assert watched.complete is False


async def test_when_every_call_fails_the_replay_fails(replays: Replays) -> None:
    replays.by_tool["bounces"] = ScoutSourceFailed(message="503")

    with pytest.raises(ScoutSourceFailed):
        await watch(ADA, "u1", _frozen(_call("bounces", LearnQuestion.BROKEN)), {})


async def test_the_account_fills_before_the_runner_sees_the_call(replays: Replays) -> None:
    replays.by_tool["search"] = []
    call = _call(
        "search",
        LearnQuestion.NEEDS_ME,
        ToolStep(id="search", tool="search", args={"q": "to:$account.handle"}),
    )

    await watch(ADA, "u1", _frozen(call), {})

    [played] = replays.played
    assert played.steps[0].to_document()["args"] == {"q": "to:ada"}


async def test_a_fanned_out_calls_records_are_read_from_every_element(
    replays: Replays,
) -> None:
    call = _call(
        "threads",
        LearnQuestion.NEEDS_ME,
        ToolStep(id="inboxes", tool="list_inboxes"),
        ForEachStep(id="threads", tool="list_threads", for_each="$steps.inboxes", max_items=5),
    )
    replays.by_tool["list_threads"] = [
        {"threads": [{"id": "a", "subject": "One"}]},
        {"threads": [{"id": "b", "subject": "Two"}]},
    ]

    watched = await watch(ADA, "u1", _frozen(call), {})

    assert [s.title for s in watched.signals] == ["One", "Two"]


def _mapped(name: str, *, limit: int | None = None) -> RecipeCall:
    args: dict[str, object] = {} if limit is None else {"limit": limit}
    return RecipeCall(
        question=LearnQuestion.NEEDS_ME,
        kind=name,
        steps=[ToolStep(id=name, tool=name, args=args)],
        source=SignalSource(
            step_id=name, kind=name, fields=SignalFields(external_id="id", title="title")
        ),
    )


async def test_each_call_replays_as_the_user_on_the_apps_tools(replays: Replays) -> None:
    replays.by_tool["issues"] = []
    tools: dict[str, BaseTool] = {}

    await watch(ADA, "u1", _frozen(_mapped("issues")), tools)

    assert replays.seen == [(ADA, "u1", RESEND, {})]


async def test_a_clean_read_under_its_page_size_is_complete(replays: Replays) -> None:
    replays.by_tool["issues"] = [{"id": "1", "title": "One"}]

    watched = await watch(ADA, "u1", _frozen(_mapped("issues", limit=5)), {})

    assert watched.complete is True


async def test_a_full_page_or_a_failed_call_is_never_complete(replays: Replays) -> None:
    replays.by_tool["issues"] = [{"id": "1", "title": "One"}]
    replays.by_tool["bounces"] = ScoutSourceFailed(message="503")

    full = await watch(ADA, "u1", _frozen(_mapped("issues", limit=1)), {})
    failed = await watch(ADA, "u1", _frozen(_mapped("issues"), _mapped("bounces")), {})

    assert (full.complete, failed.complete) == (False, False)


async def test_calls_that_together_fill_the_ceiling_are_never_complete(replays: Replays) -> None:
    half = SCOUT_SIGNAL_CEILING // 2
    replays.by_tool["issues"] = [{"id": f"i{n}", "title": f"Issue {n}"} for n in range(half)]
    replays.by_tool["bugs"] = [
        {"id": f"b{n}", "title": f"Bug {n}"} for n in range(SCOUT_SIGNAL_CEILING - half)
    ]
    limit = SCOUT_SIGNAL_CEILING + 1

    watched = await watch(
        ADA, "u1", _frozen(_mapped("issues", limit=limit), _mapped("bugs", limit=limit)), {}
    )

    assert (len(watched.signals), watched.complete) == (SCOUT_SIGNAL_CEILING, False)


async def test_a_read_that_fills_the_ceiling_is_never_complete(replays: Replays) -> None:
    replays.by_tool["issues"] = [
        {"id": str(n), "title": f"Issue {n}"} for n in range(SCOUT_SIGNAL_CEILING)
    ]

    watched = await watch(ADA, "u1", _frozen(_mapped("issues")), {})

    assert (len(watched.signals), watched.complete) == (SCOUT_SIGNAL_CEILING, False)
