"""The rules a user sets in chat for how the brief reads their apps, and where each one bites."""

from unittest.mock import AsyncMock

import pytest
from tests.factories import make_user_id
from tests.helpers import present

from app.constants.scouts import SCOUTS_REFRESHED_KEY
from app.db.redis import redis_cache
from app.db.repositories.brief_preferences import brief_preferences_repository
from app.db.repositories.scouts import scouts_repository
from app.models.brief_preference_models import BriefAppPreferenceDocument, BriefPreferenceKind
from app.models.scout_models import RememberedSignal, Signal
from app.services.briefing import preferences
from app.services.briefing.preferences import (
    composer_rules,
    learn_rules,
    retire_changed_dismissals,
    set_rule,
    without_dismissed,
)
from app.services.briefing.scouts.tools import ScoutIntegration
from app.utils.errors import AppError

USER_ID = make_user_id()


def _rule(kind: BriefPreferenceKind, rule: str, app: str = "todoist") -> BriefAppPreferenceDocument:
    return BriefAppPreferenceDocument(user_id=USER_ID, integration_id=app, kind=kind, rule=rule)


def _item(title: str, *, moved: bool = False) -> RememberedSignal:
    signal = Signal(
        integration_id="todoist", app="Todoist", external_id=title, kind="task", title=title
    )
    return RememberedSignal(signal=signal, previous_state="open" if moved else None)


class TestDismiss:
    def test_an_item_the_user_said_is_handled_never_shows_again(self) -> None:
        """The YC application sat open since Jul 27 in every brief; the user had no way to say done."""
        rules = [_rule(BriefPreferenceKind.DISMISS, "Y Combinator application")]

        kept = without_dismissed(
            [_item("Submit Y Combinator application"), _item("Pay rent")], rules
        )

        assert [i.signal.title for i in kept] == ["Pay rent"]

    def test_the_users_own_words_for_an_item_dismiss_it(self) -> None:
        """Dec 19 on Telegram the rule was saved as "Y Combinator application task"; the title has no "task"."""
        rules = [_rule(BriefPreferenceKind.DISMISS, "Y Combinator application task")]

        kept = without_dismissed([_item("Submit Y Combinator application")], rules)

        assert kept == []

    def test_a_dismissed_item_that_changes_comes_back(self) -> None:
        rules = [_rule(BriefPreferenceKind.DISMISS, "Y Combinator application")]

        kept = without_dismissed([_item("Submit Y Combinator application", moved=True)], rules)

        assert len(kept) == 1

    def test_words_that_are_the_whole_title_dismiss_it(self) -> None:
        rules = [_rule(BriefPreferenceKind.DISMISS, "pay rent")]

        assert without_dismissed([_item("Pay rent")], rules) == []

    def test_a_dismiss_for_another_app_leaves_this_one_alone(self) -> None:
        rules = [_rule(BriefPreferenceKind.DISMISS, "rent", app="linear")]

        assert len(without_dismissed([_item("Pay rent")], rules)) == 1


async def test_an_item_that_changes_after_its_dismissal_retires_the_dismissal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2354 review: a changed item came back for one read, then the old dismissal hid it again."""
    changed = _rule(BriefPreferenceKind.DISMISS, "YC application").model_copy(
        update={"id": "a" * 24}
    )
    other = _rule(BriefPreferenceKind.DISMISS, "rent").model_copy(update={"id": "b" * 24})
    removed = AsyncMock(return_value=True)
    monkeypatch.setattr(brief_preferences_repository, "remove", removed)
    remembered = [_item("Submit YC application", moved=True), _item("Pay rent")]

    live = await retire_changed_dismissals(USER_ID, remembered, [changed, other])

    assert live == [other]
    removed.assert_awaited_once_with(USER_ID, "a" * 24)
    assert without_dismissed([_item("Submit YC application")], live) != []


def test_the_learn_follows_its_apps_rules_and_the_composer_reads_them_all() -> None:
    rules = [
        _rule(BriefPreferenceKind.ONLY, "DMs", app="slack"),
        _rule(BriefPreferenceKind.HIDE, "deploy notifications", app="vercel"),
        _rule(BriefPreferenceKind.DISMISS, "rent", app="slack"),
    ]

    assert learn_rules(rules, "slack") == ["only: DMs"]
    assert composer_rules(rules, {"slack": "Slack"}) == [
        "Slack: only DMs",
        "vercel: hide deploy notifications",
    ]


@pytest.fixture
def apps(monkeypatch: pytest.MonkeyPatch, fake_redis: object) -> tuple[AsyncMock, AsyncMock]:
    connected = [ScoutIntegration("slack", "Slack"), ScoutIntegration("linear", "Linear")]
    monkeypatch.setattr(preferences, "scout_integrations", AsyncMock(return_value=connected))
    created = AsyncMock(side_effect=lambda doc: doc.model_copy(update={"id": "a" * 24}))
    dropped = AsyncMock(return_value=1)
    monkeypatch.setattr(brief_preferences_repository, "create", created)
    monkeypatch.setattr(scouts_repository, "delete_for", dropped)
    return created, dropped


async def test_a_reading_rule_relearns_its_app_at_the_next_prep(
    apps: tuple[AsyncMock, AsyncMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    created, dropped = apps
    connected = AsyncMock(return_value=[ScoutIntegration("slack", "Slack")])
    monkeypatch.setattr(preferences, "scout_integrations", connected)

    stored = await set_rule(USER_ID, "slack", BriefPreferenceKind.ONLY, "DMs")

    assert (stored.integration_id, stored.kind, stored.rule) == (
        "slack",
        BriefPreferenceKind.ONLY,
        "DMs",
    )
    dropped.assert_awaited_once_with(USER_ID, "slack")
    connected.assert_awaited_once_with(USER_ID)


async def test_a_dismiss_never_relearns(apps: tuple[AsyncMock, AsyncMock]) -> None:
    _created, dropped = apps

    await set_rule(USER_ID, "Slack", BriefPreferenceKind.DISMISS, "the standup thread")

    dropped.assert_not_awaited()


async def test_an_app_the_user_has_not_connected_is_refused_naming_the_ones_they_have(
    apps: tuple[AsyncMock, AsyncMock],
) -> None:
    with pytest.raises(AppError, match="no connected app is called Vercel") as refused:
        await set_rule(USER_ID, "Vercel", BriefPreferenceKind.HIDE, "deploys")

    assert (refused.value.why, refused.value.fix, refused.value.status_code) == (
        "the user's connected apps are Slack, Linear",
        "name one of those apps",
        404,
    )


async def test_a_user_with_no_apps_is_told_they_have_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(preferences, "scout_integrations", AsyncMock(return_value=[]))

    with pytest.raises(AppError) as refused:
        await set_rule(USER_ID, "Slack", BriefPreferenceKind.HIDE, "bots")

    assert refused.value.why == "the user's connected apps are none"


async def test_a_reading_rule_drops_the_results_refreshed_before_it(
    apps: tuple[AsyncMock, AsyncMock],
) -> None:
    """#2354 review: a hide rule saved after the hourly refresh missed the brief that refresh fed."""
    key = SCOUTS_REFRESHED_KEY.format(user_id=USER_ID)
    await present(redis_cache.redis).set(key, "{}")

    await set_rule(USER_ID, "Slack", BriefPreferenceKind.HIDE, "bots")

    assert await present(redis_cache.redis).get(key) is None


async def test_a_reading_rule_with_redis_down_fails_loud_saying_what_it_cost(
    apps: tuple[AsyncMock, AsyncMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(redis_cache, "redis", None)

    with pytest.raises(AppError) as refused:
        await set_rule(USER_ID, "Slack", BriefPreferenceKind.HIDE, "bots")

    assert (refused.value.message, refused.value.why, refused.value.fix) == (
        "the refreshed scout results could not be dropped for the new rule",
        "Redis is unavailable",
        "restore Redis; the next brief runs its scouts itself",
    )
