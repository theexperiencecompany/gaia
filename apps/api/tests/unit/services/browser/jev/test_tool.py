"""What a Jev burst looks like to the executor: its steps as card actions, and the report it reads."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.constants.browser import JevOperation, JevStop
from app.services.browser.jev.loop import BurstResult, JevStep
from app.services.browser.jev.tool import report, step_action

pytestmark = pytest.mark.unit


def _step(page_changed: bool) -> JevStep:
    return JevStep(
        operation=JevOperation.CLICK,
        label="Next",
        ident="next-btn",
        href="https://site.test/b",
        text=None,
        url="https://site.test/a",
        page_changed=page_changed,
    )


def _burst(stop: JevStop, *steps: JevStep) -> BurstResult:
    return BurstResult(
        goal="g",
        done_when="d",
        stop=stop,
        detail="why",
        steps=list(steps),
        url="https://site.test/b",
        title="B",
        text="visible text of B",
        hidden_frames=[],
    )


def test_the_report_names_each_action_its_target_and_the_page_jev_ended_on() -> None:
    text = report(_burst(JevStop.DONE, _step(page_changed=True)))

    assert 'Done when: "d"' in text
    assert "Stopped: done. why" in text
    assert "1. CLICK Next [#next-btn] -> https://site.test/b (page changed)" in text
    assert "Now on: B (https://site.test/b)" in text
    assert "visible text of B" in text


@pytest.mark.parametrize(
    ("step", "name", "inputs", "target"),
    [
        (JevStep(JevOperation.CLICK, "Next", "", "", None, "u", True), "click", {}, "Next"),
        (
            JevStep(JevOperation.TYPE_TEXT, "Name", "", "", "Ada", "u", True),
            "input",
            {"text": "Ada"},
            "Name",
        ),
        (JevStep(JevOperation.TYPE_TEXT, "Name", "", "", None, "u", True), "input", {}, "Name"),
        (
            JevStep(JevOperation.SELECT, "Route", "", "", None, "u", True, option="LHR → JFK"),
            "select_dropdown",
            {"text": "LHR → JFK"},
            None,
        ),
        (
            JevStep(JevOperation.PRESS_ENTER, "Press Enter", "", "", None, "u", True),
            "send_keys",
            {"keys": "Enter"},
            None,
        ),
    ],
)
def test_each_jev_step_is_shown_on_the_card_as_the_action_it_was(
    step: JevStep, name: str, inputs: dict[str, str], target: str | None
) -> None:
    action = step_action(step)

    assert (action.name, action.inputs, action.target) == (name, inputs, target)


def test_a_burst_with_no_actions_reports_so_and_what_it_could_not_see() -> None:
    result = _burst(JevStop.BLOCKED)
    result.hidden_frames.extend(f"https://ads.test/{n}" for n in range(7))

    assert report(result) == (
        'Jev ran on: "g"\n'
        'Done when: "d"\n'
        "Stopped: blocked. why Jev found nothing on this page that advances the goal.\n"
        "Actions: none.\n"
        "Now on: B (https://site.test/b)\n"
        "Visible text of this page, verbatim:\nvisible text of B\n"
        "Frames on this page Jev could not read (another site's, or still loading; their "
        "text is not above): " + ", ".join(f"https://ads.test/{n}" for n in range(5))
    )


def test_each_action_line_says_what_it_targeted_set_typed_and_whether_the_page_changed() -> None:
    steps = [
        JevStep(JevOperation.CLICK, "Next", "next-btn", "https://site.test/b", None, "u", True),
        JevStep(JevOperation.TYPE_TEXT, "Phone", "", "", "5551234", "u", False, held='"5551"'),
        JevStep(JevOperation.SELECT, "Size", "", "", None, "u", True, option="Large"),
        JevStep(JevOperation.SCROLL_DOWN, "Scroll down", "", "", None, "u", None),
    ]
    result = replace(_burst(JevStop.DONE, *steps), text="", omitted_controls=12)

    lines = report(result).split("\n")

    assert lines[3:8] == [
        "Actions (4):",
        "  1. CLICK Next [#next-btn] -> https://site.test/b (page changed)",
        '  2. TYPE_TEXT Phone = "5551234" (the field holds "5551") (no change)',
        '  3. SELECT Size -> "Large" (page changed)',
        "  4. SCROLL_DOWN Scroll down",
    ]
    assert lines[8] == "Now on: B (https://site.test/b)"
    # An empty read is said: an agent once filled the silence with a frame's tag name.
    assert lines[9] == "Jev read no visible text on this page."
    assert lines[10] == (
        "This page has 12 more controls than Jev reads; it saw only the first ones in the "
        "page's order."
    )
