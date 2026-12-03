import asyncio
from datetime import datetime, timedelta
from hashlib import sha256

import pytest

from app.constants.browser import (
    BrowserSessionStatus,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
from app.schemas.browser import BrowserAction, BrowserHandoffSnapshot, BrowserTaskSecret
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.native import cards
from app.services.browser.native.cards import (
    flush,
    photograph,
    show_handoff,
    show_result,
    show_session,
    show_step,
)
from app.services.browser.native.live import NativeBrowser
from shared.py.conversation_wire import ToolDataEntry
from tests.unit.services.browser.native.conftest import FakeDriver, native_browser

_SECRET = "hunter22"  # nosec B105 -- a test value standing for a user's secret


class _Seams:
    """What the cards reach outside themselves: the run's stream, the shot store and the replay links."""

    def __init__(self) -> None:
        self.written: list[ToolDataEntry] = []
        self.uploads: list[tuple[bytes, str, int]] = []
        self.gates: dict[int, asyncio.Event] = {}
        self.stored: dict[int, str | None] = {}
        self.replays: list[tuple[str, list[str]]] = []

    def write(self, chunk: dict[str, ToolDataEntry]) -> None:
        self.written.append(chunk["tool_data"])

    async def publish(self, photo: bytes, session_id: str, index: int) -> str | None:
        if index in self.gates:
            await self.gates[index].wait()
        self.uploads.append((photo, session_id, index))
        return self.stored.get(index, f"https://shots.test/{session_id}/{index}.jpg")

    async def replay(self, session_id: str, shots: list[str]) -> str:
        self.replays.append((session_id, list(shots)))
        return f"https://replay.test/{session_id}"

    def cards(self) -> list[dict[str, object]]:
        found = []
        for entry in self.written:
            assert entry["tool_name"] == "browser_task_data"
            assert datetime.fromisoformat(entry["timestamp"]).utcoffset() == timedelta(0)
            data = entry["data"]
            assert isinstance(data, dict)
            found.append(data)
        return found


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> _Seams:
    fake = _Seams()
    monkeypatch.setattr(cards, "current_stream_writer", lambda: fake.write)
    monkeypatch.setattr(cards, "publish_step_screenshot", fake.publish)
    monkeypatch.setattr(cards, "create_replay_link", fake.replay)
    return fake


def _browser() -> NativeBrowser:
    secrets = RunSecrets({"pw": BrowserTaskSecret(value=_SECRET, site="shop.test")})
    return native_browser(FakeDriver(), secrets=secrets)


def _step(browser: NativeBrowser, caption: str, photo: bytes | None = b"jpeg") -> None:
    show_step(
        browser,
        caption=caption,
        actions=[BrowserAction(name="input", inputs={"index": 2, "text": _SECRET}, target="pw")],
        url=f"https://shop.test/?p={_SECRET}",
        title="Cart",
        photo=photo,
    )


async def test_step_cards_go_out_in_order_even_when_an_earlier_upload_is_slow(
    seams: _Seams,
) -> None:
    browser = _browser()
    seams.gates[1] = asyncio.Event()
    _step(browser, "first")
    _step(browser, "second")
    assert browser.card_publish is not None
    assert browser.card_publish.get_name() == "native_step_card"
    await asyncio.sleep(0)
    assert seams.written == []
    seams.gates[1].set()
    await flush(browser)
    assert [(card["index"], card["goal"]) for card in seams.cards()] == [
        (1, "first"),
        (2, "second"),
    ]
    assert browser.record.steps == 2
    assert browser.record.shots == ["https://shots.test/s1/1.jpg", "https://shots.test/s1/2.jpg"]


async def test_a_step_card_carries_its_redacted_caption_inputs_and_url_and_its_frame_digest(
    seams: _Seams,
) -> None:
    browser = _browser()
    _step(browser, f"Typed {_SECRET}", photo=b"frame")
    await flush(browser)
    [card] = seams.cards()
    assert _SECRET not in str(card)
    assert card["goal"] == "Typed [hidden]"
    assert card["actions"] == [
        {"name": "input", "inputs": {"index": 2, "text": "[hidden]"}, "target": "pw"}
    ]
    assert card["url"] == "https://shop.test/?p=[hidden]"
    assert card["title"] == "Cart"
    assert card["frame_digest"] == sha256(b"frame").hexdigest()
    assert card["screenshot"] == "https://shots.test/s1/1.jpg"
    assert seams.uploads == [(b"frame", "s1", 1)]


async def test_a_step_with_no_photo_publishes_none_and_has_no_digest(seams: _Seams) -> None:
    browser = _browser()
    show_step(browser, caption="Scrolled", actions=[], url=None, title=None, photo=None)
    await flush(browser)
    [card] = seams.cards()
    assert (card["url"], card["screenshot"], card["frame_digest"]) == (None, None, None)
    assert seams.uploads == []
    assert browser.record.shots == []


async def test_a_shot_the_store_did_not_keep_is_left_out_of_the_recap(seams: _Seams) -> None:
    browser = _browser()
    seams.stored[1] = None
    _step(browser, "first")
    await flush(browser)
    assert seams.cards()[0]["screenshot"] is None
    assert browser.record.shots == []


async def test_flush_with_nothing_shown_returns() -> None:
    await flush(_browser())


@pytest.mark.parametrize("error", [RuntimeError, TimeoutError, ValueError, KeyError])
async def test_a_page_that_answers_no_capture_yields_no_photo(error: type[Exception]) -> None:
    driver = FakeDriver()
    driver.photo = error("navigating")
    assert await photograph(native_browser(driver)) is None


async def test_a_capture_returns_the_pages_photo() -> None:
    assert await photograph(native_browser(FakeDriver())) == b"jpeg"


async def test_an_unexpected_capture_failure_is_raised() -> None:
    driver = FakeDriver()
    driver.photo = OSError("disk")
    with pytest.raises(OSError, match="disk"):
        await photograph(native_browser(driver))


async def test_the_result_card_comes_after_every_step_card_with_the_replay_link(
    seams: _Seams,
) -> None:
    browser = _browser()
    seams.gates[1] = asyncio.Event()
    _step(browser, "first")
    asyncio.get_running_loop().call_soon(seams.gates[1].set)
    await show_result(browser, f"Paid with {_SECRET}")
    step, result = seams.cards()
    assert step["kind"] == "step"
    assert result == {
        "kind": "result",
        "status": BrowserSessionStatus.COMPLETED.value,
        "success": True,
        "summary": "Paid with [hidden]",
        "steps": 1,
        "replay_url": "https://replay.test/s1",
        "user_notes": [],
        "redirects": [],
    }
    assert seams.replays == [("s1", ["https://shots.test/s1/1.jpg"])]


async def test_a_session_card_names_its_task_redacted_and_its_session(seams: _Seams) -> None:
    show_session(_browser(), f"Log in with {_SECRET}")
    [card] = seams.cards()
    assert (card["kind"], card["task"], card["status"], card["session_id"]) == (
        "session",
        "Log in with [hidden]",
        BrowserSessionStatus.RUNNING.value,
        "s1",
    )


async def test_a_handoff_card_shows_its_reason_redacted(seams: _Seams) -> None:
    handoff = BrowserHandoffSnapshot(
        handoff_id="h1",
        category=SensitiveCategory.CREDENTIALS,
        mode=HandoffMode.TAKE_OVER,
        reason=f"Type {_SECRET} yourself",
        status=HandoffStatus.PENDING,
    )
    show_handoff(_browser(), handoff)
    [card] = seams.cards()
    assert (card["handoff_id"], card["reason"], card["status"]) == (
        "h1",
        "Type [hidden] yourself",
        HandoffStatus.PENDING.value,
    )
