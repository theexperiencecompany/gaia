"""Text the user's device gives whole: offered to the page first, left to type when nothing took it."""

from __future__ import annotations

from typing import Any, cast

import pytest

from app.browser_host.cdp_mux import CdpCommandError, CdpMux
from app.browser_host.page_inspector import FOCUSED_ELEMENT_SCRIPT
from app.browser_host.pasting import _OFFER_PASTE, taken_by_page
from tests.browser_factories import element
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit


class _Page(FakeMux):
    """A page with one field focused, whose answer to the offered paste is set."""

    def __init__(self, *, typed_by_default: object) -> None:
        super().__init__(
            {
                "DOM.describeNode": {"node": {"backendNodeId": 7}},
                "DOM.resolveNode": {"object": {"objectId": "field"}},
            }
        )
        self.evaluations[FOCUSED_ELEMENT_SCRIPT] = {"result": {"objectId": "field"}}
        self.typed_by_default = typed_by_default

    async def send_raw(
        self, method: str, params: dict[str, Any] | None = None, session_id: str | None = None
    ) -> dict[str, Any]:
        reply = await super().send_raw(method, params, session_id)
        if method != "Runtime.callFunctionOn":
            return reply
        if (params or {})["functionDeclaration"] == _OFFER_PASTE:
            return {"result": {"value": self.typed_by_default}}
        return {"result": {"value": element("Code").model_dump(mode="json")}}


@pytest.mark.parametrize("pasted", [True, False])
async def test_the_page_is_offered_the_text_and_told_whether_it_was_pasted(pasted: bool) -> None:
    page = _Page(typed_by_default=False)

    assert await taken_by_page(cast(CdpMux, page), "s1", "482913", pasted=pasted)

    offered = page.params_for("Runtime.callFunctionOn")[-1]
    assert offered is not None
    assert offered["arguments"] == [{"value": "482913"}, {"value": pasted}]
    assert offered["returnByValue"] is True


@pytest.mark.parametrize("answer", [True, None])
async def test_text_no_listener_handled_is_left_to_type(answer: object) -> None:
    page = _Page(typed_by_default=answer)

    assert not await taken_by_page(cast(CdpMux, page), "s1", "hello", pasted=True)


async def test_text_is_left_to_type_when_the_focused_element_cannot_be_read() -> None:
    page = _Page(typed_by_default=False)
    page.evaluations[FOCUSED_ELEMENT_SCRIPT] = {"result": {"value": None}}

    assert not await taken_by_page(cast(CdpMux, page), "s1", "hello", pasted=True)


async def test_text_is_left_to_type_when_the_focused_element_goes_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _Page(typed_by_default=False)
    send = page.send_raw

    async def _gone(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == "DOM.resolveNode":
            raise CdpCommandError({"message": "No node with given id found"})
        return await send(method, params, session_id)

    monkeypatch.setattr(page, "send_raw", _gone)

    assert await taken_by_page(cast(CdpMux, page), "s1", "hello", pasted=True) is False
