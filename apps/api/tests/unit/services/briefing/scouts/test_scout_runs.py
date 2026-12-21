"""Which scouts replay, relearn, wait out a backoff or are skipped, and that none of it fails the brief.

Faked seams: the plan, the connected integrations, each integration's tools, the learn
run, the replay and the scout store. Assertions are on what each scout contributed and
what was stored.
"""

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import fakeredis.aioredis
from langchain_core.tools import BaseTool, tool
from prometheus_client import REGISTRY
import pytest
from tests.factories import make_user_id, stable_object_id
from tests.helpers import captured_wide_event
import time_machine

from app.constants.integrations import IntegrationStatus, ReadIssue
from app.constants.scouts import (
    SCOUT_DAILY_COST_CEILING_USD,
    SCOUT_RELEARN_BACKOFF,
    SCOUT_REPLAY_FAILURES_BEFORE_RELEARN,
    SCOUT_SPEND_MICROS_PER_USD,
    SCOUTS_REFRESHED_KEY,
    SCOUTS_REFRESHED_TTL,
)
from app.constants.user_activity import ActivityStatus
from app.db.redis import redis_cache
from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.models.payment_models import PlanType
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import (
    RememberedSignal,
    ScoutCriteria,
    ScoutDocument,
    ScoutOutcome,
    ScoutRecipeDocument,
    ScoutResult,
    ScoutSkipReason,
    ScoutStatus,
    ScoutWatch,
    Signal,
    SignalFields,
    SignalSource,
)
from app.models.user_models import UserDocument
from app.services.briefing.scouts import baseline, learning, replay, service, turn
from app.services.briefing.scouts.learn import Learned
from app.services.briefing.scouts.spend import ScoutSpend
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools
from app.services.briefing.scouts.watch import FrozenWatch, ScoutSourceFailed, Watched
from app.services.mcp.mcp_errors import (
    MCPAuthorizationRequiredError,
    MCPIntegrationNotFoundError,
)
from app.services.workflow.playbook.evaluator import PlaceholderError, PlaybookUser
from app.utils.errors import AppError

# Scout passes claim and tally in Redis; every test gets a per-test one, never the shared client.
pytestmark = pytest.mark.usefixtures("fake_redis")

USER_ID = make_user_id()
_NOW = datetime(2026, 10, 22, 6, 0, tzinfo=UTC)
CRITERIA = ScoutCriteria(
    needs_you="open issues assigned to the user",
    important="due within a day",
    leave_out="closed ones",
)
_SPEND_KEY = f"scouts:spend:{USER_ID}:2026-10-22"
#: When the fixture's learn says its scout learned.
_LEARNED_AT = datetime(2026, 10, 1, tzinfo=UTC)


@tool
def _list_issues() -> str:
    """List the user's open issues."""
    return "[]"


@tool
def _issue_page(page: int) -> str:
    """Read one page of the user's issues."""
    return str(page)


USER = UserDocument(id=USER_ID, email="ada@example.com", name="Ada", timezone="Asia/Kolkata")
ADA = PlaybookUser(email="ada@example.com", name="Ada", timezone="Asia/Kolkata")
LINEAR = ScoutIntegration(integration_id="linear", name="Linear")
GITHUB = ScoutIntegration(integration_id="github", name="GitHub")
READ_ONLY: dict[str, BaseTool] = {"list_issues": _list_issues}
_SOURCE = SignalSource(
    step_id="assigned", kind="issue", fields=SignalFields(external_id="id", title="title")
)


def _tools(integration_id: str = "linear", fingerprint: str = "fp-1") -> ScoutTools:
    return ScoutTools(
        integration_id=integration_id, read_only=READ_ONLY, total=3, fingerprint=fingerprint
    )


def _signal(integration: ScoutIntegration, external_id: str) -> Signal:
    return Signal(
        integration_id=integration.integration_id,
        app=integration.name,
        external_id=external_id,
        kind="issue",
        title=f"Item {external_id}",
    )


_WATCH = ScoutWatch(
    playbook=PlaybookBody(
        description="open issues",
        steps=[ToolStep(id="assigned", tool="list_issues")],
    ),
    sources=[_SOURCE],
    criteria=CRITERIA,
)


def _recipe_id(integration_id: str, fingerprint: str, owner: str | None) -> str:
    return stable_object_id(f"{integration_id}:{fingerprint}:{owner}")


def _recipe(
    integration: ScoutIntegration,
    *,
    fingerprint: str = "fp-1",
    owner: str | None = USER_ID,
    watch: ScoutWatch | None = _WATCH,
) -> ScoutRecipeDocument:
    """Return the recipe a learn freezes, or the one a stored scout names: the user's own unless shared."""
    return ScoutRecipeDocument(
        id=_recipe_id(integration.integration_id, fingerprint, owner),
        integration_id=integration.integration_id,
        tool_fingerprint=fingerprint,
        user_id=owner,
        watch=watch,
        learned_at=_LEARNED_AT,
    )


def _scout(
    integration: ScoutIntegration,
    *,
    fingerprint: str = "fp-1",
    status: ScoutStatus = ScoutStatus.WATCHING,
) -> ScoutDocument:
    """Return a stored scout; a watching one names the user's own recipe, which keep() stores."""
    watching = status is ScoutStatus.WATCHING
    return ScoutDocument(
        user_id=USER_ID,
        integration_id=integration.integration_id,
        status=status,
        tool_fingerprint=fingerprint,
        recipe_id=_recipe_id(integration.integration_id, fingerprint, USER_ID)
        if watching
        else None,
        learned_at=datetime(2026, 10, 1, tzinfo=UTC),
    )


def _learned(
    integration: ScoutIntegration,
    *,
    fingerprint: str = "fp-1",
    owner: str | None = USER_ID,
    at: datetime = _LEARNED_AT,
) -> ScoutDocument:
    """Return the scout a learn or adopt leaves the user: on its recipe, theirs unless shared."""
    return ScoutDocument(
        user_id=USER_ID,
        integration_id=integration.integration_id,
        status=ScoutStatus.WATCHING,
        tool_fingerprint=fingerprint,
        recipe_id=_recipe_id(integration.integration_id, fingerprint, owner),
        learned_at=at,
    )


def _shared_recipe(integration: ScoutIntegration, fingerprint: str = "fp-1") -> ScoutRecipeDocument:
    return _recipe(integration, fingerprint=fingerprint, owner=None)


def _failed(streak: int, next_learn_at: datetime, fingerprint: str = "fp-1") -> ScoutDocument:
    return ScoutDocument(
        user_id=USER_ID,
        integration_id="linear",
        status=ScoutStatus.LEARN_FAILED,
        tool_fingerprint=fingerprint,
        learned_at=_NOW - timedelta(days=1),
        failed_learns=streak,
        next_learn_at=next_learn_at,
    )


@dataclass
class Scouts:
    """Every seam a scout run touches, with a happy-path default."""

    integrations: list[ScoutIntegration] = field(default_factory=lambda: [LINEAR])
    stored: dict[str, ScoutDocument] = field(default_factory=dict)
    fingerprint: str = "fp-1"
    read_only: dict[str, BaseTool] = field(default_factory=lambda: dict(READ_ONLY))
    total: int = 3
    plan: PlanType = PlanType.PRO
    activity: ActivityStatus = ActivityStatus.ACTIVE
    learn: AsyncMock = field(default_factory=AsyncMock)
    watch: AsyncMock = field(default_factory=AsyncMock)
    broken_tools: dict[str, Exception] = field(default_factory=dict)
    writes: int = 0
    #: The baseline call's answer, by step id; a side effect to make it fail.
    baseline: AsyncMock = field(default_factory=AsyncMock)
    #: What each integration's record says of the last read: its read issue, None when it read.
    read_issues: dict[str, ReadIssue | None] = field(default_factory=dict)

    async def record_read(self, user_id: str, integration_id: str, issue: ReadIssue | None) -> None:
        assert user_id == USER_ID
        self.read_issues[integration_id] = issue

    #: The apps GAIA has read before, by the stamp on their records.
    read_before: set[str] = field(default_factory=set)

    async def record_first_read(self, user_id: str, integration_id: str) -> bool:
        assert user_id == USER_ID
        first = integration_id not in self.read_before
        self.read_before.add(integration_id)
        return first

    recipes: dict[str, ScoutRecipeDocument] = field(default_factory=dict)

    async def replace(self, scout: ScoutDocument) -> None:
        self.stored[scout.integration_id] = scout
        self.writes += 1

    def keep(self, scout: ScoutDocument) -> None:
        """Store a scout as an earlier brief left it, with the user's own recipe it names."""
        self.stored[scout.integration_id] = scout
        if scout.recipe_id is not None and scout.recipe_id not in self.recipes:
            integration = ScoutIntegration(integration_id=scout.integration_id, name="")
            self.recipes[scout.recipe_id] = _recipe(integration, fingerprint=scout.tool_fingerprint)

    async def store_recipe(self, recipe: ScoutRecipeDocument) -> ScoutRecipeDocument:
        key = _recipe_id(recipe.integration_id, recipe.tool_fingerprint, recipe.user_id)
        stored = recipe.model_copy(update={"id": key})
        self.recipes[key] = stored
        return stored

    async def find_shared(
        self, integration_id: str, fingerprint: str
    ) -> ScoutRecipeDocument | None:
        return self.recipes.get(_recipe_id(integration_id, fingerprint, None))

    async def get_recipe(self, recipe_id: str) -> ScoutRecipeDocument | None:
        return self.recipes.get(recipe_id)

    async def add_failed_user(self, recipe_id: str, user_id: str) -> ScoutRecipeDocument | None:
        recipe = self.recipes[recipe_id]
        failed = {*recipe.failed_user_ids, user_id}
        self.recipes[recipe_id] = recipe.model_copy(update={"failed_user_ids": failed})
        return self.recipes[recipe_id]

    async def count_on_recipe(self, recipe_id: str) -> int:
        return sum(1 for scout in self.stored.values() if scout.recipe_id == recipe_id)


@pytest.fixture
def scouts(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> Iterator[Scouts]:
    s = Scouts()
    s.learn.side_effect = lambda user, user_id, integration, tools, spend: Learned(
        signals=[_signal(integration, "learned-1")],
        recipe=_recipe(integration, fingerprint=tools.fingerprint),
    )
    s.watch.side_effect = lambda user, user_id, frozen, tools: Watched(
        [_signal(frozen.integration, "replayed-1")], complete=False
    )
    s.baseline.return_value = {"baseline": [{"id": "base-1", "title": "Listed item"}]}

    async def tools(user_id: str, integration_id: str) -> ScoutTools:
        assert user_id == USER_ID
        if integration_id in s.broken_tools:
            raise s.broken_tools[integration_id]
        return ScoutTools(
            integration_id=integration_id,
            read_only=s.read_only,
            total=s.total,
            fingerprint=s.fingerprint,
        )

    async def find_for(user_id: str, integration_id: str) -> ScoutDocument | None:
        assert user_id == USER_ID
        return s.stored.get(integration_id)

    async def integrations(user_id: str) -> list[ScoutIntegration]:
        assert user_id == USER_ID
        return s.integrations

    async def activity(user_id: str) -> ActivityStatus:
        assert user_id == USER_ID
        return s.activity

    async def paid(user_id: str) -> bool:
        assert user_id == USER_ID
        return s.plan is PlanType.PRO

    monkeypatch.setattr(service, "scout_integrations", integrations)
    monkeypatch.setattr(turn, "scout_tools", tools)
    monkeypatch.setattr(scouts_repository, "find_for", find_for)
    monkeypatch.setattr(scouts_repository, "replace", s.replace)
    monkeypatch.setattr(scouts_repository, "count_on_recipe", s.count_on_recipe)
    monkeypatch.setattr(scout_recipes_repository, "store", s.store_recipe)
    monkeypatch.setattr(scout_recipes_repository, "find_shared", s.find_shared)
    monkeypatch.setattr(scout_recipes_repository, "get", s.get_recipe)
    monkeypatch.setattr(scout_recipes_repository, "add_failed_user", s.add_failed_user)
    monkeypatch.setattr(learning, "learn_scout", s.learn)
    monkeypatch.setattr(replay, "watch", s.watch)
    monkeypatch.setattr(service, "activity_status_of", activity)
    monkeypatch.setattr(service, "is_paid", paid)
    monkeypatch.setattr(baseline, "replay_scout_calls", s.baseline)
    monkeypatch.setattr(service, "record_read", s.record_read)
    monkeypatch.setattr(service, "record_first_read", s.record_first_read)
    with time_machine.travel(_NOW, tick=False):
        yield s


async def _spent(redis: fakeredis.aioredis.FakeRedis, usd: float) -> None:
    await redis.set(_SPEND_KEY, str(round(usd * SCOUT_SPEND_MICROS_PER_USD)))


async def _tally(redis: fakeredis.aioredis.FakeRedis) -> float:
    return int(await redis.get(_SPEND_KEY)) / SCOUT_SPEND_MICROS_PER_USD


def _ids(result: Any) -> list[str]:
    return [signal.external_id for signal in result.signals]


class TestReplayOrLearn:
    async def test_a_new_integration_is_learned_and_its_watch_frozen_with_its_criteria(
        self, scouts: Scouts
    ) -> None:
        [result] = await service.run_scouts(USER)

        assert (result.outcome, _ids(result)) == (ScoutOutcome.LEARNED, ["learned-1"])
        assert result.criteria == CRITERIA
        assert scouts.stored["linear"] == _learned(LINEAR)
        assert scouts.recipes[_recipe_id("linear", "fp-1", USER_ID)].watch == _WATCH
        scouts.watch.assert_not_awaited()

    async def test_a_frozen_watch_replays_with_no_learn_and_carries_its_criteria(
        self, scouts: Scouts
    ) -> None:
        scouts.keep(_scout(LINEAR))

        [result] = await service.run_scouts(USER)

        assert (result.outcome, _ids(result)) == (ScoutOutcome.REPLAYED, ["replayed-1"])
        assert result.criteria == CRITERIA
        # Only rows this watch has seen since it was learned can go (#2317 review).
        assert result.watched_since == scouts.stored["linear"].learned_at
        scouts.learn.assert_not_awaited()

    async def test_a_learn_that_finds_nothing_to_watch_says_so(self, scouts: Scouts) -> None:
        scouts.learn.side_effect = lambda user, user_id, integration, tools, spend: Learned(
            signals=[],
            recipe=_recipe(integration, owner=None, watch=None),
        )

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.signals) == (ScoutOutcome.NOTHING_TO_WATCH, [])

    async def test_a_changed_tool_list_relearns_and_refreezes(self, scouts: Scouts) -> None:
        scouts.keep(_scout(LINEAR, fingerprint="fp-old"))
        scouts.fingerprint = "fp-new"

        [result] = await service.run_scouts(USER)

        assert result.outcome is ScoutOutcome.LEARNED
        scouts.watch.assert_not_awaited()
        assert scouts.stored["linear"] == _learned(LINEAR, fingerprint="fp-new")

    async def test_a_result_whose_shape_moved_relearns_exactly_once(self, scouts: Scouts) -> None:
        scouts.keep(_scout(LINEAR))
        scouts.watch.side_effect = PlaceholderError(message="title is a dict")

        [result] = await service.run_scouts(USER)

        assert (result.outcome, _ids(result)) == (ScoutOutcome.LEARNED, ["learned-1"])
        assert scouts.learn.await_count == 1

    async def test_nothing_to_watch_is_skipped_until_the_tools_change(self, scouts: Scouts) -> None:
        scouts.keep(_scout(LINEAR, status=ScoutStatus.NOTHING_TO_WATCH))

        [result] = await service.run_scouts(USER)
        assert (result.outcome, result.signals) == (ScoutOutcome.NOTHING_TO_WATCH, [])
        scouts.learn.assert_not_awaited()

        scouts.fingerprint = "fp-2"
        [result] = await service.run_scouts(USER)
        assert result.outcome is ScoutOutcome.LEARNED

    async def test_a_learn_over_the_daily_ceiling_reads_the_app_by_its_baseline_call(
        self, scouts: Scouts, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        """Replay of Nov 24: the $0.05 learn budget ran out and nine apps went unread."""
        await _spent(fake_redis, SCOUT_DAILY_COST_CEILING_USD)

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.missed, _ids(result)) == (
            ScoutOutcome.BASELINE,
            ScoutSkipReason.BUDGET,
            ["base-1"],
        )
        scouts.learn.assert_not_awaited()
        scouts.baseline.assert_awaited_once_with(
            ADA,
            USER_ID,
            LINEAR,
            PlaybookBody(
                description="Read Linear by its baseline call",
                steps=[ToolStep(id="baseline", tool="list_issues", args={})],
            ),
            READ_ONLY,
        )


class TestScoutSignals:
    async def test_a_frozen_scouts_criteria_reach_the_brief_keyed_by_app(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        results = [
            ScoutResult(
                integration_id="linear",
                app="Linear",
                outcome=ScoutOutcome.REPLAYED,
                criteria=CRITERIA,
            ),
            ScoutResult(
                integration_id="github",
                app="GitHub",
                outcome=ScoutOutcome.LEARNED,
                criteria=CRITERIA,
            ),
            ScoutResult(
                integration_id="notion", app="Notion", outcome=ScoutOutcome.REPLAYED, criteria=None
            ),
        ]
        monkeypatch.setattr(service, "run_scouts", AsyncMock(return_value=results))
        monkeypatch.setattr(service, "record_first_read", AsyncMock(return_value=True))
        monkeypatch.setattr(service, "remember", AsyncMock(return_value=[]))

        signals = await service.scout_signals(USER, _NOW)

        line = (
            "needs you: open issues assigned to the user; important: due within a day; "
            "leave out: closed ones"
        )
        assert signals.criteria == {"Linear": line, "GitHub": line}
        assert signals.results == results


class TestRefreshedAheadOfTheBrief:
    async def test_the_brief_takes_the_refreshed_results_once_without_running_a_scout(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scouts.keep(_scout(LINEAR))
        monkeypatch.setattr(service, "remember", AsyncMock(return_value=[]))
        await service.refresh_scouts(USER)
        scouts.watch.reset_mock()

        async with captured_wide_event() as event:
            taken = await service.scout_signals(USER, _NOW)
        again = await service.scout_signals(USER, _NOW)

        assert [(r.integration_id, r.outcome, _ids(r)) for r in taken.results] == [
            ("linear", ScoutOutcome.REPLAYED, ["replayed-1"])
        ]
        assert taken.criteria == {"Linear": CRITERIA.line()}
        assert event["scouts"]["refreshed_ahead"] is True
        # Taken once: the second brief ran the scout itself.
        assert scouts.watch.await_count == 1
        assert [r.outcome for r in again.results] == [ScoutOutcome.REPLAYED]

    async def test_the_refreshed_signals_meet_their_memory_when_the_brief_takes_them(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scouts.keep(_scout(LINEAR))
        remembered = [MagicMock(name="remembered")]
        remember = AsyncMock(return_value=remembered)
        monkeypatch.setattr(service, "remember", remember)
        before = datetime.now(UTC)
        await service.refresh_scouts(USER)
        after = datetime.now(UTC)

        signals = await service.scout_signals(USER, _NOW)

        [(user_id, sent, seen)] = [call.args for call in remember.await_args_list]
        assert (user_id, [s.external_id for s in sent]) == (USER_ID, ["replayed-1"])
        assert signals.remembered == remembered
        # Seen when the refresh read them, not when the brief took them: an edit between counts.
        assert before <= seen <= after

    async def test_with_nothing_refreshed_the_brief_runs_its_scouts_itself(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scouts.keep(_scout(LINEAR))
        monkeypatch.setattr(service, "remember", AsyncMock(return_value=[]))

        async with captured_wide_event() as event:
            signals = await service.scout_signals(USER, _NOW)

        assert [r.outcome for r in signals.results] == [ScoutOutcome.REPLAYED]
        assert event["scouts"]["refreshed_ahead"] is False

    async def test_without_redis_a_refresh_fails_loud(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scouts.keep(_scout(LINEAR))
        monkeypatch.setattr(redis_cache, "redis", None)

        with pytest.raises(AppError) as raised:
            await service.refresh_scouts(USER)

        error = raised.value
        assert (error.message, error.why, error.fix) == (
            "refreshed scout results cannot be kept or taken",
            "Redis is unavailable, so a brief cannot take the results refreshed ahead of it",
            "restore Redis; the brief runs its scouts itself meanwhile",
        )

    async def test_refreshed_results_expire_when_no_brief_takes_them(
        self, scouts: Scouts, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        scouts.keep(_scout(LINEAR))

        await service.refresh_scouts(USER)

        ttl = await fake_redis.ttl(SCOUTS_REFRESHED_KEY.format(user_id=USER_ID))
        assert 0 < ttl <= SCOUTS_REFRESHED_TTL.total_seconds()


class TestWhoRunsScouts:
    async def test_a_free_user_runs_no_scout_and_spends_nothing(self, scouts: Scouts) -> None:
        scouts.plan = PlanType.FREE

        async with captured_wide_event() as event:
            assert await service.run_scouts(USER) == []

        scouts.learn.assert_not_awaited()
        scouts.watch.assert_not_awaited()
        assert event["scouts"] == {"skipped": "free_plan"}

    async def test_a_free_users_new_connection_is_not_scouted(self, scouts: Scouts) -> None:
        scouts.plan = PlanType.FREE

        assert await service.learn_connected_integration(USER, "linear") is None
        scouts.learn.assert_not_awaited()

    async def test_a_dormant_user_runs_no_scout(self, scouts: Scouts) -> None:
        scouts.activity = ActivityStatus.DORMANT

        async with captured_wide_event() as event:
            assert await service.run_scouts(USER) == []

        scouts.learn.assert_not_awaited()
        assert event["scouts"] == {"skipped": "dormant"}


class TestLearningAFreshConnection:
    async def test_the_connected_integration_is_scouted_and_no_other(self, scouts: Scouts) -> None:
        scouts.integrations = [GITHUB, LINEAR]

        result = await service.learn_connected_integration(USER, "linear")

        assert result is not None
        assert (result.integration_id, result.outcome) == ("linear", ScoutOutcome.LEARNED)
        assert list(scouts.stored) == ["linear"]

    async def test_an_integration_no_scout_watches_is_not_scouted(self, scouts: Scouts) -> None:
        scouts.integrations = [GITHUB]

        assert await service.learn_connected_integration(USER, "linear") is None
        scouts.learn.assert_not_awaited()


class TestTypedSkips:
    async def test_a_stale_integration_record_is_skipped_without_an_error(
        self, scouts: Scouts
    ) -> None:
        scouts.integrations = [ScoutIntegration("google_calendar", "google_calendar"), LINEAR]
        scouts.broken_tools = {"google_calendar": MCPIntegrationNotFoundError("google_calendar")}
        scouts.keep(_scout(LINEAR))

        async with captured_wide_event() as event:
            stale, linear = await service.run_scouts(USER)

        assert (stale.outcome, stale.skip_reason, stale.error) == (
            ScoutOutcome.SKIPPED,
            ScoutSkipReason.UNKNOWN_INTEGRATION,
            None,
        )
        assert linear.outcome is ScoutOutcome.REPLAYED
        assert "errors" not in event
        scouts.learn.assert_not_awaited()

    async def test_an_app_that_refuses_the_sign_in_is_skipped_as_signed_out(
        self, scouts: Scouts
    ) -> None:
        """An expired MCP sign-in read as a generic failure, so the brief never asked for a reconnect."""
        scouts.integrations = [GITHUB, LINEAR]
        scouts.broken_tools = {"github": MCPAuthorizationRequiredError("github")}
        scouts.keep(_scout(LINEAR))

        async with captured_wide_event() as event:
            github, linear = await service.run_scouts(USER)

        assert (github.outcome, github.skip_reason, github.error) == (
            ScoutOutcome.SKIPPED,
            ScoutSkipReason.SIGNED_OUT,
            None,
        )
        assert linear.outcome is ScoutOutcome.REPLAYED
        assert "errors" not in event
        assert event["scouts"]["skip_reasons"] == {"github": "signed_out"}

    async def test_a_signed_out_app_is_reported_without_calling_it(self, scouts: Scouts) -> None:
        scouts.integrations = [ScoutIntegration("github", "GitHub", IntegrationStatus.EXPIRED)]
        scouts.broken_tools = {"github": AssertionError("a signed-out app was called")}

        [result] = await service.run_scouts(USER)

        assert (result.app, result.skip_reason) == ("GitHub", ScoutSkipReason.SIGNED_OUT)
        scouts.learn.assert_not_awaited()
        scouts.watch.assert_not_awaited()
        # The sign-in's own status says it; a scout never writes over it.
        assert scouts.read_issues == {}

    async def test_an_integration_with_no_read_only_tool_is_never_learned(
        self, scouts: Scouts
    ) -> None:
        scouts.read_only = {}

        [result] = await service.run_scouts(USER)

        assert result.skip_reason is ScoutSkipReason.NO_READ_ONLY_TOOLS
        scouts.learn.assert_not_awaited()
        assert scouts.stored == {}
        assert scouts.read_issues == {"linear": ReadIssue.NO_READ_TOOLS}

    async def test_an_app_whose_every_tool_needs_an_argument_it_cannot_fill_reads_as_failed(
        self, scouts: Scouts, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        scouts.read_only = {"issue_page": _issue_page}
        await _spent(fake_redis, SCOUT_DAILY_COST_CEILING_USD)

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.skip_reason) == (
            ScoutOutcome.SKIPPED,
            ScoutSkipReason.BUDGET,
        )
        scouts.baseline.assert_not_awaited()
        assert scouts.read_issues == {"linear": ReadIssue.READ_FAILED}

    async def test_a_read_clears_what_an_earlier_brief_recorded(self, scouts: Scouts) -> None:
        scouts.keep(_scout(LINEAR))

        await service.run_scouts(USER)

        assert scouts.read_issues == {"linear": None}

    async def test_a_read_at_connect_leaves_the_backlog_to_the_first_brief(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Review: a connect-time read stamped the first read, so the first brief called the backlog news."""
        scouts.learn.side_effect = TimeoutError()
        await service.learn_connected_integration(USER, "linear")
        monkeypatch.setattr(
            service,
            "remember",
            AsyncMock(side_effect=lambda _u, sent, _n: [RememberedSignal(signal=s) for s in sent]),
        )

        signals = await service.scout_signals(USER, _NOW)

        assert [r.baseline for r in signals.remembered] == [True]

    async def test_only_the_apps_first_baseline_read_ever_is_its_backlog(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scouts.stored["linear"] = _failed(1, _NOW + timedelta(days=1))
        monkeypatch.setattr(
            service,
            "remember",
            AsyncMock(side_effect=lambda _u, sent, _n: [RememberedSignal(signal=s) for s in sent]),
        )

        first = await service.scout_signals(USER, _NOW)
        again = await service.scout_signals(USER, _NOW)

        assert [r.baseline for r in first.remembered] == [True]
        assert [r.baseline for r in again.remembered] == [False]
        assert scouts.read_before == {"linear"}

    async def test_a_learn_is_the_apps_first_read_so_a_later_baseline_is_news(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Review: a learned read left the stamp unset, so the next baseline read called new rows backlog."""
        monkeypatch.setattr(
            service,
            "remember",
            AsyncMock(side_effect=lambda _u, sent, _n: [RememberedSignal(signal=s) for s in sent]),
        )
        await service.scout_signals(USER, _NOW)
        scouts.watch.side_effect = _RATE_LIMITED
        scouts.stored["linear"] = scouts.stored["linear"].model_copy(
            update={"next_learn_at": _NOW + timedelta(days=1)}
        )

        later = await service.scout_signals(USER, _NOW)

        assert [r.baseline for r in later.remembered] == [False]

    async def test_an_app_skipped_before_another_never_stops_the_others_first_read(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scouts.integrations = [
            ScoutIntegration("github", "GitHub", IntegrationStatus.EXPIRED),
            LINEAR,
        ]
        scouts.stored["linear"] = _failed(1, _NOW + timedelta(days=1))
        monkeypatch.setattr(
            service,
            "remember",
            AsyncMock(side_effect=lambda _u, sent, _n: [RememberedSignal(signal=s) for s in sent]),
        )

        signals = await service.scout_signals(USER, _NOW)

        assert [(r.signal.integration_id, r.baseline) for r in signals.remembered] == [
            ("linear", True)
        ]

    async def test_a_failed_read_never_stamps_a_first_read(self, scouts: Scouts) -> None:
        scouts.read_only = {}

        await service.scout_signals(USER, _NOW)

        assert scouts.read_before == set()

    async def test_a_learn_that_froze_nothing_and_found_nothing_reads_by_the_baseline_call(
        self, scouts: Scouts
    ) -> None:
        """Review: an empty report counted as LEARNED, so the app was recorded read with nothing read."""
        scouts.learn.side_effect = lambda *_: Learned(
            signals=[], recipe=None, freeze_problem="the report froze no calls"
        )

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.missed, result.error, _ids(result)) == (
            ScoutOutcome.BASELINE,
            ScoutSkipReason.LEARN_FAILED,
            "the report froze no calls",
            ["base-1"],
        )

    async def test_a_newly_connected_app_records_how_its_first_read_went(
        self, scouts: Scouts
    ) -> None:
        scouts.learn.side_effect = TimeoutError()
        scouts.baseline.side_effect = _RATE_LIMITED

        await service.learn_connected_integration(USER, "linear")

        assert scouts.read_issues == {"linear": ReadIssue.READ_FAILED}

    @pytest.mark.parametrize(("total", "can_write"), [(1, False), (2, True)])
    async def test_gaia_can_write_to_an_app_only_when_it_has_a_tool_beyond_the_read_only_ones(
        self, scouts: Scouts, total: int, can_write: bool
    ) -> None:
        scouts.total = total

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.can_write) == (ScoutOutcome.LEARNED, can_write)


class TestBackoff:
    async def test_a_learn_that_will_not_freeze_waits_a_day_before_the_next(
        self, scouts: Scouts
    ) -> None:
        scouts.learn.side_effect = lambda *_: Learned(
            signals=[_signal(LINEAR, "learned-1")], recipe=None, freeze_problem="no calls"
        )

        [result] = await service.run_scouts(USER)

        assert _ids(result) == ["learned-1"]
        assert scouts.stored["linear"] == _failed(1, _NOW + SCOUT_RELEARN_BACKOFF[0]).model_copy(
            update={"learned_at": _NOW}
        )

    async def test_a_learn_that_raises_also_starts_the_backoff(self, scouts: Scouts) -> None:
        scouts.learn.side_effect = TimeoutError()

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.missed, result.error) == (
            ScoutOutcome.BASELINE,
            ScoutSkipReason.LEARN_FAILED,
            "TimeoutError: ",
        )
        stored = scouts.stored["linear"]
        assert (stored.status, stored.failed_learns, stored.next_learn_at) == (
            ScoutStatus.LEARN_FAILED,
            1,
            _NOW + SCOUT_RELEARN_BACKOFF[0],
        )

    async def test_a_relearn_that_raises_extends_the_streak_it_ended_the_backoff_of(
        self, scouts: Scouts
    ) -> None:
        scouts.stored["linear"] = _failed(2, _NOW)
        scouts.learn.side_effect = TimeoutError()

        await service.run_scouts(USER)

        assert scouts.stored["linear"] == _failed(3, _NOW + SCOUT_RELEARN_BACKOFF[2]).model_copy(
            update={"learned_at": _NOW}
        )

    async def test_inside_the_backoff_the_app_is_read_by_its_baseline_call_without_a_learn(
        self, scouts: Scouts
    ) -> None:
        scouts.stored["linear"] = _failed(1, _NOW + timedelta(seconds=1))

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.missed) == (
            ScoutOutcome.BASELINE,
            ScoutSkipReason.BACKOFF,
        )
        scouts.learn.assert_not_awaited()

    async def test_each_failure_in_a_row_waits_longer_up_to_the_last_step(
        self, scouts: Scouts
    ) -> None:
        scouts.learn.side_effect = lambda *_: Learned(signals=[], recipe=None, freeze_problem="x")
        waits = []
        for streak in range(1, len(SCOUT_RELEARN_BACKOFF) + 2):
            scouts.stored["linear"] = _failed(streak - 1, _NOW)
            await service.run_scouts(USER)
            stored = scouts.stored["linear"]
            assert stored.failed_learns == streak
            assert stored.next_learn_at is not None
            waits.append(stored.next_learn_at - _NOW)

        assert waits == [*SCOUT_RELEARN_BACKOFF, SCOUT_RELEARN_BACKOFF[-1]]

    async def test_new_tools_end_the_backoff_and_restart_the_streak(self, scouts: Scouts) -> None:
        scouts.stored["linear"] = _failed(2, _NOW + timedelta(days=3), fingerprint="fp-old")
        scouts.learn.side_effect = lambda *_: Learned(signals=[], recipe=None, freeze_problem="x")

        await service.run_scouts(USER)

        scouts.learn.assert_awaited_once()
        assert scouts.stored["linear"].failed_learns == 1

    async def test_a_successful_learn_after_the_backoff_watches_again(self, scouts: Scouts) -> None:
        scouts.stored["linear"] = _failed(3, _NOW)

        [result] = await service.run_scouts(USER)

        assert result.outcome is ScoutOutcome.LEARNED
        assert scouts.stored["linear"] == _learned(LINEAR)


_RATE_LIMITED = ScoutSourceFailed(message="scout replay for linear stopped", why="429")


class TestAnAppThatDoesNotAnswer:
    """A rate limit, a 5xx or a dead sign-in relearned at once, and a failed relearn wiped the scout."""

    @pytest.fixture(autouse=True)
    def _baseline_down_too(self, scouts: Scouts) -> None:
        scouts.baseline.side_effect = _RATE_LIMITED

    async def test_the_working_scout_is_kept_and_not_relearned(self, scouts: Scouts) -> None:
        scouts.keep(_scout(LINEAR))
        scouts.watch.side_effect = _RATE_LIMITED

        async with captured_wide_event() as event:
            [result] = await service.run_scouts(USER)

        assert (result.outcome, result.skip_reason, result.error) == (
            ScoutOutcome.SKIPPED,
            ScoutSkipReason.SOURCE_FAILED,
            "429",
        )
        scouts.learn.assert_not_awaited()
        assert scouts.stored["linear"] == _scout(LINEAR).model_copy(update={"failed_replays": 1})
        assert event["warnings"] == [
            {
                "msg": "briefing.scout_source_failed",
                "integration_id": "linear",
                "failed_replays": 1,
                "reason": "429",
                "error_type": "ScoutSourceFailed",
                "error": "scout replay for linear stopped",
            },
            {
                "msg": "briefing.scout_baseline_failed",
                "integration_id": "linear",
                "missed": "source_failed",
                "reason": "429",
                "error_type": "ScoutSourceFailed",
                "error": "scout replay for linear stopped",
            },
        ]
        assert scouts.read_issues == {"linear": ReadIssue.READ_FAILED}

    async def test_a_recipe_that_fails_falls_back_to_the_baseline_call(
        self, scouts: Scouts
    ) -> None:
        """Replay of Notion: its recipe hit a deleted block (404) fourteen briefs in a row and went silent."""
        scouts.keep(_scout(LINEAR))
        scouts.watch.side_effect = _RATE_LIMITED
        scouts.baseline.side_effect = None

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.missed, _ids(result)) == (
            ScoutOutcome.BASELINE,
            ScoutSkipReason.SOURCE_FAILED,
            ["base-1"],
        )
        assert scouts.read_issues == {"linear": None}

    async def test_it_relearns_only_once_the_app_has_failed_briefs_in_a_row(
        self, scouts: Scouts
    ) -> None:
        scouts.keep(_scout(LINEAR))
        scouts.watch.side_effect = _RATE_LIMITED

        outcomes = []
        for _ in range(SCOUT_REPLAY_FAILURES_BEFORE_RELEARN):
            [result] = await service.run_scouts(USER)
            outcomes.append(result.outcome)

        assert outcomes == [ScoutOutcome.SKIPPED] * (SCOUT_REPLAY_FAILURES_BEFORE_RELEARN - 1) + [
            ScoutOutcome.LEARNED
        ]
        assert scouts.stored["linear"] == _learned(LINEAR)

    async def test_a_relearn_that_fails_keeps_the_frozen_calls_and_backs_off(
        self, scouts: Scouts
    ) -> None:
        working = _scout(LINEAR).model_copy(
            update={"failed_replays": SCOUT_REPLAY_FAILURES_BEFORE_RELEARN - 1}
        )
        scouts.keep(working)
        scouts.watch.side_effect = _RATE_LIMITED
        scouts.learn.side_effect = ConnectionError("linear is down")

        [result] = await service.run_scouts(USER)

        assert result.skip_reason is ScoutSkipReason.LEARN_FAILED
        assert scouts.stored["linear"] == working.model_copy(
            update={
                "failed_replays": SCOUT_REPLAY_FAILURES_BEFORE_RELEARN,
                "failed_learns": 1,
                "next_learn_at": _NOW + SCOUT_RELEARN_BACKOFF[0],
            }
        )

        scouts.learn.reset_mock()
        [result] = await service.run_scouts(USER)
        assert result.skip_reason is ScoutSkipReason.BACKOFF
        scouts.learn.assert_not_awaited()

    async def test_a_moved_shape_whose_relearn_fails_keeps_the_scout_too(
        self, scouts: Scouts
    ) -> None:
        scouts.keep(_scout(LINEAR))
        scouts.watch.side_effect = PlaceholderError(message="title is a dict")
        scouts.learn.side_effect = lambda *_: Learned(signals=[], recipe=None, freeze_problem="x")

        await service.run_scouts(USER)

        stored = scouts.stored["linear"]
        assert (stored.status, stored.recipe_id, stored.failed_learns) == (
            ScoutStatus.WATCHING,
            _scout(LINEAR).recipe_id,
            1,
        )

    @pytest.mark.parametrize(
        "failures",
        [
            {"failed_replays": 2, "failed_learns": 1, "next_learn_at": _NOW},
            {"failed_replays": 1},
            {"failed_learns": 1, "next_learn_at": _NOW},
        ],
        ids=["both", "replays only", "learn backoff only"],
    )
    async def test_the_app_answering_again_clears_its_failures(
        self, scouts: Scouts, failures: dict[str, object]
    ) -> None:
        scouts.keep(_scout(LINEAR).model_copy(update=failures))

        [result] = await service.run_scouts(USER)

        assert result.outcome is ScoutOutcome.REPLAYED
        assert scouts.stored["linear"] == _scout(LINEAR)

    async def test_a_clean_replay_writes_nothing(self, scouts: Scouts) -> None:
        scouts.keep(_scout(LINEAR))

        await service.run_scouts(USER)

        assert scouts.writes == 0


class TestTheDailyCeiling:
    async def test_a_brief_starts_one_learn_and_reads_the_others_by_their_baseline_call(
        self, scouts: Scouts
    ) -> None:
        """Replay: one learn per brief left every other new app unread until a later brief."""
        scouts.integrations = [ScoutIntegration(f"app-{n}", f"App {n}") for n in range(3)]

        results = await service.run_scouts(USER)

        assert sorted((r.outcome, r.missed) for r in results) == [
            (ScoutOutcome.BASELINE, ScoutSkipReason.LEARN_DEFERRED),
            (ScoutOutcome.BASELINE, ScoutSkipReason.LEARN_DEFERRED),
            (ScoutOutcome.LEARNED, None),
        ]
        assert scouts.learn.await_count == 1
        assert scouts.read_issues == dict.fromkeys(["app-0", "app-1", "app-2"])

    async def test_the_nov_24_shape_still_reads_every_app(
        self, scouts: Scouts, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        """Replay of Nov 24: the learn budget was spent, learns kept failing, and nine apps went unread."""
        scouts.integrations = [ScoutIntegration(f"app-{n}", f"App {n}") for n in range(9)]
        for n in range(3):
            scouts.stored[f"app-{n}"] = _failed(n + 1, _NOW + timedelta(days=1)).model_copy(
                update={"integration_id": f"app-{n}"}
            )
        await _spent(fake_redis, SCOUT_DAILY_COST_CEILING_USD)

        results = await service.run_scouts(USER)

        assert [r.outcome for r in results] == [ScoutOutcome.BASELINE] * 9
        # The one learn the brief allows found the budget spent; the other new apps waited for it.
        assert sorted(r.missed or "" for r in results) == sorted(
            [ScoutSkipReason.BACKOFF] * 3
            + [ScoutSkipReason.BUDGET]
            + [ScoutSkipReason.LEARN_DEFERRED] * 5
        )
        assert scouts.read_issues == {f"app-{n}": None for n in range(9)}
        scouts.learn.assert_not_awaited()

    async def test_a_learn_books_what_it_really_cost(
        self, scouts: Scouts, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        async def learn(*args: Any) -> Learned:
            await args[-1].book(0.073)
            return Learned(signals=[], recipe=_recipe(LINEAR))

        scouts.learn.side_effect = learn

        await service.run_scouts(USER)

        assert await _tally(fake_redis) == pytest.approx(0.073)

    async def test_a_learn_that_raises_books_nothing_it_did_not_spend(
        self, scouts: Scouts, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        scouts.learn.side_effect = TimeoutError()

        await service.run_scouts(USER)

        assert await _tally(fake_redis) == pytest.approx(0)


class TestScoutsRunTogether:
    async def test_scouts_overlap_up_to_the_limit_and_report_in_integration_order(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        apps = [ScoutIntegration(f"app-{n}", f"App {n}") for n in range(5)]
        scouts.integrations = apps
        for app in apps:
            scouts.keep(_scout(app))
        monkeypatch.setattr(service, "SCOUT_CONCURRENCY", 2)
        running: list[str] = []
        peak = 0

        async def watch(user: Any, user_id: str, frozen: FrozenWatch, tools: ScoutTools) -> Any:
            nonlocal peak
            running.append(frozen.integration.integration_id)
            peak = max(peak, len(running))
            for _ in range(3):
                await asyncio.sleep(0)
            running.remove(frozen.integration.integration_id)
            return Watched([_signal(frozen.integration, "replayed-1")], complete=False)

        scouts.watch.side_effect = watch

        results = await service.run_scouts(USER)

        assert peak == 2
        assert [r.integration_id for r in results] == [a.integration_id for a in apps]

    async def test_a_waiting_scout_is_not_timed_out_by_the_ones_ahead_of_it(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scouts.integrations = [GITHUB, LINEAR]
        scouts.keep(_scout(GITHUB))
        scouts.keep(_scout(LINEAR))
        monkeypatch.setattr(service, "SCOUT_CONCURRENCY", 1)
        monkeypatch.setattr(turn, "SCOUT_TURN_TIMEOUT", timedelta(seconds=0.05))

        async def watch(user: Any, user_id: str, frozen: FrozenWatch, tools: ScoutTools) -> Any:
            if frozen.integration.integration_id == "github":
                await asyncio.sleep(0.04)
            return Watched([_signal(frozen.integration, "replayed-1")], complete=False)

        scouts.watch.side_effect = watch

        github, linear = await service.run_scouts(USER)

        assert (github.outcome, linear.outcome) == (ScoutOutcome.REPLAYED, ScoutOutcome.REPLAYED)

    async def test_the_briefs_cap_skips_the_scouts_still_waiting_or_running_when_it_passes(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        apps = [ScoutIntegration(f"app-{n}", f"App {n}") for n in range(3)]
        scouts.integrations = apps
        for app in apps:
            scouts.keep(_scout(app))
        monkeypatch.setattr(service, "SCOUT_CONCURRENCY", 1)
        monkeypatch.setattr(service, "SCOUT_TIME_CAP", timedelta(seconds=0.05))

        async def watch(user: Any, user_id: str, frozen: FrozenWatch, tools: ScoutTools) -> Any:
            if frozen.integration.integration_id == "app-1":
                await asyncio.sleep(3600)
            return Watched([_signal(frozen.integration, "replayed-1")], complete=False)

        scouts.watch.side_effect = watch

        async with captured_wide_event() as event:
            first, slow, waiting = await service.run_scouts(USER)

        assert first.outcome is ScoutOutcome.REPLAYED
        assert event["warnings"] == [
            {
                "msg": "briefing.scout_out_of_time",
                "integration_id": "app-1",
                "error_type": "TimeoutError",
                "error": "",
            }
        ]
        assert (slow.skip_reason, waiting.skip_reason) == (
            ScoutSkipReason.OUT_OF_TIME,
            ScoutSkipReason.OUT_OF_TIME,
        )
        assert [c.args[2].integration.integration_id for c in scouts.watch.await_args_list] == [
            "app-0",
            "app-1",
        ]

    async def test_a_scout_its_own_timeout_stops_before_the_cap_still_reads_as_failed(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scouts.keep(_scout(LINEAR))
        monkeypatch.setattr(turn, "SCOUT_TURN_TIMEOUT", timedelta(milliseconds=20))
        monkeypatch.setattr(service, "SCOUT_TIME_CAP", timedelta(seconds=60))

        async def watch(user: Any, user_id: str, frozen: FrozenWatch, tools: ScoutTools) -> Any:
            await asyncio.sleep(3600)

        scouts.watch.side_effect = watch

        [linear] = await service.run_scouts(USER)

        assert (linear.skip_reason, linear.error) == (ScoutSkipReason.FAILED, "TimeoutError: ")


class TestOneScoutFailing:
    async def test_a_failing_scout_is_a_typed_skip_and_the_others_still_report(
        self, scouts: Scouts
    ) -> None:
        scouts.integrations = [GITHUB, LINEAR]
        scouts.broken_tools = {"github": AppError(message="no tools reachable for github")}
        scouts.keep(_scout(LINEAR))

        async with captured_wide_event() as event:
            github, linear = await service.run_scouts(USER)

        assert (github.outcome, github.skip_reason) == (
            ScoutOutcome.SKIPPED,
            ScoutSkipReason.FAILED,
        )
        assert github.error == "AppError: no tools reachable for github"
        assert (linear.outcome, _ids(linear)) == (ScoutOutcome.REPLAYED, ["replayed-1"])
        [error] = event["errors"]
        assert error["integration_id"] == "github"
        assert error["msg"] == "briefing.scout_failed"
        assert error["error"] == "no tools reachable for github"
        assert error["error_type"] == "AppError"

    async def test_every_scouts_turn_is_counted_for_the_scout_failure_alert(
        self, scouts: Scouts
    ) -> None:
        """A failed scout was only a wide-event error; no series could alert on the rate."""
        scouts.integrations = [GITHUB, LINEAR]
        scouts.broken_tools = {"github": AppError(message="no tools reachable for github")}
        scouts.keep(_scout(LINEAR))

        def counted(outcome: str, skip_reason: str) -> float:
            labels = {"outcome": outcome, "skip_reason": skip_reason}
            return REGISTRY.get_sample_value("gaia_brief_scout_total", labels) or 0.0

        failed, replayed = counted("skipped", "failed"), counted("replayed", "none")
        await service.run_scouts(USER)

        assert counted("skipped", "failed") == failed + 1
        assert counted("replayed", "none") == replayed + 1

    async def test_a_scout_that_never_returns_is_skipped_so_the_next_one_still_runs(
        self, scouts: Scouts, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def watch(user: Any, user_id: str, frozen: FrozenWatch, tools: ScoutTools) -> Any:
            if frozen.integration.integration_id == "github":
                await asyncio.sleep(3600)
            return Watched([_signal(frozen.integration, "replayed-1")], complete=False)

        scouts.watch.side_effect = watch
        scouts.integrations = [GITHUB, LINEAR]
        scouts.keep(_scout(GITHUB))
        scouts.keep(_scout(LINEAR))
        monkeypatch.setattr(turn, "SCOUT_TURN_TIMEOUT", timedelta(milliseconds=50))

        github, linear = await service.run_scouts(USER)

        assert (github.outcome, github.skip_reason) == (
            ScoutOutcome.SKIPPED,
            ScoutSkipReason.FAILED,
        )
        assert github.error == "TimeoutError: "
        assert (linear.outcome, _ids(linear)) == (ScoutOutcome.REPLAYED, ["replayed-1"])

    async def test_a_watching_scout_whose_recipe_is_gone_is_a_failed_turn_not_a_failed_brief(
        self, scouts: Scouts
    ) -> None:
        scouts.stored["linear"] = _scout(LINEAR)

        [linear] = await service.run_scouts(USER)

        assert (linear.skip_reason, linear.error) == (
            ScoutSkipReason.FAILED,
            f"LookupError: scout recipe {_recipe_id('linear', 'fp-1', USER_ID)} holds no watch to replay",
        )


class TestSharedRecipes:
    async def test_a_user_with_no_scout_adopts_the_shared_recipe_with_no_model_call(
        self, scouts: Scouts
    ) -> None:
        scouts.recipes[_recipe_id("linear", "fp-1", None)] = _shared_recipe(LINEAR)

        [result] = await service.run_scouts(USER)

        assert (result.outcome, _ids(result), result.criteria) == (
            ScoutOutcome.ADOPTED,
            ["replayed-1"],
            CRITERIA,
        )
        scouts.learn.assert_not_awaited()
        assert scouts.stored["linear"] == _learned(LINEAR, owner=None, at=_NOW)

    async def test_a_shared_recipe_with_nothing_to_watch_is_adopted_as_nothing_to_watch(
        self, scouts: Scouts
    ) -> None:
        scouts.recipes[_recipe_id("linear", "fp-1", None)] = _recipe(LINEAR, owner=None, watch=None)

        [result] = await service.run_scouts(USER)

        assert result == ScoutResult(
            integration_id="linear",
            app="Linear",
            outcome=ScoutOutcome.NOTHING_TO_WATCH,
            can_write=True,
        )
        scouts.learn.assert_not_awaited()
        scouts.watch.assert_not_awaited()

    async def test_a_scout_whose_learn_failed_adopts_a_shared_recipe_instead_of_relearning(
        self, scouts: Scouts
    ) -> None:
        scouts.recipes[_recipe_id("linear", "fp-1", None)] = _shared_recipe(LINEAR)
        scouts.stored["linear"] = _failed(1, _NOW + timedelta(hours=1))

        [result] = await service.run_scouts(USER)

        assert (result.outcome, _ids(result)) == (ScoutOutcome.ADOPTED, ["replayed-1"])
        scouts.learn.assert_not_awaited()
        assert scouts.stored["linear"] == _learned(LINEAR, owner=None, at=_NOW)

    @pytest.mark.parametrize(
        "stored",
        [None, _failed(1, _NOW - timedelta(hours=1))],
        ids=["no_scout", "learn_failed"],
    )
    async def test_an_adopted_recipe_whose_shape_moved_relearns_on_the_briefs_one_learn(
        self, scouts: Scouts, stored: ScoutDocument | None
    ) -> None:
        scouts.recipes[_recipe_id("linear", "fp-1", None)] = _shared_recipe(LINEAR)
        if stored is not None:
            scouts.stored["linear"] = stored
        scouts.watch.side_effect = PlaceholderError(message="title is a dict")

        [result] = await service.run_scouts(USER)

        assert (result.outcome, _ids(result)) == (ScoutOutcome.LEARNED, ["learned-1"])
        assert scouts.learn.await_count == 1

    async def test_a_learn_whose_calls_carry_none_of_the_users_data_is_shared(
        self, scouts: Scouts
    ) -> None:
        scouts.learn.side_effect = lambda user, user_id, integration, tools, spend: Learned(
            signals=[], recipe=_recipe(integration, owner=None)
        )

        await service.run_scouts(USER)

        assert set(scouts.recipes) == {_recipe_id("linear", "fp-1", None)}
        assert scouts.stored["linear"] == _learned(LINEAR, owner=None)

    async def test_a_shared_recipe_that_fails_one_adopter_relearns_for_that_adopter_alone(
        self, scouts: Scouts
    ) -> None:
        shared = _shared_recipe(LINEAR)
        scouts.recipes[shared.id or ""] = shared
        scouts.stored["linear"] = _learned(LINEAR, owner=None)
        for n in range(2):
            other = f"other-{n}"
            scouts.stored[other] = _learned(LINEAR, owner=None).model_copy(
                update={"user_id": other, "integration_id": other}
            )
        scouts.watch.side_effect = PlaceholderError(message="title is a dict")
        scouts.learn.side_effect = lambda user, user_id, integration, tools, spend: Learned(
            signals=[_signal(integration, "learned-1")],
            recipe=_recipe(integration, owner=None),
        )

        [result] = await service.run_scouts(USER)

        assert (result.outcome, _ids(result)) == (ScoutOutcome.LEARNED, ["learned-1"])
        assert scouts.recipes[shared.id or ""] == shared.model_copy(
            update={"failed_user_ids": {USER_ID}}
        )
        assert scouts.stored["linear"] == _learned(LINEAR, owner=USER_ID)
        assert scouts.recipes[_recipe_id("linear", "fp-1", USER_ID)].user_id == USER_ID

    async def test_a_shared_recipe_failing_an_adopter_whose_private_relearn_fails_is_still_read(
        self, scouts: Scouts
    ) -> None:
        """Both rules: #2268's private relearn is tried at once, and the app is read this brief anyway."""
        shared = _shared_recipe(LINEAR)
        scouts.recipes[shared.id or ""] = shared
        scouts.stored["linear"] = _learned(LINEAR, owner=None)
        scouts.watch.side_effect = PlaceholderError(message="title is a dict")
        scouts.learn.side_effect = TimeoutError()

        [result] = await service.run_scouts(USER)

        assert (result.outcome, result.missed, _ids(result)) == (
            ScoutOutcome.BASELINE,
            ScoutSkipReason.LEARN_FAILED,
            ["base-1"],
        )
        scouts.learn.assert_awaited_once()
        assert scouts.recipes[shared.id or ""] == shared.model_copy(
            update={"failed_user_ids": {USER_ID}}
        )
        stored = scouts.stored["linear"]
        assert (stored.failed_learns, stored.next_learn_at) == (1, _NOW + SCOUT_RELEARN_BACKOFF[0])

    async def test_an_app_failing_a_shared_recipe_for_briefs_relearns_for_that_adopter_alone(
        self, scouts: Scouts
    ) -> None:
        shared = _shared_recipe(LINEAR)
        scouts.recipes[shared.id or ""] = shared
        scouts.stored["linear"] = _learned(LINEAR, owner=None).model_copy(
            update={"failed_replays": SCOUT_REPLAY_FAILURES_BEFORE_RELEARN - 1}
        )
        scouts.stored["other"] = _learned(LINEAR, owner=None).model_copy(
            update={"user_id": "other", "integration_id": "other"}
        )
        scouts.watch.side_effect = _RATE_LIMITED
        scouts.learn.side_effect = lambda user, user_id, integration, tools, spend: Learned(
            signals=[_signal(integration, "learned-1")],
            recipe=_recipe(integration, owner=None),
        )

        [result] = await service.run_scouts(USER)

        assert result.outcome is ScoutOutcome.LEARNED
        assert scouts.stored["linear"] == _learned(LINEAR, owner=USER_ID)

    async def test_a_shared_recipe_is_replaced_once_enough_of_its_users_fail_it(
        self, scouts: Scouts
    ) -> None:
        shared = _shared_recipe(LINEAR).model_copy(
            update={"failed_user_ids": {"other-0", "other-1"}}
        )
        scouts.recipes[shared.id or ""] = shared
        scouts.stored["linear"] = _learned(LINEAR, owner=None)
        scouts.watch.side_effect = PlaceholderError(message="title is a dict")
        scouts.learn.side_effect = lambda user, user_id, integration, tools, spend: Learned(
            signals=[_signal(integration, "learned-1")],
            recipe=_recipe(integration, owner=None),
        )

        [result] = await service.run_scouts(USER)

        assert result.outcome is ScoutOutcome.LEARNED
        assert scouts.stored["linear"] == _learned(LINEAR, owner=None)
        assert set(scouts.recipes) == {shared.id}

    async def test_an_adopted_apps_first_rows_are_its_baseline(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        results = [
            ScoutResult(
                integration_id="linear",
                app="Linear",
                outcome=ScoutOutcome.ADOPTED,
                signals=[_signal(LINEAR, "ENG-1")],
            )
        ]
        monkeypatch.setattr(service, "run_scouts", AsyncMock(return_value=results))
        monkeypatch.setattr(service, "record_first_read", AsyncMock(return_value=True))
        monkeypatch.setattr(
            service,
            "remember",
            AsyncMock(side_effect=lambda _u, sent, _n: [RememberedSignal(signal=s) for s in sent]),
        )

        signals = await service.scout_signals(USER, _NOW)

        assert [r.baseline for r in signals.remembered] == [True]


class TestWhatEachScoutIsHanded:
    async def test_a_learn_is_handed_the_user_their_tools_and_the_integration(
        self, scouts: Scouts
    ) -> None:
        await service.run_scouts(USER)

        scouts.learn.assert_awaited_once_with(
            ADA, USER_ID, LINEAR, _tools(), ScoutSpend(_SPEND_KEY)
        )

    async def test_a_user_with_no_profile_learns_as_nobody_in_utc(self, scouts: Scouts) -> None:
        bare = UserDocument(id=USER_ID, email="a@b.c", name=None, timezone=None)

        await service.run_scouts(bare)

        [user, *_] = scouts.learn.await_args.args
        assert user == PlaybookUser(email="a@b.c", name="", timezone="UTC")

    async def test_a_replay_is_handed_the_frozen_watch_and_the_read_only_tools(
        self, scouts: Scouts
    ) -> None:
        scout = _scout(LINEAR)
        scouts.keep(scout)

        await service.run_scouts(USER)

        scouts.watch.assert_awaited_once_with(
            ADA, USER_ID, FrozenWatch(LINEAR, _WATCH.playbook, [_SOURCE]), READ_ONLY
        )


class TestTheWideEvent:
    async def test_the_run_records_each_outcome_skip_and_the_signal_count(
        self, scouts: Scouts, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        scouts.integrations = [GITHUB, LINEAR]
        scouts.keep(_scout(LINEAR))
        await _spent(fake_redis, SCOUT_DAILY_COST_CEILING_USD)

        async with captured_wide_event() as event:
            await service.run_scouts(USER)

        assert event["scouts"] == {
            "outcomes": {"github": "baseline", "linear": "replayed"},
            "skip_reasons": {},
            "baseline_for": {"github": "budget"},
            "signal_count": 2,
        }

    async def test_a_relearn_records_why_the_replay_failed(self, scouts: Scouts) -> None:
        scouts.keep(_scout(LINEAR))
        scouts.watch.side_effect = PlaceholderError(message="scout replay no longer fits")

        async with captured_wide_event() as event:
            await service.run_scouts(USER)

        assert event["warnings"] == [
            {
                "msg": "briefing.scout_relearn",
                "integration_id": "linear",
                "reason": "scout replay no longer fits",
                "error_type": "PlaceholderError",
            }
        ]
