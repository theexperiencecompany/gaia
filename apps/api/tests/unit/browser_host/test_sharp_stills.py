"""A phone's page at rest is shown sharp, a moving one fast: when run_live_view takes a still."""

from __future__ import annotations

import asyncio
import base64
import io
from typing import Any, cast

from PIL import Image
import pytest

from app.browser_host import live_pace, live_stream, screencast
from app.browser_host.cdp_mux import CdpCommandError, CdpMux
from app.browser_host.live_page import LivePage
from app.browser_host.page_fit import Viewport
from app.constants.browser import BROWSER_FIT_MAX_SCALE
from tests._harness.loop_clock import LoopClock
from tests._harness.waits import quiet
from tests.unit.browser_host.test_screencast import _Run, _settle

pytestmark = pytest.mark.unit

_STILL = "Page.captureScreenshot"
_SETTLE_SECONDS = live_stream.SETTLE_SECONDS
_ECHO_SECONDS = screencast._ECHO_SECONDS


def _picture(width: int, height: int, shade: int = 0) -> str:
    """Return a picture of these pixels as the engine sends one."""
    drawn = io.BytesIO()
    Image.new("L", (width, height), shade).save(drawn, "JPEG")
    return base64.b64encode(drawn.getvalue()).decode()


def _sharp(shade: int) -> str:
    """Return a still of the phone's page, 390 by 700 at twice its scale, looking like no other shade's."""
    return _picture(780, 1400, shade * 16)


_SHARP = _sharp(0)


def _settles_in(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    for module in (live_stream, screencast):
        monkeypatch.setattr(module, "SETTLE_SECONDS", seconds)


@pytest.fixture(autouse=True)
async def clock(monkeypatch: pytest.MonkeyPatch) -> LoopClock:
    # These viewers never say what they drew.
    monkeypatch.setattr(live_pace, "_FIRST_WORD_SECONDS", 0)
    monkeypatch.setattr(live_pace, "_PICTURE_SECONDS", 0)
    clock = LoopClock(monkeypatch)
    clock.read_by(screencast)
    clock.read_by(live_pace)
    return clock


async def _phone(clock: LoopClock, *, scale: float = 2, held: bool = True) -> _Run:
    run = _Run()
    run.mux.responses[_STILL] = {"data": _SHARP}
    if held:
        await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700, scale=scale)
    await _rest(clock)
    return run


def _shown(run: _Run) -> list[str]:
    return [message["data"] for message in run.viewer.sent if message["type"] == "frame"]


async def _rest(clock: LoopClock) -> None:
    """Let three times the settle time pass, in steps finer than any wait under test."""
    for _ in range(16):
        clock.move(0.05)
        await quiet()


def _echo_stills(run: _Run, monkeypatch: pytest.MonkeyPatch, *echoes: str) -> None:
    """Stream these frames after each still, as Chrome does for a page that has not changed."""
    # The wait for echoes outlasts the test: which frames are echoes is under test, not when it ends.
    monkeypatch.setattr(screencast, "_ECHO_SECONDS", 60)
    answer = run.mux.send_raw
    streaming: set[asyncio.Task[None]] = set()

    async def _echo() -> None:
        await _settle()
        for echo in echoes:
            run.frame(echo)

    async def _with_echo(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        reply = await answer(method, params, session_id)
        if method == _STILL:
            task = asyncio.create_task(_echo())
            streaming.add(task)
            task.add_done_callback(streaming.discard)
        return reply

    monkeypatch.setattr(run.mux, "send_raw", _with_echo)


async def _leave(run: _Run) -> None:
    run.viewer.leave()
    await run.finish()


async def test_a_change_on_a_page_at_rest_is_shown_sharp_and_only_once(clock: LoopClock) -> None:
    run = await _phone(clock)

    run.frame("<soft>")
    await _rest(clock)

    assert _shown(run) == [_SHARP]
    still = next(m for m in run.viewer.sent if m["type"] == "frame")
    # The space a tap is measured in is the page's, whatever the picture's own size.
    assert (still["cssWidth"], still["cssHeight"], still["seq"]) == (390, 700, 1)
    await _leave(run)


async def test_a_moving_page_streams_fast_and_sharpens_once_it_settles(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    run = await _phone(clock)

    run.frame("<soft0>")
    await _settle()
    clock.move(_ECHO_SECONDS)
    for index in range(1, 4):
        run.frame(f"<soft{index}>")
        await _settle()
    await _rest(clock)

    assert _shown(run) == [_SHARP, "<soft1>", "<soft2>", "<soft3>", _SHARP]
    await _leave(run)


async def test_a_blinking_cursor_never_drops_the_page_back_to_soft(clock: LoopClock) -> None:
    run = await _phone(clock)
    run.mux.queues[_STILL] = [{"data": _sharp(index)} for index in range(3)]

    for index in range(3):
        run.frame(f"<blink{index}>")
        await _rest(clock)

    assert _shown(run) == [_sharp(0), _sharp(1), _sharp(2)]
    await _leave(run)


@pytest.mark.parametrize(("scale", "held"), [(1, True), (2, False)])
async def test_no_still_is_taken_for_a_plain_screen_or_while_gaia_drives(
    scale: float, held: bool, clock: LoopClock
) -> None:
    run = await _phone(clock, scale=scale, held=held)

    run.frame("<soft>")
    await _rest(clock)

    assert _shown(run) == ["<soft>"]
    assert _STILL not in run.mux.methods
    await _leave(run)


async def test_a_page_that_gives_no_still_is_shown_as_it_streamed(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    run = await _phone(clock)
    answer = run.mux.send_raw

    async def _no_still(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == _STILL:
            raise CdpCommandError({"message": "Unable to capture screenshot"})
        return await answer(method, params, session_id)

    monkeypatch.setattr(run.mux, "send_raw", _no_still)
    run.frame("<soft>")
    await _rest(clock)

    assert _shown(run) == ["<soft>"]
    await _leave(run)


async def test_a_stills_own_echo_in_the_stream_is_not_shown(clock: LoopClock) -> None:
    """Chrome sometimes streams a still's doubled surface, whose width would misplace every tap."""
    run = await _phone(clock)

    run.mux.emit(
        {
            "method": "Page.screencastFrame",
            "sessionId": run.page_session,
            "params": {
                "data": "<doubled>",
                "sessionId": 8,
                "metadata": {"deviceWidth": 780, "deviceHeight": 1400},
            },
        }
    )
    await _rest(clock)

    assert _shown(run) == []
    assert ("Page.screencastFrameAck", {"sessionId": 8}, run.page_session) in run.mux.calls
    await _leave(run)


async def test_a_screens_scale_is_held_to_what_the_host_will_draw(clock: LoopClock) -> None:
    run = await _phone(clock, scale=9)

    fitted = run.mux.params_for("Emulation.setDeviceMetricsOverride")[-1]
    assert fitted is not None and fitted["deviceScaleFactor"] == BROWSER_FIT_MAX_SCALE
    await _leave(run)


async def test_a_still_is_compressed_to_about_the_bytes_of_the_frame_it_replaces(
    clock: LoopClock,
) -> None:
    run = await _phone(clock)

    run.frame("<soft>")
    await _rest(clock)

    assert run.mux.params_for(_STILL) == [{"format": "jpeg", "quality": 35}]
    await _leave(run)


async def test_a_page_too_busy_for_a_still_is_shown_as_it_streamed_without_a_long_wait(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    run = await _phone(clock)
    run.mux.hang_on = _STILL

    run.frame("<soft>")
    await _rest(clock)

    assert _shown(run) == ["<soft>"]
    await _leave(run)


async def test_a_still_missed_as_the_page_settles_leaves_the_stream_running(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    run = await _phone(clock)
    answer = run.mux.send_raw
    refuses = True

    async def _at_times(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == _STILL and refuses:
            raise CdpCommandError({"message": "Unable to capture screenshot"})
        return await answer(method, params, session_id)

    monkeypatch.setattr(run.mux, "send_raw", _at_times)
    run.frame("<soft0>")
    await _settle()
    run.frame("<soft1>")
    await _rest(clock)
    refuses = False
    run.frame("<later>")
    await _rest(clock)

    assert _shown(run) == ["<soft0>", "<soft1>", _SHARP]
    await _leave(run)


async def test_a_tab_just_switched_to_is_not_taken_a_still_of_before_it_paints(
    clock: LoopClock,
) -> None:
    run = _Run(pages=["t1", "t2"])
    run.mux.responses[_STILL] = {"data": _SHARP}
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700, scale=2)
    await _settle()

    run.host.move_focus("t2")
    await run.attached(2)
    await _rest(clock)

    assert _STILL not in run.mux.methods
    await _leave(run)


async def test_a_page_counts_as_at_rest_from_the_settle_time_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = {"now": 100.0}
    monkeypatch.setattr(screencast.time, "monotonic", lambda: clock["now"])
    run = _Run()
    stream = live_stream.Stream(target_id="t1", page_session="s1", painted_at=100.0)
    frames: asyncio.Queue[live_stream.Frame] = asyncio.Queue(maxsize=1)
    rested = []
    for later in (_SETTLE_SECONDS / 2, _SETTLE_SECONDS):
        stream.painted_at = 0.0
        clock["now"] = later
        screencast._on_screencast_frame(
            run.session, stream, frames, set(), {"data": "", "sessionId": 1}
        )
        rested.append(frames.get_nowait().after_rest)

    assert rested == [False, True]


async def test_the_first_picture_is_streamed_at_once_and_sharpened_after(clock: LoopClock) -> None:
    run = _Run()
    run.mux.responses[_STILL] = {"data": _SHARP}
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700, scale=2)
    await _settle()

    run.frame("<first>")
    await _rest(clock)

    assert _shown(run) == ["<first>", _SHARP]
    await _leave(run)


@pytest.mark.regression
async def test_a_page_whose_stills_come_slowly_is_streamed_until_it_rests_far_longer(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    """On a busy host slow stills made a moving page look at rest, which took more of them and froze it."""
    run = await _phone(clock)
    run.mux.hang_on = _STILL
    run.frame("<tried>")
    await _rest(clock)

    for index in range(3):
        run.frame(f"<slow{index}>")
        await _rest(clock)

    assert run.mux.methods.count(_STILL) == 1
    assert _shown(run) == ["<tried>", "<slow0>", "<slow1>", "<slow2>"]
    await _leave(run)


@pytest.mark.regression
async def test_the_frames_a_still_sets_off_never_blur_the_page_it_sharpened(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    """Chrome streams an unchanged page again after each still, which put the soft picture back."""
    run = await _phone(clock)
    _echo_stills(run, monkeypatch, "<resampled>", "<soft>")

    run.frame("<soft>")
    for _ in range(6):
        await _rest(clock)

    assert _shown(run) == [_SHARP]
    # One to show it and one to be sure of it: an unchanged page then costs nothing.
    assert run.mux.methods.count(_STILL) == 2
    await _leave(run)


async def test_a_change_that_lands_among_a_stills_echoes_is_still_shown(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    run = await _phone(clock)
    _echo_stills(run, monkeypatch, "<soft>")
    run.frame("<soft>")
    await _settle()

    run.mux.responses[_STILL] = {"data": _sharp(1)}
    await _rest(clock)
    await _rest(clock)

    assert _shown(run) == [_SHARP, _sharp(1)]
    await _leave(run)


async def test_what_the_page_answers_an_input_with_is_shown_at_once_even_right_after_a_still(
    clock: LoopClock,
) -> None:
    run = await _phone(clock)
    run.frame("<soft>")
    await _settle()
    assert _shown(run) == [_SHARP]

    run.viewer.say(type="mouse", event="mousePressed", x=5, y=6, button="left")
    await _settle()
    run.frame("<pressed>")
    await _settle()

    assert _shown(run) == [_SHARP, "<pressed>"]
    await _leave(run)


async def test_a_change_among_the_echoes_is_shown_as_it_streamed_when_no_still_will_tell(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    monkeypatch.setattr(screencast, "_ECHO_SECONDS", 60)
    run = await _phone(clock)
    run.frame("<soft>")
    await _settle()
    answer = run.mux.send_raw

    async def _no_still(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == _STILL:
            raise CdpCommandError({"message": "Unable to capture screenshot"})
        return await answer(method, params, session_id)

    monkeypatch.setattr(run.mux, "send_raw", _no_still)
    run.frame("<changed>")
    await _rest(clock)

    assert _shown(run) == [_SHARP, "<changed>"]
    await _leave(run)


def _slow_stills(
    run: _Run, monkeypatch: pytest.MonkeyPatch, clock: LoopClock, took: list[float]
) -> None:
    """Have each still take the next of these times, then none at all, and picture a changed page."""
    answer = run.mux.send_raw
    taken = 0

    async def _slowly(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        nonlocal taken
        if method == _STILL:
            await clock.pass_by(took.pop(0) if took else 0)
            taken += 1
            return {"data": _sharp(taken)}
        return await answer(method, params, session_id)

    monkeypatch.setattr(run.mux, "send_raw", _slowly)


@pytest.mark.regression
async def test_a_blinking_cursor_stays_sharp_when_a_still_takes_a_little_longer(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    """A still over a fifth of the blink's period left a login page blurred for as long as its cursor blinked."""
    run = await _phone(clock)
    _slow_stills(run, monkeypatch, clock, [_SETTLE_SECONDS / 3])
    monkeypatch.setattr(screencast, "_REST_PER_STILL", 1000)

    for index in range(3):
        run.frame(f"<blink{index}>")
        await _rest(clock)

    assert _shown(run) == [_sharp(1), _sharp(2), _sharp(3)]
    await _leave(run)


@pytest.mark.regression
async def test_a_blinking_page_one_slow_still_blurred_is_sharpened_again_before_long(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    run = await _phone(clock)
    _slow_stills(run, monkeypatch, clock, [_SETTLE_SECONDS])
    monkeypatch.setattr(screencast, "_REST_PER_STILL", 100)

    for index in range(2):
        run.frame(f"<blink{index}>")
        await _rest(clock)
    assert _shown(run) == [_sharp(1), "<blink1>"]
    clock.move(screencast._RETRY_STILL_SECONDS)
    run.frame("<blink2>")
    await _rest(clock)

    assert _shown(run)[-1] == _sharp(2)
    await _leave(run)


async def test_a_change_while_a_still_is_being_taken_is_shown_after_it(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    run = await _phone(clock)
    _slow_stills(run, monkeypatch, clock, [0.12])

    run.frame("<soft>")
    await _settle()
    run.frame("<changed meanwhile>")
    await _rest(clock)

    assert _shown(run) == [_sharp(1), _sharp(2)]
    await _leave(run)


async def test_an_answer_to_input_given_during_a_still_is_not_held_back(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    monkeypatch.setattr(screencast, "_ECHO_SECONDS", 60)
    run = await _phone(clock)
    _slow_stills(run, monkeypatch, clock, [_SETTLE_SECONDS / 3])
    run.frame("<soft>")
    await _settle()
    _settles_in(monkeypatch, 10)

    run.viewer.say(type="text", text="a")
    typed = asyncio.Event()
    send = run.mux.send_raw

    async def _noticing(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        reply = await send(method, params, session_id)
        if method == "Input.insertText":
            typed.set()
        return reply

    monkeypatch.setattr(run.mux, "send_raw", _noticing)
    await quiet()
    clock.move(_SETTLE_SECONDS / 3)
    await asyncio.wait_for(typed.wait(), 5)
    run.frame("<typed>")
    await _settle()

    assert _shown(run) == [_sharp(1), "<typed>"]
    await _leave(run)


@pytest.mark.regression
async def test_a_tap_given_during_a_still_lands_after_it(
    monkeypatch: pytest.MonkeyPatch, clock: LoopClock
) -> None:
    """Chrome doubles the page's scale while it takes a still, so a tap landing then hit the wrong place."""
    run = await _phone(clock)
    _slow_stills(run, monkeypatch, clock, [_SETTLE_SECONDS])
    order: list[str] = []
    answer = run.mux.send_raw

    async def _in_order(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        order.append(method)
        reply = await answer(method, params, session_id)
        order.append(f"{method} done")
        return reply

    monkeypatch.setattr(run.mux, "send_raw", _in_order)
    run.frame("<soft>")
    await _settle()
    run.viewer.say(type="mouse", event="mousePressed", x=5, y=6, button="left")
    await _rest(clock)

    tap = "Input.dispatchMouseEvent"
    assert [step for step in order if step in (_STILL, f"{_STILL} done", tap)][:3] == [
        _STILL,
        f"{_STILL} done",
        tap,
    ]
    await _leave(run)


@pytest.mark.regression
async def test_a_turned_phone_is_never_left_on_a_still_of_the_way_it_was_held(
    clock: LoopClock,
) -> None:
    """Right after a turn the engine can still give the old picture: at rest, nothing would replace it."""
    run = await _phone(clock)
    turned = _picture(1400, 780)
    run.viewer.say(type="viewport", width=700, height=390, scale=2)
    await _settle()

    run.frame("<soft>")
    await _rest(clock)
    assert _SHARP not in _shown(run)
    run.mux.responses[_STILL] = {"data": turned}
    await _rest(clock)
    await _rest(clock)

    assert _shown(run)[-1] == turned
    await _leave(run)


@pytest.mark.parametrize(
    ("width", "height", "shown"),
    [(782, 1398, True), (783, 1400, False), (780, 1397, False)],
)
async def test_a_still_may_round_by_two_pixels_and_no_more(
    width: int, height: int, shown: bool, clock: LoopClock
) -> None:
    run = await _phone(clock)
    run.mux.responses[_STILL] = {"data": _picture(width, height)}

    run.frame("<soft>")
    await _rest(clock)

    assert (run.mux.responses[_STILL]["data"] in _shown(run)) is shown
    await _leave(run)


def _clocked(monkeypatch: pytest.MonkeyPatch, *readings: float) -> None:
    """Have the stream's clock read these times in turn, then stay at the last."""
    left = list(readings)
    monkeypatch.setattr(
        screencast.time, "monotonic", lambda: left.pop(0) if len(left) > 1 else left[0]
    )


@pytest.mark.parametrize(
    ("took", "rests_after"),
    [(0.25, _SETTLE_SECONDS), (0.5, 0.5 * screencast._REST_PER_STILL)],
)
async def test_only_a_still_slower_than_quick_makes_the_page_rest_longer(
    monkeypatch: pytest.MonkeyPatch, took: float, rests_after: float
) -> None:
    monkeypatch.setattr(screencast, "_QUICK_STILL_SECONDS", 0.25)
    run = _Run()
    run.mux.responses[_STILL] = {"data": _SHARP}
    stream = live_stream.Stream(target_id="t1", page_session="s1", painted_at=0.0)
    _clocked(monkeypatch, 100.0, 100.0 + took)

    await screencast._still(cast(CdpMux, run.mux), stream, Viewport(width=390, height=700, scale=2))

    assert stream.rests_after == rests_after


@pytest.mark.parametrize(("shade", "kept"), [(0, {"<echo>"}), (1, set())])
async def test_what_a_still_set_off_is_known_only_while_the_page_stays_the_same(
    shade: int, kept: set[str]
) -> None:
    run = _Run()
    run.mux.responses[_STILL] = {"data": _sharp(shade)}
    stream = live_stream.Stream(
        target_id="t1", page_session="s1", echoes={"<echo>"}, echoes_of=_SHARP
    )

    await screencast._still(cast(CdpMux, run.mux), stream, Viewport(width=390, height=700, scale=2))
    screencast._on_screencast_frame(
        run.session, stream, asyncio.Queue(maxsize=1), set(), {"data": "<next>", "sessionId": 1}
    )

    assert (stream.echoes_of, stream.echoes) == (_sharp(shade), kept | {"<next>"})


@pytest.mark.parametrize(("at", "in_doubt"), [(99.5, True), (100.0, False)])
async def test_a_frame_is_an_echo_only_until_the_wait_for_them_is_over(
    monkeypatch: pytest.MonkeyPatch, at: float, in_doubt: bool
) -> None:
    run = _Run()
    stream = live_stream.Stream(
        target_id="t1", page_session="s1", painted_at=0.0, page=LivePage(echoes_until=100.0)
    )
    frames: asyncio.Queue[live_stream.Frame] = asyncio.Queue(maxsize=1)
    _clocked(monkeypatch, at)

    screencast._on_screencast_frame(
        run.session, stream, frames, set(), {"data": "", "sessionId": 1}
    )

    assert frames.get_nowait().in_doubt is in_doubt


@pytest.mark.regression
async def test_two_phones_on_one_page_are_both_shown_it_at_the_size_of_the_one_in_use(
    clock: LoopClock,
) -> None:
    """Each held the page at its own size and waited for a still of it, so both screens froze."""
    first = await _phone(clock)
    second = _Run()
    second.mux, second.session, second.host = first.mux, first.session, first.host
    second.task = asyncio.create_task(
        screencast.run_live_view(cast(Any, second.host), second.session, cast(Any, second.viewer))
    )
    await first.attached(2)
    ours, theirs = first.streams
    first.mux.responses[_STILL] = {"data": _picture(780, 1500)}
    second.viewer.say(type="viewport", width=390, height=750, scale=2)
    await _rest(clock)

    first.frame("<change>", ours)
    first.frame("<change>", theirs)
    await _rest(clock)
    await _rest(clock)

    assert first.mux.responses[_STILL]["data"] in _shown(first)
    [shared] = [m for m in second.viewer.sent if m["type"] == "frame"]
    assert shared["data"] == first.mux.responses[_STILL]["data"]
    assert (shared["cssWidth"], shared["cssHeight"]) == (390, 750)
    assert list(first.session.live_pages) == ["t1"]
    # One picture of one page: the second screen takes the first's.
    taken = first.mux.methods.count(_STILL)
    assert taken == 1, f"{taken} stills for one change"

    first.mux.responses[_STILL] = {"data": _SHARP}
    first.viewer.say(type="mouse", event="mouseWheel", x=5, y=6, deltaX=0, deltaY=10)
    await _rest(clock)
    held = first.session.fit.applied("t1")
    assert held is not None and (held.width, held.height) == (390, 700)
    await _leave(first)
    await _leave(second)


async def test_what_answers_an_input_is_streamed_at_once_even_on_a_page_long_at_rest(
    clock: LoopClock,
) -> None:
    run = await _phone(clock)

    run.viewer.say(type="mouse", event="mouseWheel", x=5, y=6, deltaX=0, deltaY=10)
    await _settle()
    run.frame("<scrolled>")
    await _rest(clock)
    assert _shown(run) == ["<scrolled>", _SHARP]
    await _leave(run)


async def test_a_still_as_old_as_the_last_change_is_taken_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    run.mux.responses[_STILL] = {"data": _sharp(1)}
    size = Viewport(width=390, height=700, scale=2)
    page = LivePage(sharp=(_SHARP, size, 100.0))
    stream = live_stream.Stream(target_id="t1", page_session="s1", painted_at=100.0, page=page)
    _clocked(monkeypatch, 101.0)

    frame = await screencast._still(cast(CdpMux, run.mux), stream, size)

    assert frame is not None and frame.data == _sharp(1)


@pytest.mark.parametrize(("at", "after_rest"), [(99.5, False), (100.0, True)])
async def test_a_frame_answers_an_input_only_until_the_time_for_answers_is_over(
    monkeypatch: pytest.MonkeyPatch, at: float, after_rest: bool
) -> None:
    run = _Run()
    page = LivePage(answering_until=100.0)
    stream = live_stream.Stream(target_id="t1", page_session="s1", painted_at=0.0, page=page)
    frames: asyncio.Queue[live_stream.Frame] = asyncio.Queue(maxsize=1)
    _clocked(monkeypatch, at)

    screencast._on_screencast_frame(
        run.session, stream, frames, set(), {"data": "", "sessionId": 1}
    )

    assert frames.get_nowait().after_rest is after_rest


async def test_a_tap_elsewhere_gives_the_page_that_screens_size_only_once_it_is_released(
    clock: LoopClock,
) -> None:
    """Resized between the press and its release, the page would take the release somewhere else."""
    run = await _phone(clock)
    held = run.session.fit.applied("t1")
    assert held is not None
    await run.session.fit.used_by("a laptop", "t1")
    tap = {"type": "mouse", "x": 5, "y": 6, "button": "left"}

    run.viewer.say(**tap, event="mousePressed")
    await _settle()
    assert run.session.fit.applied("t1") is None

    run.viewer.say(**tap, event="mouseReleased")
    await _settle()
    assert run.session.fit.applied("t1") == held
    await _leave(run)


@pytest.mark.regression
async def test_a_viewer_leaving_mid_still_leaves_the_others_nothing_to_doubt() -> None:
    """The page's every later frame was then taken for that still's echo, so the other screen stopped."""
    run = _Run()
    run.mux.hang_on = _STILL
    stream = live_stream.Stream(target_id="t1", page_session="s1")
    size = Viewport(width=390, height=700, scale=2)
    taking = asyncio.create_task(screencast._still(cast(CdpMux, run.mux), stream, size))
    await _settle()

    taking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await taking

    assert stream.page.echoes_until == float("-inf")
