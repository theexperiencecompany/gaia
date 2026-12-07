"""Whether a deployment can run the connected-apps authorization server, and at which URLs."""

from collections.abc import Iterator

import pytest

from app.config import connected_apps
from app.config.connected_apps import authorization_server_addresses
from app.config.settings import settings

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def fresh_addresses() -> Iterator[None]:
    authorization_server_addresses.cache_clear()
    yield
    authorization_server_addresses.cache_clear()


def _host(
    monkeypatch: pytest.MonkeyPatch, host: str, frontend: str = "https://app.example"
) -> None:
    monkeypatch.setattr(settings, "HOST", host)
    monkeypatch.setattr(settings, "FRONTEND_URL", frontend)


class TestAuthorizationServerAddresses:
    def test_an_https_host_serves_every_url_the_apps_discover(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _host(monkeypatch, "https://api.example", "https://app.example")

        addresses = authorization_server_addresses()

        assert addresses is not None
        assert str(addresses.issuer) == "https://api.example/"
        assert str(addresses.resource) == "https://api.example/mcp"
        assert (
            str(addresses.resource_metadata)
            == "https://api.example/.well-known/oauth-protected-resource/mcp"
        )
        assert addresses.consent_page == "https://app.example/connected-apps/consent"

    def test_plain_http_on_localhost_is_an_issuer_for_development(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _host(monkeypatch, "http://localhost:8000")

        addresses = authorization_server_addresses()

        assert addresses is not None
        assert str(addresses.resource) == "http://localhost:8000/mcp"

    def test_plain_http_on_an_address_cannot_issue_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _host(monkeypatch, "http://192.168.1.20:8000")

        assert authorization_server_addresses() is None

    def test_the_refusal_names_the_fix_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _host(monkeypatch, "http://gaia.lan")
        warnings: list[str] = []
        monkeypatch.setattr(
            connected_apps.log, "warning", lambda message, **fields: warnings.append(message)
        )

        authorization_server_addresses()
        authorization_server_addresses()

        assert len(warnings) == 1
        assert "https" in warnings[0]
