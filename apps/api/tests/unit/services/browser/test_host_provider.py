"""Which host a new live browser opens on, per provider."""

import re

import pytest

from app.config.settings import settings
from app.constants.browser import BrowserProvider
from app.services.browser.host_provider import new_session_host_url


@pytest.mark.parametrize(
    ("chrome", "expected"),
    [("http://chrome-host", "http://chrome-host"), ("", "http://primary-host")],
)
def test_local_opens_on_the_chrome_host_when_one_is_set_else_on_the_primary(
    monkeypatch: pytest.MonkeyPatch, chrome: str, expected: str
) -> None:
    monkeypatch.setattr(settings, "LIVE_BROWSER_PROVIDER", BrowserProvider.LOCAL)
    monkeypatch.setattr(settings, "BROWSER_CHROME_HOST_URL", chrome)
    monkeypatch.setattr(settings, "BROWSER_HOST_URL", "http://primary-host")

    assert new_session_host_url() == expected


@pytest.mark.parametrize("origin", ["https://browsers.test/X", "https://browsers.test/X/"])
def test_cloudflare_gives_each_session_a_container_address_of_its_own(
    monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    monkeypatch.setattr(settings, "LIVE_BROWSER_PROVIDER", BrowserProvider.CLOUDFLARE)
    monkeypatch.setattr(settings, "BROWSER_CONTAINERS_URL", origin)

    first, second = new_session_host_url(), new_session_host_url()

    assert first != second
    # The Worker routes exactly this shape (HOST_ROUTE in apps/browser-host-worker).
    assert re.fullmatch(r"https://browsers\.test/X/hosts/[0-9a-f]{32}", first)
