from unittest.mock import AsyncMock, patch

from fakeredis.aioredis import FakeRedis
import pytest

from app.config import oauth_config
from app.config.settings import settings
from app.services.composio.app_details import app_details
from app.services.integrations import catalogue, catalogue_sync
from app.services.integrations.catalogue import load_integration_catalogue

pytestmark = pytest.mark.unit


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    for name in ("load_instance_toolkits", "load_user_toolkits", "sync_catalogue"):
        monkeypatch.setattr(
            catalogue, name, AsyncMock(side_effect=lambda name=name: seen.append(name))
        )
    return seen


@pytest.mark.parametrize(
    ("env", "steps"),
    [
        ("development", ["load_instance_toolkits", "load_user_toolkits", "sync_catalogue"]),
        ("production", ["load_instance_toolkits", "load_user_toolkits"]),
    ],
)
async def test_only_a_development_boot_writes_app_rows(
    calls: list[str], monkeypatch: pytest.MonkeyPatch, env: str, steps: list[str]
) -> None:
    monkeypatch.setattr(settings, "ENV", env)

    await load_integration_catalogue()

    assert calls == steps


def test_every_app_a_user_could_add_has_exactly_one_row() -> None:
    ids = [app.integration_id for app in catalogue_sync.catalogue_apps()]

    assert len(ids) == len(set(ids))
    assert {i.id for i in oauth_config.known_integrations()} <= set(ids)
    assert set(app_details()) <= set(ids)


def test_every_written_page_belongs_to_an_app_and_says_what_it_is() -> None:
    ids = {app.integration_id for app in catalogue_sync.catalogue_apps()}
    pages = catalogue_sync.read_pages()

    assert len(pages) > 2000
    assert set(pages) - ids == set()
    assert [i for i, page in pages.items() if not (page.headline and page.intro)] == []


@pytest.mark.parametrize(
    ("app_id", "icon"),
    [
        ("alfredcamera-mcp", "/images/apps/alfredcamera-mcp.webp"),
        ("44api", "/images/apps/44api.webp"),
        ("copper", "https://logos.composio.dev/api/copper"),
    ],
    ids=["a company's server", "Composio's with our logo", "Composio's with its own"],
)
def test_an_apps_row_holds_its_logo_and_its_page(app_id: str, icon: str) -> None:
    app = next(a for a in catalogue_sync.catalogue_apps() if a.integration_id == app_id)

    assert app.icon_url == icon
    assert app.content is not None
    assert app.content == catalogue_sync.read_pages()[app_id]


@pytest.mark.parametrize(("written", "kept"), [(0, 1), (3, 0)])
async def test_a_release_that_changes_an_app_clears_the_cached_marketplace_answers(
    fake_redis: FakeRedis, written: int, kept: int
) -> None:
    await fake_redis.set("marketplace:page:hives", "old")
    with patch.object(
        catalogue_sync.integration_repository, "sync_platform", AsyncMock(return_value=written)
    ):
        assert await catalogue_sync.sync_catalogue() == written

    assert await fake_redis.exists("marketplace:page:hives") == kept
