"""The gate reads browser_submit's kind off the live element, and any kind it cannot read asks."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json

import pytest

from app.constants.browser_native import SUBMIT_NOT_FINAL
from app.constants.execute import EXECUTE_TOOL_NAME
from app.models.hil_models import HILPreferences
from app.services.browser.native import approval
from app.services.browser.native.driver.page import FormField, PageElement, PageForm
from app.services.browser.native.live import BrowserPeek, NativeBrowser
from app.services.hil.policy import asks_every_time, resolve_policy
from app.services.hil.stamps import stamped, stamped_request
from app.services.hil.utils import unpack_tool_call
from tests.unit.services.browser.native.conftest import FakeDriver, element, native_browser
from tests.unit.services.hil.conftest import CONVERSATION_ID, USER_ID, make_request, make_tool

_PAY = element("Pay $20", tag="button", input_type="")
_SUBMIT = "browser_submit"
#: The model claims a harmless kind for a payment; the gate never believes it.
_ARGS: dict[str, object] = {
    "index": 4,
    "label": "Pay $20",
    "site": "shop.test",
    "kind": "submit",
    "why": "Pays.",
}


def _live(monkeypatch: pytest.MonkeyPatch, browser: NativeBrowser | None) -> None:
    @asynccontextmanager
    async def peeked(user_id: str, conversation_id: str) -> AsyncIterator[BrowserPeek | None]:
        assert (user_id, conversation_id) == (USER_ID, CONVERSATION_ID)
        yield (
            None
            if browser is None
            else BrowserPeek(browser.host.session_id, browser.driver, browser.snapshotted)
        )

    monkeypatch.setattr(approval, "peeked_browser", peeked)


def _snapshotted(
    elements: dict[int, PageElement], url: str = "https://shop.test/cart"
) -> NativeBrowser:
    browser = native_browser(FakeDriver(elements, url=url))
    browser.snapshotted = True
    return browser


async def _kind(args: dict[str, object] = _ARGS) -> object:
    return (await stamped(_SUBMIT, args, USER_ID, CONVERSATION_ID))["kind"]


async def test_the_kind_is_read_off_the_live_element_whatever_the_model_wrote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _live(monkeypatch, _snapshotted({4: _PAY}))
    assert await _kind() == "pay"


_TERMS = "I agree to the Terms of Service"


def _sign_up_with_terms() -> PageElement:
    """Return a light sign-up form's button, its form holding a terms box labelled twice (its label, its <label>)."""
    owner = PageForm(
        fields=(
            FormField(type="email", autocomplete=""),
            FormField(type="checkbox", autocomplete=""),
        ),
        frames=0,
        default_button=None,
        toggle_texts=(_TERMS, _TERMS, "Remember me"),
    )
    return element("Sign up", tag="button", input_type="submit", form=owner)


async def test_a_submit_carrying_a_consent_box_is_stamped_with_the_terms_it_accepts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _live(monkeypatch, _snapshotted({4: _sign_up_with_terms()}))
    stamped_args = await stamped(
        _SUBMIT, {**_ARGS, "label": "Sign up", "terms": []}, USER_ID, CONVERSATION_ID
    )
    assert (stamped_args["kind"], stamped_args["terms"]) == ("submit", [_TERMS])


async def test_a_submit_with_no_consent_box_accepts_no_terms_whatever_the_model_wrote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _live(monkeypatch, _snapshotted({4: _PAY}))
    stamped_args = await stamped(_SUBMIT, {**_ARGS, "terms": [_TERMS]}, USER_ID, CONVERSATION_ID)
    assert stamped_args["terms"] == []


async def test_no_browser_open_reads_no_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    _live(monkeypatch, None)
    assert await _kind() is None
    assert (await stamped(_SUBMIT, {**_ARGS, "terms": [_TERMS]}, USER_ID, CONVERSATION_ID))[
        "terms"
    ] is None


async def test_an_element_that_is_gone_reads_no_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    _live(monkeypatch, _snapshotted({}))
    assert await _kind() is None


async def test_a_page_that_left_the_site_reads_no_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    _live(monkeypatch, _snapshotted({4: _PAY}, url="https://pay.test/checkout"))
    assert await _kind() is None


async def test_a_login_the_model_sent_to_submit_asks_nothing_in_any_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sign-in is never final: approval is for what cannot be undone."""
    _live(monkeypatch, _snapshotted({4: element("Login", tag="button", input_type="submit")}))
    args = {**_ARGS, "label": "Login"}
    request = await stamped_request(
        make_request(name=_SUBMIT, args=args, tool=make_tool(name=_SUBMIT))
    )
    asking = HILPreferences.model_validate({"mode": "always_ask"})

    async def preferences(user_id: str) -> HILPreferences:
        return asking

    monkeypatch.setattr("app.services.hil.policy.get_hil_preferences", preferences)
    assert unpack_tool_call(request).args["kind"] == SUBMIT_NOT_FINAL
    assert await resolve_policy(request, USER_ID, _SUBMIT) == "allow"


async def test_a_page_that_fails_to_answer_reads_no_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    browser = _snapshotted({4: _PAY})

    async def broken(index: int) -> PageElement | None:
        raise ConnectionError("the CDP socket closed")

    monkeypatch.setattr(browser.driver, "element", broken)
    _live(monkeypatch, browser)
    assert await _kind() is None


async def test_arguments_too_broken_to_find_an_element_read_no_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _live(monkeypatch, _snapshotted({4: _PAY}))
    assert await _kind({"label": "Pay $20", "site": "shop.test"}) is None


@pytest.mark.parametrize("mode", ["always_allow", "always_ask", "auto"])
async def test_a_click_whose_kind_was_not_read_asks_whatever_the_user_allowed(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    _live(monkeypatch, None)
    request = await stamped_request(
        make_request(name=_SUBMIT, args=dict(_ARGS), tool=make_tool(name=_SUBMIT))
    )
    allowed = HILPreferences.model_validate(
        {
            "mode": mode,
            "tool_overrides": {
                "browser_submit": False,
                "browser_submit:submit": False,
                "browser_submit:send": False,
                "browser_submit:agree": False,
            },
        }
    )

    async def preferences(user_id: str) -> HILPreferences:
        return allowed

    monkeypatch.setattr("app.services.hil.policy.get_hil_preferences", preferences)
    assert asks_every_time(_SUBMIT, unpack_tool_call(request).args)
    assert await resolve_policy(request, USER_ID, _SUBMIT) == "ask"


async def test_the_stamped_request_carries_the_read_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    _live(monkeypatch, _snapshotted({4: _PAY}))
    request = make_request(name=_SUBMIT, args=dict(_ARGS))
    assert (await stamped_request(request)).tool_call["args"]["kind"] == "pay"


async def test_an_execute_proxied_submit_is_stamped_inside_its_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _live(monkeypatch, _snapshotted({4: _PAY}))
    request = make_request(
        name=EXECUTE_TOOL_NAME, args={"tool_name": _SUBMIT, "data": json.dumps(_ARGS)}
    )
    assert unpack_tool_call(await stamped_request(request)).args["kind"] == "pay"


@pytest.mark.parametrize("missing", ["user_id", "conversation_id"])
async def test_a_submit_with_no_user_or_conversation_fails_loudly(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    _live(monkeypatch, _snapshotted({4: _PAY}))
    configurable = {"user_id": USER_ID, "conversation_id": CONVERSATION_ID}
    del configurable[missing]
    request = make_request(name=_SUBMIT, args=dict(_ARGS), configurable=configurable)
    with pytest.raises(ValueError, match="no user or conversation"):
        await stamped_request(request)


async def test_any_other_call_is_left_as_the_model_wrote_it() -> None:
    request = make_request(name="send_email", args={"kind": "pay"})
    assert await stamped_request(request) is request
