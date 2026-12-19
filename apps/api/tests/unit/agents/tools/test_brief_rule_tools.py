"""The chat tools a user sets, lists and removes their brief rules with, through the real tools."""

from unittest.mock import AsyncMock

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools import brief_rule_tools
from app.models.brief_preference_models import BriefAppPreferenceDocument, BriefPreferenceKind
from tests.factories import make_user_id

USER_ID = make_user_id()
CONFIG = RunnableConfig(metadata={"user_id": USER_ID})
RULE = BriefAppPreferenceDocument(
    id="a" * 24,
    user_id=USER_ID,
    integration_id="slack",
    kind=BriefPreferenceKind.ONLY,
    rule="DMs",
)


async def test_a_rule_the_user_says_is_saved_and_named_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = AsyncMock(return_value=RULE)
    monkeypatch.setattr(brief_rule_tools, "set_rule", saved)

    said = await brief_rule_tools.set_brief_rule.ainvoke(
        {"app": "Slack", "kind": "only", "rule": "DMs"}, CONFIG
    )

    saved.assert_awaited_once_with(USER_ID, "Slack", BriefPreferenceKind.ONLY, "DMs")
    assert said == f"Brief rule saved for Slack (only: DMs); id {'a' * 24}."


async def test_a_rule_is_removed_by_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    removed = AsyncMock(return_value=RULE)
    monkeypatch.setattr(brief_rule_tools, "remove_rule", removed)

    said = await brief_rule_tools.remove_brief_rule.ainvoke({"rule_id": "a" * 24}, CONFIG)

    removed.assert_awaited_once_with(USER_ID, "a" * 24)
    assert said == "Brief rule removed (only: DMs)."


async def test_the_rules_are_listed_with_their_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    hidden = RULE.model_copy(
        update={"id": "b" * 24, "kind": BriefPreferenceKind.HIDE, "rule": "bots"}
    )
    rules_of = AsyncMock(return_value=[RULE, hidden])
    monkeypatch.setattr(brief_rule_tools, "rules_of", rules_of)

    said = await brief_rule_tools.list_brief_rules.ainvoke({}, CONFIG)

    rules_of.assert_awaited_once_with(USER_ID)
    assert said == f"- {'a' * 24}: slack only: DMs\n- {'b' * 24}: slack hide: bots"


async def test_no_rules_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brief_rule_tools, "rules_of", AsyncMock(return_value=[]))

    assert await brief_rule_tools.list_brief_rules.ainvoke({}, CONFIG) == "No brief rules set."


async def test_listing_needs_a_user() -> None:
    said = await brief_rule_tools.list_brief_rules.ainvoke({}, RunnableConfig(metadata={}))

    assert said == "Error: user authentication required."
