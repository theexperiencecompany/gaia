from __future__ import annotations

import time

import fakeredis.aioredis
import pytest

from app.config.settings import settings
from app.constants.browser import OUT_OF_TIME_KEPT, BrowserEnd
from app.schemas.browser import BrowserTaskFrame
from app.services.browser import run_stop
from app.services.browser.ending import Ending
from app.services.browser.exceptions import BrowserUnavailableError
from app.services.browser.names import browser_key, conversation_of
from app.services.browser.sinks import CardSink
from app.services.browser.store import BrowserRecord, BrowserRun, load_record, save_record
from shared.py.conversation_wire import ToolDataEntry
from tests.unit.services.browser.conftest import record

pytestmark = pytest.mark.unit

_RUN = "run-1"
_UNREACHABLE = "I couldn't reach shop.test: ERR_CONNECTION_REFUSED"


@pytest.fixture
def ended(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> list[Ending]:
    endings: list[Ending] = []

    async def shown(entry: ToolDataEntry, words: str) -> None:
        raise AssertionError("the stop only hands the sink on")

    monkeypatch.setattr(run_stop, "stream_sink", lambda: shown)

    async def end_browser(conversation_id: str, ending: Ending, show: CardSink) -> bool:
        assert conversation_id == "c1"
        assert show is shown
        endings.append(ending)
        return True

    monkeypatch.setattr(run_stop, "end_browser", end_browser)
    return endings


async def _saved(run: BrowserRun) -> None:
    browser = record()
    browser.run = run
    browser.frames = [
        BrowserTaskFrame(url="https://r2/1.jpg", caption="Opened shop.test"),
        BrowserTaskFrame(url="https://r2/2.jpg", caption='Typed "Ada" into Name'),
    ]
    await save_record("c1", browser)


async def test_a_run_whose_users_site_was_unreachable_ends_with_that_message(
    ended: list[Ending],
) -> None:
    await _saved(BrowserRun(stream_id=_RUN, unreachable=_UNREACHABLE))

    said = await run_stop.stop_run("c1", _RUN)

    assert said == _UNREACHABLE
    assert ended == [Ending(BrowserEnd.UNREACHABLE, _UNREACHABLE)]


@pytest.fixture
def paused(monkeypatch: pytest.MonkeyPatch, ended: list[Ending]) -> list[Ending]:
    endings: list[Ending] = []

    async def pause_browser(
        conversation_id: str, held: BrowserRecord, ending: Ending, show: CardSink
    ) -> None:
        assert conversation_of(conversation_id) == "c1"
        assert held.run.stream_id == _RUN
        assert show is run_stop.stream_sink()
        endings.append(ending)

    monkeypatch.setattr(run_stop, "pause_browser", pause_browser)
    return endings


async def test_a_run_past_its_cap_keeps_its_page_and_says_what_was_and_was_not_done(
    ended: list[Ending], paused: list[Ending]
) -> None:
    """Prod run fbc00d39: a form 50 steps in was closed at the cap, and carrying on started from nothing."""
    started = time.time() - settings.BROWSER_RUN_CAP_SECONDS - 1
    await _saved(BrowserRun(stream_id=_RUN, started_at=started))

    said = await run_stop.stop_run("c1", _RUN)

    assert said is not None
    assert "Opened shop.test" in said
    assert 'Typed "Ada" into Name' in said
    assert "Buy the cart is not finished" in said
    assert said.endswith(OUT_OF_TIME_KEPT)
    assert paused == [Ending(BrowserEnd.OUT_OF_TIME, said)]
    assert ended == []


async def test_a_run_past_its_cap_whose_page_is_gone_does_not_say_it_was_kept(
    ended: list[Ending], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def pause_browser(*_: object) -> None:
        raise BrowserUnavailableError("The browser host did not answer.")

    monkeypatch.setattr(run_stop, "pause_browser", pause_browser)
    started = time.time() - settings.BROWSER_RUN_CAP_SECONDS - 1
    await _saved(BrowserRun(stream_id=_RUN, started_at=started))

    said = await run_stop.stop_run("c1", _RUN)

    assert said is not None
    assert said.endswith("Buy the cart is not finished.")


async def test_a_run_inside_its_cap_goes_on(ended: list[Ending]) -> None:
    await _saved(BrowserRun(stream_id=_RUN))

    assert await run_stop.stop_run("c1", _RUN) is None
    assert ended == []
    assert await load_record("c1") is not None


async def test_another_runs_stop_does_not_end_this_one(ended: list[Ending]) -> None:
    await _saved(BrowserRun(stream_id="run-0", unreachable=_UNREACHABLE, started_at=0.0))

    assert await run_stop.stop_run("c1", _RUN) is None
    assert ended == []


async def test_no_browser_means_no_stop(ended: list[Ending]) -> None:
    assert await run_stop.stop_run("c1", _RUN) is None


def test_the_out_of_time_status_names_the_minutes_the_last_steps_and_the_task() -> None:
    browser = record()
    browser.run = BrowserRun(stream_id=_RUN, started_at=100.0)
    browser.frames = [
        BrowserTaskFrame(url="1.jpg", caption="Opened shop.test"),
        BrowserTaskFrame(url="2.jpg", caption="Opened shop.test"),
        BrowserTaskFrame(url="3.jpg", caption="Typed Ada"),
        BrowserTaskFrame(url="4.jpg"),
    ]

    assert run_stop._out_of_time_status(browser, 100.0 + 12 * 60 + 20) == (
        "I stopped after 12 minutes in the browser on Buy the cart. "
        "Done: Opened shop.test; Typed Ada. Not done: Buy the cart is not finished."
    )


def test_the_out_of_time_status_says_nothing_was_done_when_no_step_was_captioned() -> None:
    browser = record()
    browser.run = BrowserRun(stream_id=_RUN, started_at=0.0)

    assert "Done: nothing yet." in run_stop._out_of_time_status(browser, 60.0)


async def test_a_run_past_its_cap_in_a_named_browser_is_stopped_beside_one_another_run_drives(
    paused: list[Ending],
) -> None:
    await _saved(BrowserRun(stream_id="run-0"))
    mine = record("s2")
    mine.run = BrowserRun(stream_id=_RUN, started_at=0.0)
    await save_record(browser_key("c1", "Tally"), mine)

    assert await run_stop.stop_run("c1", _RUN) is not None
    assert [ending.end for ending in paused] == [BrowserEnd.OUT_OF_TIME]
