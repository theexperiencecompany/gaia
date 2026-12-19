import pytest

from app.config import oauth_config
from app.db.repositories.integrations import integration_repository
from app.services.integrations import catalogue
from app.services.integrations.catalogue import load_integration_catalogue

pytestmark = pytest.mark.unit


async def test_every_id_is_registered_after_both_toolkit_layers_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    registered: list[object] = []

    async def load_instance() -> None:
        calls.append("instance")

    async def load_user() -> None:
        calls.append("user")

    async def register(integrations: object) -> None:
        calls.append("register")
        registered.append(integrations)

    monkeypatch.setattr(catalogue, "load_instance_toolkits", load_instance)
    monkeypatch.setattr(catalogue, "load_user_toolkits", load_user)
    monkeypatch.setattr(integration_repository, "register_platform", register)

    await load_integration_catalogue()

    assert calls == ["instance", "user", "register"]
    assert registered == [oauth_config.known_integrations()]
