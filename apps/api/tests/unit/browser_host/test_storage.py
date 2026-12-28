"""A context's storage_state in and out: the restore script and the cookie shapes.

The round trip through a live session is in test_host.py; this pins what
that cannot see: the restore script only writes absent keys on its own origin,
and a saved value can never break out of the literal it is embedded in.
"""

from __future__ import annotations

import json
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

from playwright.sync_api import StorageStateCookie
import pytest

from app.browser_host import storage
from app.browser_host.storage import (
    _cdp_cookie_to_storage_state,
    _storage_state_cookie_to_cdp,
    add_login,
    build_local_storage_restore_js,
    seed_storage_state,
)
from app.browser_host.storage_state_types import LocalStorageEntry
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit

_ORIGIN = "https://example.com"


def test_the_restore_writes_only_absent_keys_and_only_on_its_origin() -> None:
    js = build_local_storage_restore_js(_ORIGIN, [{"name": "token", "value": "abc"}])

    assert js == (
        '(() => { if (location.origin !== "https://example.com") return;'
        ' const entries = [{"name": "token", "value": "abc"}];'
        " for (const e of entries) {"
        " if (localStorage.getItem(e.name) === null) localStorage.setItem(e.name, e.value); } })()"
    )


def test_a_hostile_saved_value_stays_inside_its_literal() -> None:
    hostile: list[LocalStorageEntry] = [
        {"name": 'x"); alert(1); ("', "value": "</script><script>alert(2)</script>"}
    ]

    js = build_local_storage_restore_js('https://a.example"); alert(3); ("', hostile)

    assert f"const entries = {json.dumps(hostile)};" in js
    assert "alert(1); (" not in js.replace(json.dumps(hostile), "")


def test_a_saved_cookie_reaches_cdp_with_defaults_for_what_it_omits() -> None:
    sent = _storage_state_cookie_to_cdp({"name": "a", "value": "1", "domain": "x.com"})

    assert sent == {
        "name": "a",
        "value": "1",
        "domain": "x.com",
        "path": "/",
        "secure": False,
        "httpOnly": False,
    }


def test_a_saved_cookie_keeps_the_fields_it_carries() -> None:
    sent = _storage_state_cookie_to_cdp(
        {
            "name": "a",
            "value": "1",
            "domain": "x.com",
            "path": "/app",
            "secure": True,
            "httpOnly": True,
        }
    )

    assert (sent["path"], sent["secure"], sent["httpOnly"]) == ("/app", True, True)


def test_a_session_cookie_is_seeded_without_an_expiry_and_a_real_one_with_it() -> None:
    session_cookie = _storage_state_cookie_to_cdp(
        {"name": "a", "value": "1", "domain": "x.com", "expires": -1, "sameSite": "Strict"}
    )
    zero = _storage_state_cookie_to_cdp(
        {"name": "a", "value": "1", "domain": "x.com", "expires": 0}
    )
    lasting = _storage_state_cookie_to_cdp(
        {"name": "a", "value": "1", "domain": "x.com", "expires": 1_900_000_000}
    )
    first_second = _storage_state_cookie_to_cdp(
        {"name": "a", "value": "1", "domain": "x.com", "expires": 1}
    )

    assert "expires" not in session_cookie
    assert "expires" not in zero
    assert first_second["expires"] == 1
    assert session_cookie["sameSite"] == "Strict"
    assert lasting["expires"] == 1_900_000_000


def test_an_engine_cookie_is_saved_in_storage_state_shape() -> None:
    cookie = {
        "name": "sid",
        "value": "v",
        "domain": ".x.com",
        "path": "/p",
        "expires": 5.0,
        "httpOnly": True,
        "secure": True,
        "size": 4,
    }

    saved = _cdp_cookie_to_storage_state(cookie)

    assert saved == {
        "name": "sid",
        "value": "v",
        "domain": ".x.com",
        "path": "/p",
        "expires": 5.0,
        "httpOnly": True,
        "secure": True,
    }
    assert _cdp_cookie_to_storage_state({**cookie, "sameSite": "None"})["sameSite"] == "None"


@pytest.mark.parametrize(
    ("entries", "kept"),
    [([{"name": "k", "value": "v"}], [{"name": "k", "value": "v"}]), ("junk", [])],
)
async def test_a_pages_local_storage_is_kept_only_when_it_is_a_list(
    entries: object, kept: list[dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    read = AsyncMock(return_value={"origin": _ORIGIN, "localStorage": entries})
    monkeypatch.setattr(storage, "_read_page_storage", read)

    state = await storage._page_origin(MagicMock(), "target", ("target", "session"))

    assert state == {"origin": _ORIGIN, "localStorage": kept}


async def test_a_login_added_to_a_session_in_use_is_in_place_before_its_page_opens() -> None:
    mux = FakeMux()
    cookie: StorageStateCookie = {"name": "sid", "value": "1", "domain": ".x.com"}

    await add_login(
        cast(Any, mux), "ctx", "page", "https://x.com/", {"cookies": [cookie], "origins": []}
    )

    assert mux.methods == ["Storage.setCookies", "Page.navigate"]
    assert mux.calls[0] == (
        "Storage.setCookies",
        {
            "browserContextId": "ctx",
            "cookies": [
                {
                    "name": "sid",
                    "value": "1",
                    "domain": ".x.com",
                    "path": "/",
                    "secure": False,
                    "httpOnly": False,
                }
            ],
        },
        None,
    )
    assert mux.calls[1] == ("Page.navigate", {"url": "https://x.com/"}, "page")


async def test_a_logins_local_storage_replaces_what_the_page_held_and_is_loaded_with() -> None:
    mux = FakeMux()
    entries: list[LocalStorageEntry] = [{"name": "token", "value": "new"}]

    await add_login(
        cast(Any, mux),
        "ctx",
        "page",
        f"{_ORIGIN}/",
        {"cookies": [], "origins": [{"origin": _ORIGIN, "localStorage": entries}]},
    )

    assert mux.methods == ["Page.navigate", "Runtime.evaluate", "Page.reload"]
    [written] = mux.params_for("Runtime.evaluate")
    assert written == {
        "expression": (
            '(() => { if (location.origin !== "https://example.com") return;'
            f" const entries = {json.dumps(entries)};"
            " for (const e of entries) { localStorage.setItem(e.name, e.value); } })()"
        )
    }


async def test_a_new_sessions_saved_cookies_go_into_its_own_context() -> None:
    mux = FakeMux()
    cookie: StorageStateCookie = {"name": "sid", "value": "1", "domain": ".x.com"}

    await seed_storage_state(cast(Any, mux), "ctx", "page", {"cookies": [cookie]})

    [sent] = mux.params_for("Storage.setCookies")
    assert sent is not None and sent["browserContextId"] == "ctx"
