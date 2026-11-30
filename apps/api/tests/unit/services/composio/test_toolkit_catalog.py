"""Ranking and exact lookup over Composio's cached toolkit catalog."""

from unittest.mock import AsyncMock

import pytest

from app.schemas.integrations.composio_setup import ComposioToolkit
from app.services.composio import toolkit_catalog
from app.services.composio.toolkit_catalog import search_toolkits


def _toolkit(
    slug: str, name: str, description: str = "x", categories: list[str] | None = None
) -> ComposioToolkit:
    return ComposioToolkit(
        slug=slug,
        name=name,
        description=description,
        logo=None,
        categories=categories or [],
        auth_schemes=["OAUTH2"],
        composio_managed=True,
        no_auth=False,
        tools_count=1,
        triggers_count=0,
    )


SPLITWISE = _toolkit("splitwise", "Splitwise", "Track expenses and split bills with friends")
SHARED_DRIVE = _toolkit("shared_drive", "Shared Drive", "Shared files for your team")
LEDGER = _toolkit("ledger", "Ledger", "Shared household expense book")
CRM_NAMED = _toolkit("crmhub", "CRM Hub")
CRM_DESCRIBED = _toolkit("zeta", "Zeta", "Talks to your CRM")
UNRELATED = _toolkit("weather", "Weather", "Forecasts")


@pytest.mark.regression
def test_a_multi_word_need_finds_an_app_covering_only_some_of_its_words() -> None:
    found = search_toolkits([SHARED_DRIVE, SPLITWISE], "shared expense tracking", None)

    assert SPLITWISE.slug in [t.slug for t in found]


def test_the_app_covering_more_keywords_outranks_one_matching_a_generic_word() -> None:
    found = search_toolkits([SHARED_DRIVE, LEDGER], "shared expense", None)

    assert [t.slug for t in found] == ["ledger", "shared_drive"]


def test_a_whole_phrase_hit_outranks_a_toolkit_covering_every_keyword() -> None:
    phrase_hit = _toolkit("zzz", "Zzz", "Great for shared expense reports")

    found = search_toolkits([LEDGER, phrase_hit], "shared expense", None)

    assert [t.slug for t in found] == ["zzz", "ledger"]


def test_phrase_tiers_keep_their_order_for_a_single_word() -> None:
    found = search_toolkits([CRM_DESCRIBED, CRM_NAMED, UNRELATED], "crm", None)

    assert [t.slug for t in found] == ["crmhub", "zeta"]


def test_a_toolkit_covering_no_keyword_is_dropped() -> None:
    assert search_toolkits([UNRELATED], "shared expense", None) == []


def test_equal_coverage_keeps_catalog_order() -> None:
    first = _toolkit("aaa", "Aaa", "expense")
    second = _toolkit("bbb", "Bbb", "shared")

    found = search_toolkits([second, first], "shared expense", None)

    assert [t.slug for t in found] == ["bbb", "aaa"]


@pytest.fixture
def catalog(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    cached = AsyncMock(return_value=[_toolkit("googlecalendar", "Google Calendar"), SPLITWISE])
    monkeypatch.setattr(toolkit_catalog, "cached_toolkits", cached)
    return cached


@pytest.mark.parametrize(
    "name", ["googlecalendar", "Google Calendar", "GOOGLE_CALENDAR", "google-calendar"]
)
async def test_find_toolkit_ignores_case_and_separators(catalog: AsyncMock, name: str) -> None:
    found = await toolkit_catalog.find_toolkit(name)

    assert found is not None
    assert found.slug == "googlecalendar"


@pytest.mark.parametrize("name", ["calendar", "google", "", "  -_ "])
async def test_find_toolkit_requires_an_exact_match(catalog: AsyncMock, name: str) -> None:
    assert await toolkit_catalog.find_toolkit(name) is None


def test_a_plural_keyword_matches_the_singular_in_the_toolkits_text() -> None:
    found = search_toolkits([SHARED_DRIVE, LEDGER], "shared expenses", None)

    assert [t.slug for t in found] == ["ledger", "shared_drive"]


def test_a_keyword_is_not_matched_by_the_text_between_categories() -> None:
    two_categories = _toolkit("crmhub", "CRM Hub", categories=["sales", "marketing"])

    assert search_toolkits([two_categories], "xx", None) == []


def test_a_toolkit_name_normalizes_to_its_lowercase_alphanumerics() -> None:
    assert toolkit_catalog._normalize_toolkit_name("Google_Calendar 2") == "googlecalendar2"
