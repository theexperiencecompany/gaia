"""A login made elsewhere, added to a browser that is already open, on real Chromium.

Only the engine can say whether a cookie it is handed mid-session is sent with the very
next page, which is the whole of signing in on a phone.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass
import ssl

import httpx
import pytest
import pytest_asyncio

from app.constants.browser import BROWSER_HOST_KEY_HEADER, BrowserEngine
from tests.integration.real.browser._stack.fixture_site import (
    LOCAL_FIXTURE_HOST,
    LOGIN_PASSWORD,
    LOGIN_USER,
    FixtureSite,
)
from tests.integration.real.browser._stack.processes import browser_host
from tests.integration.real.browser._stack.stack import required_binary
from tests.integration.real.browser._stack.tls import issue

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

_KEY = "site-login-test-key"


@dataclass(frozen=True, slots=True)
class _SignedOut:
    """An open session signed in nowhere, and a site with a login wall."""

    host: httpx.AsyncClient
    session_id: str
    site: FixtureSite
    #: Trusts the site's own test certificate.
    trusted: ssl.SSLContext


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def signed_out(
    tmp_path_factory: pytest.TempPathFactory,
) -> AsyncGenerator[_SignedOut]:
    directory = tmp_path_factory.mktemp("site-login")
    tls = issue(directory, LOCAL_FIXTURE_HOST)
    site = FixtureSite(host=LOCAL_FIXTURE_HOST)
    # Its ports, which the host is told to allow, are picked as it starts.
    await site.start(tls)
    chrome = browser_host(
        BrowserEngine.CHROMIUM,
        required_binary("CHROMIUM_BIN", "google-chrome"),
        _KEY,
        (site.origins, tls.ca_file),
        directory,
    )
    chrome.process.start()
    try:
        await chrome.wait_ready()
        async with httpx.AsyncClient(
            base_url=chrome.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=60
        ) as host:
            session = (await host.post("/sessions", json={})).raise_for_status().json()
            yield _SignedOut(
                host,
                session["session_id"],
                site,
                ssl.create_default_context(cafile=str(tls.ca_file)),
            )
    finally:
        chrome.process.stop()
        await site.stop()


async def _login_made_elsewhere(
    site: FixtureSite, trusted: ssl.SSLContext
) -> list[dict[str, object]]:
    async with httpx.AsyncClient(verify=trusted) as phone:
        await phone.post(
            f"{site.a}/authenticate", data={"username": LOGIN_USER, "password": LOGIN_PASSWORD}
        )
        return [
            {
                "name": cookie.name,
                "value": cookie.value,
                "domain": LOCAL_FIXTURE_HOST,
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
            for cookie in phone.cookies.jar
        ]


async def _page(host: httpx.AsyncClient, session_id: str) -> str:
    return (await host.get(f"/sessions/{session_id}/load")).raise_for_status().json()["url"]


async def test_an_open_browser_passes_a_login_wall_with_a_login_made_elsewhere(
    signed_out: _SignedOut,
) -> None:
    host, session_id, site = signed_out.host, signed_out.session_id, signed_out.site
    secure = f"{site.a}/secure"
    login: dict[str, object] = {
        "url": secure,
        "storage_state": {"cookies": [], "origins": []},
    }
    (await host.post(f"/sessions/{session_id}/login", json=login)).raise_for_status()
    assert await _page(host, session_id) == f"{site.a}/login"

    login["storage_state"] = {
        "cookies": await _login_made_elsewhere(site, signed_out.trusted),
        "origins": [{"origin": site.a, "localStorage": [{"name": "seen", "value": "yes"}]}],
    }
    (await host.post(f"/sessions/{session_id}/login", json=login)).raise_for_status()

    assert await _page(host, session_id) == secure
    state = (await host.get(f"/sessions/{session_id}/storage-state")).raise_for_status().json()
    [origin] = state["storage_state"]["origins"]
    assert {"name": "seen", "value": "yes"} in origin["localStorage"]
