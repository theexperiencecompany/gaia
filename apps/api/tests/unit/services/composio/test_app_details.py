"""GAIA's own names, categories and descriptions for Composio's apps."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis
import pytest

from app.constants.integrations import IntegrationCategory
from app.services.composio import app_details as details_module, toolkit_catalog
from app.services.composio.app_details import AppDetails, app_details

LONGEST_DESCRIPTION = 90


def _listed(slug: str, name: str) -> SimpleNamespace:
    """Return a toolkit as Composio's list call does."""
    return SimpleNamespace(
        slug=slug,
        name=name,
        auth_schemes=["OAUTH2"],
        composio_managed_auth_schemes=["OAUTH2"],
        no_auth=False,
        is_local_toolkit=False,
        meta=SimpleNamespace(
            description="Composio's words",
            logo="",
            categories=[SimpleNamespace(name="crm")],
            tools_count=1,
            triggers_count=0,
        ),
    )


def test_every_app_is_described_in_one_short_line() -> None:
    details = app_details()

    assert len(details) > 2000
    assert {
        slug: d.description
        for slug, d in details.items()
        if not d.name.strip() or not d.description or len(d.description) > LONGEST_DESCRIPTION
    } == {}


def test_a_line_of_the_file_is_one_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "apps.jsonl"
    line = ["acme", "Acmé", "sales", "Find orders"]
    file.write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
    monkeypatch.setattr(details_module, "_DETAILS_FILE", file)

    app_details.cache_clear()
    try:
        assert app_details() == {
            "acme": AppDetails("Acmé", IntegrationCategory.SALES, "Find orders")
        }
    finally:
        app_details.cache_clear()


async def test_gaias_words_replace_composios_and_an_app_it_does_not_know_keeps_them(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    items = [_listed("ZENDESK", "zendesk"), _listed("BRAND_NEW", "Brand New")]
    service = SimpleNamespace(list_toolkits=AsyncMock(return_value=items))
    monkeypatch.setattr(toolkit_catalog, "get_composio_service", lambda: service)

    zendesk, new = await toolkit_catalog.cached_toolkits()

    assert (zendesk.name, toolkit_catalog.primary_category(zendesk)) == (
        "Zendesk",
        IntegrationCategory.SUPPORT,
    )
    assert zendesk.description == app_details()["zendesk"].description
    assert (new.name, new.description, toolkit_catalog.primary_category(new)) == (
        "Brand New",
        "Composio's words",
        IntegrationCategory.SALES,
    )
