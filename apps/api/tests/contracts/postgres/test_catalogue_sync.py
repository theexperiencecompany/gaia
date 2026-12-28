"""The app catalogue on real Postgres: a release writes what changed, and never a user's own integration."""

from __future__ import annotations

import pytest

from app.db.repositories.integrations import integration_repository as repo
from app.models.integration_models import CatalogueApp, Integration
from app.models.mcp_config import MCPConfig
from app.models.oauth_models import IntegrationContent

pytestmark = pytest.mark.usefixtures("pg_engine")

PAGE = IntegrationContent(headline="Know your hives", intro="HiveTracks keeps hive records.")


def _app(app_id: str, **changes: object) -> CatalogueApp:
    fields: dict[str, object] = {
        "integration_id": app_id,
        "name": app_id.title(),
        "description": "",
        "category": "other",
        "managed_by": "composio",
    }
    return CatalogueApp.model_validate({**fields, **changes})


async def test_only_new_and_changed_apps_are_written() -> None:
    apps = [_app("hives", content=PAGE), _app("bees")]

    assert await repo.sync_platform(apps) == 2
    assert await repo.sync_platform(apps) == 0
    assert await repo.sync_platform([apps[0], _app("bees", name="Bees!")]) == 1


async def test_a_page_is_read_back_and_listed_and_goes_when_the_release_drops_it() -> None:
    await repo.sync_platform([_app("hives", content=PAGE), _app("bees")])

    assert await repo.page_content("hives") == PAGE
    assert await repo.page_content("bees") is None
    assert [p.integration_id for p in await repo.written_pages() if p.integration_id == "hives"]

    await repo.sync_platform([_app("hives")])

    assert await repo.page_content("hives") is None


async def test_a_users_integration_with_the_same_id_is_left_alone() -> None:
    await repo.create(
        Integration(
            integration_id="hives",
            name="Mine",
            description="",
            category="other",
            managed_by="mcp",
            mcp_config=MCPConfig(server_url="https://mine.test/mcp", requires_auth=False),
        )
    )

    assert await repo.sync_platform([_app("hives", content=PAGE)]) == 0

    mine = await repo.get_custom("hives")
    assert mine is not None and mine.name == "Mine"
