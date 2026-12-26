"""Dropdowns and pickers are read, and picked in, beside the page's own code, never among it."""

from __future__ import annotations

from typing import Any, cast

import pytest

from app.browser_host.cdp_mux import CdpMux
from app.browser_host.native_controls import (
    _PICK_FUNCTION,
    _READ_SCRIPT,
    pick,
    read_native_controls,
)
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit

_WORLD = {"frameId": "t1", "worldName": "gaia"}
_DAY: dict[str, Any] = {
    "id": 3,
    "kind": "date",
    "x": 1,
    "y": 2,
    "width": 3,
    "height": 4,
    "label": "Day",
    "value": "2026-12-25",
    "selected": -1,
    "min": "",
    "max": "",
    "step": "",
    "options": [],
}


def _page(evaluation: dict[str, Any]) -> FakeMux:
    return FakeMux(
        {"Page.createIsolatedWorld": {"executionContextId": 42}, "Runtime.evaluate": evaluation}
    )


def _ran(expression: str) -> list[tuple[str, dict[str, Any], str]]:
    evaluated = {"expression": expression, "contextId": 42, "returnByValue": True}
    return [
        ("Page.createIsolatedWorld", _WORLD, "s1"),
        ("Runtime.evaluate", evaluated, "s1"),
    ]


async def test_the_controls_on_screen_are_read_in_a_world_of_gaias_own() -> None:
    page = _page({"result": {"value": [_DAY]}})

    [day] = await read_native_controls(cast(CdpMux, page), "t1", "s1")

    assert day.model_dump() == _DAY
    assert page.calls == _ran(_READ_SCRIPT)


async def test_a_page_whose_controls_cannot_be_read_has_none() -> None:
    page = _page({"result": {}, "exceptionDetails": {"text": "Uncaught"}})

    assert await read_native_controls(cast(CdpMux, page), "t1", "s1") == []


@pytest.mark.parametrize(("answered", "taken"), [(True, True), (False, False), (None, False)])
async def test_a_choice_is_put_in_beside_the_page_and_says_whether_it_took(
    answered: object, taken: bool
) -> None:
    page = _page({"result": {"value": answered}})

    assert await pick(cast(CdpMux, page), "t1", "s1", 3, "2026-12-25") is taken

    assert page.calls == _ran(f'{_PICK_FUNCTION}(3, "2026-12-25")')
