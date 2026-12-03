"""A secret's value goes only into the input that types it on its own site; everything else naming one types nothing."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.browser.native.driver.secret_guard import focused_url, secret_refusal
from app.services.browser.native.driver.session import GaiaBrowserSession

pytestmark = pytest.mark.unit

SECRETS: dict[str, str | dict[str, str]] = {"https://example.test": {"password": "hunter2"}}
BOTH = {"index": 3, "text": "<secret>user</secret> <secret>password</secret>"}


def _session(monkeypatch: pytest.MonkeyPatch, url: str | None) -> GaiaBrowserSession:
    session = GaiaBrowserSession(cdp_url="ws://host.test/x", user_id=None, fortress=False)
    session.agent_focus_target_id = "tab-1" if url else None
    tabs = {"tab-1": SimpleNamespace(url=url)}
    monkeypatch.setattr(session, "session_manager", SimpleNamespace(get_target=tabs.get))
    return session


def test_the_focused_url_is_the_tab_browser_use_fills_secrets_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    focused = _session(monkeypatch, "https://example.test/login")
    assert focused_url(focused) == "https://example.test/login"
    assert focused_url(_session(monkeypatch, None)) is None


def test_an_input_of_a_secret_on_its_own_site_may_type_it() -> None:
    text = {"index": 3, "text": "<secret>password</secret>"}

    assert secret_refusal("input", text, SECRETS, "https://example.test/login") is None


def test_a_typing_action_naming_a_secret_it_cannot_fill_is_refused() -> None:
    off_site = secret_refusal("input", BOTH, SECRETS, "https://evil.test/")
    no_tab = secret_refusal("input", BOTH, SECRETS, None)
    # Browser-Use logs send_keys' keys at INFO and keeps them in the step's memory.
    as_keys = secret_refusal(
        "send_keys", {"keys": "<secret>password</secret>"}, SECRETS, "https://example.test/login"
    )
    # The agent dropped the tags and wrote "password": the field would get the word, not the secret.
    bare = secret_refusal(
        "input", {"index": 3, "text": "password"}, SECRETS, "https://example.test/"
    )

    assert off_site == (
        "password is not used on evil.test; user is not used on evil.test; nothing was typed."
    )
    assert no_tab == (
        "password is not used on this page; user is not used on this page; nothing was typed."
    )
    assert as_keys == "password is typed only into its field, never as keys; nothing was typed."
    assert bare == (
        "password is the name of a secret, not its value: type <secret>password</secret>; "
        "nothing was typed."
    )


@pytest.mark.parametrize("name", ["navigate", "click"])
def test_every_other_action_naming_a_secret_runs_with_the_placeholder(name: str) -> None:
    assert secret_refusal(name, {"text": "<secret>password</secret>"}, SECRETS, None) is None
