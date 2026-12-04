"""What a Jev burst says in browser_act's answer: its actions, or why it stopped short."""

from __future__ import annotations

import pytest

from app.constants.browser import JevOperation, JevStop
from app.services.browser.jev.loop import BurstResult, JevStep
from app.services.browser.jev.tool import burst_line, stopped_line

pytestmark = pytest.mark.unit


def _burst(stop: JevStop, *steps: JevStep) -> BurstResult:
    return BurstResult(
        goal="g",
        done_when="d",
        stop=stop,
        detail="It used its budget.",
        steps=list(steps),
        url="https://site.test/b",
        title="B",
        hidden_frames=[],
    )


def test_each_action_says_what_it_targeted_set_typed_and_whether_the_page_changed() -> None:
    steps = [
        JevStep(JevOperation.CLICK, "Next", "next-btn", "https://site.test/b", None, "u", True),
        JevStep(JevOperation.TYPE_TEXT, "Phone", "", "", "5551234", "u", False, held='"5551"'),
        JevStep(JevOperation.SELECT, "Size", "", "", None, "u", True, option="Large"),
        JevStep(JevOperation.SCROLL_DOWN, "Scroll down", "", "", None, "u", None),
    ]

    assert burst_line(_burst(JevStop.DONE, *steps)) == (
        "Jev filled these in one burst. Its actions: "
        "CLICK Next [#next-btn] -> https://site.test/b (page changed); "
        'TYPE_TEXT Phone = "5551234" (the field holds "5551") (no change); '
        'SELECT Size -> "Large" (page changed); '
        "SCROLL_DOWN Scroll down."
    )


def test_a_burst_with_no_actions_says_none() -> None:
    assert burst_line(_burst(JevStop.DONE)) == "Jev filled these in one burst. Its actions: none."


def test_a_burst_that_stopped_short_says_why_and_that_the_steps_ran_one_at_a_time() -> None:
    assert stopped_line(_burst(JevStop.UNFINISHED)) == (
        "Jev stopped before filling every field (unfinished: It used its budget.); "
        "the steps then ran one at a time."
    )
