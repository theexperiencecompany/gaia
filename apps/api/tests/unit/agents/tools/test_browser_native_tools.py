from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace

import fakeredis.aioredis
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import ValidationError
import pytest

from app.agents.tools import browser_native_tools as tools
from app.constants.browser_native import (
    BROWSER_CLOSED,
    BROWSER_RATE_LIMIT_FEATURE,
    GUESSED_VALUES_HEADER,
    NO_BROWSER_OPEN,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_SITE_CHANGED,
    UNSAFE_URL,
    NativeHandoffKind,
)
from app.models.chat_models import ConversationSource
from app.schemas.browser import BrowserTaskSecret
from app.services.browser.native import cards
from app.services.browser.native.live import BrowserOwner, NativeBrowser
from app.services.browser.native.steps import BrowserStep, Click, Navigate, Scroll
from app.services.browser.native.store import load_record
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserTaskFinished
from tests.unit.services.browser.native.conftest import FakeDriver, element, native_browser

pytestmark = pytest.mark.unit

_USER = "6812f0b3c9a14e2b7d5a91cc"
_CONFIG: RunnableConfig = {"configurable": {"user_id": _USER, "conversation_id": "c1"}}
_SNAPSHOT = "<page>[1]<button>Pay</button></page>"
_SAFE_URL = "https://shop.test/cart"


@dataclass
class _Native:
    """The native browser service as the tools reach it: what each seam was asked, and what it answers."""

    browser: NativeBrowser
    open_browser: NativeBrowser | None = None
    created: bool = True
    owners: list[BrowserOwner] = field(default_factory=list)
    opened: list[tuple[str, dict[str, BrowserTaskSecret]]] = field(default_factory=list)
    charges: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    charged: list[tuple[str, str]] = field(default_factory=list)
    ran: list[tuple[list[BrowserStep], bool]] = field(default_factory=list)
    step_lines: list[str] = field(default_factory=lambda: ["Clicked [1] Pay"])
    snapshots: int = 0
    filled: list[tuple[str, str]] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    handed: list[tuple[str, NativeHandoffKind]] = field(default_factory=list)
    sessions_shown: list[str] = field(default_factory=list)
    results_shown: list[str] = field(default_factory=list)
    closed: list[NativeBrowser] = field(default_factory=list)
    captured: list[tuple[UserId, BrowserTaskFinished]] = field(default_factory=list)


@pytest.fixture
def native(monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis) -> _Native:
    seen = _Native(
        browser=native_browser(
            FakeDriver({1: element("Pay", tag="button")}),
            owner=BrowserOwner(user_id=_USER, conversation_id="c1"),
        )
    )
    seen.open_browser = seen.browser

    def mine(browser: NativeBrowser) -> None:
        assert browser is seen.browser

    async def open_browser(
        owner: BrowserOwner,
        start_url: str,
        secrets: dict[str, BrowserTaskSecret],
        charge: Callable[[], Awaitable[None]],
    ) -> tuple[NativeBrowser, bool]:
        seen.owners.append(owner)
        seen.opened.append((start_url, secrets))
        seen.charges.append(charge)
        return seen.browser, seen.created

    async def attached_browser(owner: BrowserOwner) -> NativeBrowser | None:
        seen.owners.append(owner)
        live = seen.open_browser
        return live if live is not None and live.owner == owner else None

    async def enforce_tiered_limit(user_id: str, feature: str) -> None:
        seen.charged.append((user_id, feature))

    async def run_steps(
        browser: NativeBrowser, steps: list[BrowserStep], *, approved: bool = False
    ) -> list[str]:
        mine(browser)
        seen.ran.append((steps, approved))
        return seen.step_lines

    async def take_snapshot(browser: NativeBrowser) -> str:
        mine(browser)
        seen.snapshots += 1
        return _SNAPSHOT

    async def fill(browser: NativeBrowser, goal: str, done_when: str) -> str:
        mine(browser)
        seen.filled.append((goal, done_when))
        return "Jev ran on the form"

    async def read_page(browser: NativeBrowser, query: str) -> str:
        mine(browser)
        seen.reads.append(query)
        return "The total is $8"

    async def hand_over(browser: NativeBrowser, reason: str, kind: NativeHandoffKind) -> str:
        mine(browser)
        seen.handed.append((reason, kind))
        return "The user finished the step in the live browser."

    def show_session(browser: NativeBrowser, task: str) -> None:
        mine(browser)
        seen.sessions_shown.append(task)

    async def show_result(browser: NativeBrowser, summary: str) -> None:
        mine(browser)
        seen.results_shown.append(summary)

    async def close_browser(browser: NativeBrowser) -> None:
        seen.closed.append(browser)

    def capture(user: UserId, event: BrowserTaskFinished) -> None:
        seen.captured.append((user, event))

    for name, seam in {
        "open_browser": open_browser,
        "attached_browser": attached_browser,
        "enforce_tiered_limit": enforce_tiered_limit,
        "run_steps": run_steps,
        "take_snapshot": take_snapshot,
        "fill": fill,
        "read_page": read_page,
        "hand_over": hand_over,
        "close_browser": close_browser,
        "capture": capture,
    }.items():
        monkeypatch.setattr(tools, name, seam)
    monkeypatch.setattr(cards, "show_session", show_session)
    monkeypatch.setattr(cards, "show_result", show_result)
    return seen


async def _call(
    tool: BaseTool, args: dict[str, object], config: RunnableConfig = _CONFIG
) -> object:
    return await tool.ainvoke(args, config=config)


async def _touched(native: _Native) -> bool:
    """Whether the call saved the browser's record, restarting its idle window."""
    return await load_record(native.browser.owner.conversation_id) is not None


class TestOwner:
    async def test_the_owner_is_the_runs_user_conversation_request_source_and_stream(
        self, native: _Native
    ) -> None:
        config: RunnableConfig = {
            "configurable": {
                "user_id": _USER,
                "conversation_id": "c1",
                "thread_id": "c1::executor",
                "root_request_id": "req-1",
                "conversation_source": "telegram",
                "stream_id": "stream-1",
            }
        }

        await _call(tools.browser_snapshot, {}, config)

        assert native.owners == [
            BrowserOwner(
                user_id=_USER,
                conversation_id="c1",
                root_request_id="req-1",
                source=ConversationSource.TELEGRAM,
                stream_id="stream-1",
            )
        ]

    async def test_with_no_conversation_the_thread_names_it(self, native: _Native) -> None:
        config: RunnableConfig = {"configurable": {"user_id": _USER, "thread_id": "t1"}}

        await _call(tools.browser_snapshot, {}, config)

        assert native.owners == [BrowserOwner(user_id=_USER, conversation_id="t1")]

    @pytest.mark.parametrize(
        "configurable",
        [{"conversation_id": "c1"}, {"user_id": _USER}, {"user_id": "", "conversation_id": "c1"}],
    )
    async def test_a_call_with_no_user_or_conversation_raises(
        self, native: _Native, configurable: dict[str, object]
    ) -> None:
        with pytest.raises(
            ValueError, match=r"^A browser tool ran with no user or conversation in its config\.$"
        ):
            await _call(tools.browser_snapshot, {}, {"configurable": configurable})

        assert native.owners == []


class TestBrowserOpen:
    async def test_a_new_browser_shows_its_session_card_and_answers_with_the_page(
        self, native: _Native
    ) -> None:
        secrets = {"pin": BrowserTaskSecret(value="4242", site="shop.test")}

        answer = await _call(
            tools.browser_open,
            {"task": "buy the mug", "url": _SAFE_URL, "secrets": secrets},
        )

        assert answer == f"Clicked [1] Pay\n{_SNAPSHOT}"
        assert native.opened == [(_SAFE_URL, secrets)]
        assert native.owners[0].user_id == _USER
        assert native.sessions_shown == ["buy the mug"]
        assert native.ran == [([Navigate(action="navigate", url=_SAFE_URL)], False)]
        assert native.snapshots == 1
        assert await _touched(native)

    async def test_opening_charges_the_users_browser_quota(self, native: _Native) -> None:
        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})

        assert native.charged == []
        await native.charges[0]()
        assert native.charged == [(_USER, BROWSER_RATE_LIMIT_FEATURE)]

    async def test_no_secrets_opens_with_none(self, native: _Native) -> None:
        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})

        assert native.opened == [(_SAFE_URL, {})]

    async def test_reusing_the_open_browser_shows_no_new_session(self, native: _Native) -> None:
        native.created = False

        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})

        assert native.sessions_shown == []
        assert len(native.ran) == 1

    async def test_an_unsafe_url_is_refused_before_any_browser_opens(self, native: _Native) -> None:
        url = "file:///etc/passwd"
        with pytest.raises(ValidationError) as refused:
            Navigate(action="navigate", url=url)

        answer = await _call(tools.browser_open, {"task": "read it", "url": url})

        assert answer == UNSAFE_URL.format(url=url, error=refused.value.errors()[0]["msg"])
        assert native.opened == []


class TestNoBrowserOpen:
    @pytest.mark.parametrize(
        ("tool", "args"),
        [
            (tools.browser_snapshot, {}),
            (tools.browser_act, {"steps": [{"action": "click", "index": 1}]}),
            (
                tools.browser_submit,
                {"index": 1, "label": "Pay", "site": "shop.test", "why": "It pays."},
            ),
            (tools.browser_fill, {"goal": "fill it", "done_when": "filled"}),
            (tools.browser_read, {"query": "the total"}),
            (tools.browser_handoff, {"reason": "sign in", "kind": "sign_in"}),
            (tools.browser_close, {"summary": "done"}),
        ],
    )
    async def test_every_tool_says_to_open_one_first(
        self, native: _Native, tool: BaseTool, args: dict[str, object]
    ) -> None:
        native.open_browser = None

        assert await _call(tool, args) == NO_BROWSER_OPEN
        assert (native.ran, native.snapshots, native.closed) == ([], 0, [])
        assert not await _touched(native)


class TestBrowserTools:
    async def test_snapshot_answers_with_the_page(self, native: _Native) -> None:
        assert await _call(tools.browser_snapshot, {}) == _SNAPSHOT
        assert await _touched(native)

    async def test_act_runs_the_steps_unapproved_and_says_the_guesses(
        self, native: _Native
    ) -> None:
        native.browser.record.guesses["Size"] = "M"

        answer = await _call(
            tools.browser_act,
            {"steps": [{"action": "click", "index": 1}, {"action": "scroll", "down": True}]},
        )

        assert answer == f"Clicked [1] Pay\n{GUESSED_VALUES_HEADER}\n- Size: M\n{_SNAPSHOT}"
        assert native.ran == [
            ([Click(action="click", index=1), Scroll(action="scroll", down=True)], False)
        ]
        assert await _touched(native)

    async def test_submit_clicks_the_approved_element(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 1, "label": " Pay ", "site": "www.shop.test", "why": "It pays $8."},
        )

        assert answer == f"Clicked [1] Pay\n{_SNAPSHOT}"
        assert native.ran == [([Click(action="click", index=1)], True)]
        assert await _touched(native)

    async def test_submit_refuses_a_page_that_left_the_approved_site(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 1, "label": "Pay", "site": "pay.test", "why": "It pays."},
        )

        assert answer == SUBMIT_SITE_CHANGED.format(site="pay.test", actual="shop.test")
        assert native.ran == []

    async def test_submit_refuses_an_element_whose_label_changed(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 1, "label": "Cancel", "site": "shop.test", "why": "It cancels."},
        )

        assert answer == SUBMIT_LABEL_CHANGED.format(index=1, actual="Pay", label="Cancel")
        assert native.ran == []

    async def test_submit_refuses_an_element_that_is_gone(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 9, "label": "Pay", "site": "shop.test", "why": "It pays."},
        )

        assert answer == SUBMIT_LABEL_CHANGED.format(index=9, actual="", label="Pay")
        assert native.ran == []

    async def test_fill_answers_with_jevs_report_and_the_page(self, native: _Native) -> None:
        answer = await _call(tools.browser_fill, {"goal": "fill the address", "done_when": "set"})

        assert answer == f"Jev ran on the form\n{_SNAPSHOT}"
        assert native.filled == [("fill the address", "set")]
        assert await _touched(native)

    async def test_read_answers_with_what_the_page_says(self, native: _Native) -> None:
        assert await _call(tools.browser_read, {"query": "the total"}) == "The total is $8"
        assert native.reads == ["the total"]
        assert native.snapshots == 0
        assert await _touched(native)

    async def test_handoff_answers_with_the_users_outcome_and_the_page(
        self, native: _Native
    ) -> None:
        answer = await _call(
            tools.browser_handoff, {"reason": "sign in to the shop", "kind": "sign_in"}
        )

        assert answer == f"The user finished the step in the live browser.\n{_SNAPSHOT}"
        assert native.handed == [("sign in to the shop", NativeHandoffKind.SIGN_IN)]
        assert await _touched(native)


class TestBrowserClose:
    async def test_close_shows_the_result_closes_and_returns_the_guesses(
        self, native: _Native, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tools, "time", SimpleNamespace(time=lambda: 12.5))
        owner = BrowserOwner(
            user_id=_USER, conversation_id="c1", source=ConversationSource.TELEGRAM
        )
        native.browser = native.open_browser = native_browser(owner=owner)
        native.browser.record.guesses["Size"] = "M"
        native.browser.record.steps = 4
        native.browser.record.opened_at = 10.0

        config: RunnableConfig = {
            "configurable": {
                "user_id": _USER,
                "conversation_id": "c1",
                "conversation_source": "telegram",
            }
        }

        answer = await _call(tools.browser_close, {"summary": "Bought the mug"}, config)

        assert answer == f"{BROWSER_CLOSED}\n{GUESSED_VALUES_HEADER}\n- Size: M"
        assert native.results_shown == ["Bought the mug"]
        assert native.closed == [native.browser]
        assert native.captured == [
            (UserId(_USER), BrowserTaskFinished(steps=4, duration_ms=2500, source="bot"))
        ]

    async def test_a_run_with_no_source_captures_none(self, native: _Native) -> None:
        answer = await _call(tools.browser_close, {"summary": "Bought the mug"})

        assert answer == BROWSER_CLOSED
        [(_, event)] = native.captured
        assert event.source is None
