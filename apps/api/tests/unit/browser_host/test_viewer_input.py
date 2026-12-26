"""What a viewer did, held until the page can take it: order kept, a run of the same movement made one."""

from __future__ import annotations

from typing import Any

import pytest

from app.browser_host.viewer_input import (
    VIEWER_MESSAGE,
    AnswerMessage,
    DrawnMessage,
    MouseMessage,
    PendingInput,
    ScrollMessage,
    ViewerInput,
    without_engine_paste,
)

pytestmark = pytest.mark.unit


def _input(**message: Any) -> ViewerInput:
    read = VIEWER_MESSAGE.validate_python(message)
    assert not isinstance(read, DrawnMessage | AnswerMessage | ScrollMessage)
    return read


def _wheel(delta: int, **fields: Any) -> ViewerInput:
    return _input(
        **{"type": "mouse", "event": "mouseWheel", "x": 1, "y": 2, "deltaY": delta, **fields}
    )


def _move(x: int, **fields: Any) -> ViewerInput:
    return _input(type="mouse", event="mouseMoved", x=x, y=2, **fields)


async def _taken(
    *messages: ViewerInput | ScrollMessage,
) -> list[ViewerInput | ScrollMessage | None]:
    pending = PendingInput()
    for message in messages:
        pending.add(message)
    return [await pending.take() for _ in range(len(pending))]


async def test_a_run_of_wheels_is_one_wheel_of_their_whole_length() -> None:
    sideways = _input(type="mouse", event="mouseWheel", x=1, y=2, deltaX=3)

    assert await _taken(_wheel(10), _wheel(-4), sideways, _wheel(6)) == [_wheel(12, deltaX=3)]


async def test_wheels_one_way_then_the_other_with_a_key_held_are_one() -> None:
    across = _input(type="mouse", event="mouseWheel", x=1, y=2, deltaX=3, modifiers=2)

    assert await _taken(across, _wheel(5, modifiers=2)) == [_wheel(5, deltaX=3, modifiers=2)]


async def test_a_run_of_scrolls_is_the_last_place_and_keeps_its_turn_among_presses() -> None:
    first, second, third = (ScrollMessage(type="scroll", y=y) for y in (10, 90, 200))
    press = _input(type="mouse", event="mousePressed", x=1, y=2)

    assert await _taken(first, second, press, third) == [second, press, third]


async def test_a_run_of_moves_is_the_last_one() -> None:
    assert await _taken(_move(1), _move(2), _move(9)) == [_move(9)]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (_wheel(1), _wheel(1, x=50)),
        (_wheel(1), _wheel(1, modifiers=2)),
        (_move(1, buttons=1), _move(2, buttons=0)),
        (_move(1), _wheel(1)),
        (_input(type="text", text="a"), _input(type="text", text="b")),
        (_input(type="text", text="a"), _move(1)),
        (_move(1), _input(type="text", text="a")),
        (
            _input(type="mouse", event="mousePressed", x=1, y=2),
            _input(type="mouse", event="mousePressed", x=1, y=2),
        ),
    ],
)
async def test_steps_that_mean_different_things_stay_apart(
    first: ViewerInput, second: ViewerInput
) -> None:
    assert await _taken(first, second) == [first, second]


async def test_a_press_keeps_the_moves_on_either_side_of_it_in_order() -> None:
    press = _input(type="mouse", event="mousePressed", x=3, y=2)

    assert await _taken(_move(1), _move(3), press, _move(4), _move(5)) == [
        _move(3),
        press,
        _move(5),
    ]


async def test_a_wheel_already_given_to_the_page_is_not_changed_by_the_next() -> None:
    pending = PendingInput()
    pending.add(_wheel(10))
    given = await pending.take()
    pending.add(_wheel(5))

    assert given == _wheel(10)
    assert await pending.take() == _wheel(5)


async def test_a_viewer_leaving_comes_after_everything_it_did() -> None:
    pending = PendingInput()
    pending.add(_wheel(10))
    pending.leave()

    assert [await pending.take(), await pending.take()] == [_wheel(10), None]


async def test_a_viewer_counts_as_gone_only_once_it_has_left() -> None:
    """Input still queued when GAIA resumes is dropped for a viewer who left, never for one still there."""
    pending = PendingInput()
    pending.add(_wheel(10))
    assert pending.left is False

    pending.leave()

    assert pending.left is True


def test_the_engine_is_told_only_what_the_viewer_said() -> None:
    wheel = _wheel(5, junk=1)

    assert isinstance(wheel, MouseMessage)
    assert wheel.cdp_params() == {"type": "mouseWheel", "x": 1, "y": 2, "deltaY": 5}


def test_a_middle_click_opens_a_new_tab_without_the_button_that_pastes() -> None:
    click = {"type": "mouse", "x": 1, "y": 2, "clickCount": 1}
    pressed = _input(**click, event="mousePressed", button="middle", buttons=4, modifiers=8)
    released = _input(**click, event="mouseReleased", button="middle", buttons=0)

    assert without_engine_paste(pressed) == _input(
        **click, event="mousePressed", button="left", buttons=1, modifiers=10
    )
    assert without_engine_paste(released) == _input(
        **click, event="mouseReleased", button="left", buttons=0, modifiers=2
    )


def test_a_middle_click_that_names_no_held_buttons_names_none_to_the_page() -> None:
    bare = _input(type="mouse", event="mousePressed", x=1, y=2, button="middle")

    page_takes = without_engine_paste(bare)

    assert isinstance(page_takes, MouseMessage)
    assert page_takes.cdp_params() == {
        "type": "mousePressed",
        "x": 1,
        "y": 2,
        "button": "left",
        "modifiers": 2,
    }


def test_other_input_reaches_the_page_as_it_was_given() -> None:
    left = _input(type="mouse", event="mousePressed", x=1, y=2, button="left", buttons=1)
    copy = _input(type="key", event="keyDown", key="c", windowsVirtualKeyCode=67, modifiers=2)
    bare = _input(type="key", event="keyDown", key="v")
    typed = _input(type="text", text="v")

    assert [without_engine_paste(m) for m in (left, copy, bare, typed)] == [left, copy, bare, typed]
