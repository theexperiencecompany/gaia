"""How many pictures a viewer's link is given to carry at once, and how far apart they leave."""

from __future__ import annotations

import asyncio

import pytest

from app.browser_host import live_pace
from app.browser_host.live_pace import LivePace

pytestmark = pytest.mark.unit

_TRIP = 0.2


class _Clock:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 100.0
        monkeypatch.setattr(live_pace.time, "monotonic", lambda: self.now)

    def draw(self, pace: LivePace, trips: list[float]) -> None:
        """Send one picture and hear it drawn after each of these times."""
        for trip in trips:
            seq = pace.send()
            self.now += trip
            pace.heard(seq)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    return _Clock(monkeypatch)


@pytest.mark.regression
async def test_a_far_viewer_on_a_good_link_is_given_room_for_motion(clock: _Clock) -> None:
    """Two on their way, a fifth of a second away, was ten pictures a second however good the link."""
    pace = LivePace()

    clock.draw(pace, [_TRIP] * 5)
    assert pace.room_for == 7
    clock.draw(pace, [_TRIP] * 50)

    assert pace.room_for == 15


@pytest.mark.parametrize(
    ("queued", "room_for"),
    [(0.02, 13), (0.05, 12), (0.11, 12), (0.13, 9)],
)
async def test_pictures_that_begin_to_queue_get_no_more_room_and_then_less(
    clock: _Clock, queued: float, room_for: int
) -> None:
    pace = LivePace()
    clock.draw(pace, [_TRIP] * 10)
    assert pace.room_for == 12

    clock.draw(pace, [_TRIP + queued])

    assert pace.room_for == room_for


async def test_one_slow_moment_is_answered_once_not_by_every_picture_it_held_up(
    clock: _Clock,
) -> None:
    pace = LivePace()
    clock.draw(pace, [_TRIP] * 10)
    held_up = [pace.send() for _ in range(4)]
    clock.now += 1

    for seq in held_up:
        pace.heard(seq)

    assert pace.room_for == 9


async def test_a_link_that_never_keeps_up_still_has_two_on_their_way(clock: _Clock) -> None:
    pace = LivePace()

    clock.draw(pace, [_TRIP] + [_TRIP * 5] * 8)

    assert pace.room_for == 2


async def test_a_viewer_who_moved_to_a_farther_network_is_measured_afresh(clock: _Clock) -> None:
    pace = LivePace()
    clock.draw(pace, [0.01] * 3)

    clock.draw(pace, [0.5] * 25)

    assert pace.room_for > 2


async def test_word_of_a_picture_never_sent_changes_nothing_but_that_it_reports(
    clock: _Clock,
) -> None:
    pace = LivePace()

    pace.heard(0)

    assert (pace.reports, pace.room_for) == (True, 2)


async def test_two_pictures_leave_at_least_a_thirtieth_of_a_second_apart(
    clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    waited: list[float] = []

    async def _sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(live_pace.asyncio, "sleep", _sleep)
    pace = LivePace()
    await pace.ready()
    pace.heard(pace.send())
    clock.now += 0.01
    await pace.ready()
    clock.now += 0.03
    await pace.ready()

    assert waited == [pytest.approx(1 / 30 - 0.01)]


async def test_a_full_link_is_waited_for_until_the_viewer_draws_one() -> None:
    pace = LivePace(sent=2, reports=True)
    waiting = asyncio.create_task(pace.ready())
    await asyncio.sleep(0)
    assert not waiting.done()

    pace.heard(1)

    await asyncio.wait_for(waiting, 1)
