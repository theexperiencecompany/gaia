"""What a viewer did, held until the page can take it: order kept, a run of the same movement made one."""

from __future__ import annotations

import pytest

from app.browser_host.viewer_input import PendingInput, ViewerMessage

pytestmark = pytest.mark.unit


def _wheel(delta: int, *, x: int = 1) -> ViewerMessage:
    return {"type": "mouse", "event": "mouseWheel", "x": x, "y": 2, "deltaY": delta}


def _move(x: int, *, buttons: int = 0) -> ViewerMessage:
    return {"type": "mouse", "event": "mouseMoved", "x": x, "y": 2, "buttons": buttons}


async def _taken(*messages: ViewerMessage) -> list[ViewerMessage]:
    pending = PendingInput()
    for message in messages:
        pending.add(message)
    return [await pending.take() for _ in range(len(pending))]


async def test_a_run_of_wheels_is_one_wheel_of_their_whole_length() -> None:
    sideways: ViewerMessage = {"type": "mouse", "event": "mouseWheel", "x": 1, "y": 2, "deltaX": 3}

    assert await _taken(_wheel(10), _wheel(-4), sideways, _wheel(6)) == [
        {**_wheel(12), "deltaX": 3}
    ]


async def test_wheels_one_way_then_the_other_with_a_key_held_are_one() -> None:
    across: ViewerMessage = {
        "type": "mouse",
        "event": "mouseWheel",
        "x": 1,
        "y": 2,
        "deltaX": 3,
        "modifiers": 2,
    }
    down: ViewerMessage = {**_wheel(5), "modifiers": 2}

    assert await _taken(across, down) == [{**across, "deltaY": 5}]


async def test_a_run_of_moves_is_the_last_one() -> None:
    assert await _taken(_move(1), _move(2), _move(9)) == [_move(9)]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (_wheel(1), _wheel(1, x=50)),
        (_wheel(1), {**_wheel(1), "modifiers": 2}),
        (_move(1, buttons=1), _move(2, buttons=0)),
        (_move(1), _wheel(1)),
        ({"type": "text", "text": "a"}, {"type": "text", "text": "b"}),
        (
            {"type": "mouse", "event": "mousePressed", "x": 1, "y": 2},
            {"type": "mouse", "event": "mousePressed", "x": 1, "y": 2},
        ),
    ],
)
async def test_steps_that_mean_different_things_stay_apart(
    first: ViewerMessage, second: ViewerMessage
) -> None:
    assert await _taken(first, second) == [first, second]


async def test_a_press_keeps_the_moves_on_either_side_of_it_in_order() -> None:
    press: ViewerMessage = {"type": "mouse", "event": "mousePressed", "x": 3, "y": 2}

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
