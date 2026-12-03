from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import re

import fakeredis.aioredis
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import ValidationError
import pytest

from app.agents.tools import browser_native_tools as tools
from app.constants.browser import HandoffMode
from app.constants.browser_native import (
    BROWSER_CLOSED,
    BROWSER_RATE_LIMIT_FEATURE,
    GUESSED_VALUES_HEADER,
    NO_BROWSER_OPEN,
    SUBMIT_KIND_CHANGED,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_SITE_CHANGED,
    UNSAFE_URL,
    BrowserEnd,
    IrreversibleKind,
    NativeHandoffKind,
)
from app.models.chat_models import ConversationSource
from app.schemas.browser import BrowserSecret
from app.services.browser.exceptions import BrowserNotOpen
from app.services.browser.native import cards, live
from app.services.browser.native.approval import SubmitApproval, approved_index
from app.services.browser.native.ending import Ending
from app.services.browser.native.live import BrowserOwner, NativeBrowser
from app.services.browser.native.sinks import CardSink
from app.services.browser.native.steps import BrowserStep, Click, Navigate, Scroll
from app.services.browser.native.store import load_record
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
    opened: list[tuple[str, str, dict[str, BrowserSecret]]] = field(default_factory=list)
    charges: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    charged: list[tuple[str, str]] = field(default_factory=list)
    ran: list[list[BrowserStep]] = field(default_factory=list)
    clicked: list[SubmitApproval] = field(default_factory=list)
    step_lines: list[str] = field(default_factory=lambda: ["Clicked [1] Pay"])
    snapshots: int = 0
    filled: list[tuple[str, str]] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    handed: list[tuple[str, NativeHandoffKind, HandoffMode]] = field(default_factory=list)
    sessions_shown: list[str] = field(default_factory=list)
    ended: list[tuple[str, Ending]] = field(default_factory=list)


@pytest.fixture
def native(monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis) -> _Native:
    seen = _Native(
        browser=native_browser(
            FakeDriver({1: element("Pay", tag="button")}),
            owner=BrowserOwner(user_id=_USER, conversation_id="c1"),
        )
    )
    seen.open_browser = seen.browser
    seen.browser.snapshotted = True
    # Open in this process, as open_browser leaves it: each call saves it afterwards.
    monkeypatch.setattr(live, "_LIVE", {seen.browser.owner.conversation_id: seen.browser})

    def mine(browser: NativeBrowser) -> None:
        assert browser is seen.browser

    async def open_browser(
        owner: BrowserOwner,
        start_url: str,
        task: str,
        secrets: dict[str, BrowserSecret],
        charge: Callable[[], Awaitable[None]],
    ) -> tuple[NativeBrowser, bool]:
        seen.owners.append(owner)
        seen.opened.append((start_url, task, secrets))
        seen.charges.append(charge)
        return seen.browser, seen.created

    async def attached_browser(owner: BrowserOwner) -> NativeBrowser | None:
        seen.owners.append(owner)
        live = seen.open_browser
        return live if live is not None and live.owner == owner else None

    async def enforce_tiered_limit(user_id: str, feature: str) -> None:
        seen.charged.append((user_id, feature))

    async def run_steps(browser: NativeBrowser, steps: list[BrowserStep]) -> list[str]:
        mine(browser)
        seen.ran.append(steps)
        return seen.step_lines

    async def open_page(browser: NativeBrowser, opening: Navigate) -> list[str]:
        return await run_steps(browser, [opening])

    async def click_approved(browser: NativeBrowser, approval: SubmitApproval) -> str:
        mine(browser)
        await approved_index(browser, approval)
        seen.clicked.append(approval)
        return seen.step_lines[0]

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

    async def hand_over(
        browser: NativeBrowser, reason: str, kind: NativeHandoffKind, mode: HandoffMode
    ) -> str:
        mine(browser)
        seen.handed.append((reason, kind, mode))
        return "Handed over."

    def show_session(browser: NativeBrowser, task: str) -> None:
        mine(browser)
        seen.sessions_shown.append(task)

    async def end_browser(conversation_id: str, ending: Ending, show: CardSink) -> bool:
        seen.ended.append((conversation_id, ending))
        return True

    for name, seam in {
        "open_browser": open_browser,
        "attached_browser": attached_browser,
        "enforce_tiered_limit": enforce_tiered_limit,
        "run_steps": run_steps,
        "open_page": open_page,
        "click_approved": click_approved,
        "take_snapshot": take_snapshot,
        "fill": fill,
        "read_page": read_page,
        "hand_over": hand_over,
        "end_browser": end_browser,
    }.items():
        monkeypatch.setattr(tools, name, seam)
    monkeypatch.setattr(cards, "show_session", show_session)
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

        with pytest.raises(BrowserNotOpen):  # the fixture's browser is the plain owner's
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

    @pytest.mark.parametrize(
        "configurable",
        [
            {"conversation_id": "c1"},
            {"user_id": _USER},
            {"user_id": "", "conversation_id": "c1"},
            # S13: the executor's derived thread once stood in for the conversation.
            {"user_id": _USER, "thread_id": "t1"},
        ],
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
        secrets = {"pin": BrowserSecret(value="4242", site="shop.test")}

        answer = await _call(
            tools.browser_open,
            {"task": "buy the mug", "url": _SAFE_URL, "secrets": secrets},
        )

        assert answer == f"Clicked [1] Pay\n{_SNAPSHOT}"
        assert native.opened == [(_SAFE_URL, "buy the mug", secrets)]
        assert native.owners[0].user_id == _USER
        assert native.sessions_shown == ["buy the mug"]
        assert native.ran == [[Navigate(action="navigate", url=_SAFE_URL)]]
        assert native.snapshots == 1
        assert await _touched(native)

    async def test_opening_charges_the_users_browser_quota(self, native: _Native) -> None:
        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})

        assert native.charged == []
        await native.charges[0]()
        assert native.charged == [(_USER, BROWSER_RATE_LIMIT_FEATURE)]

    async def test_no_secrets_opens_with_none(self, native: _Native) -> None:
        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})

        assert native.opened == [(_SAFE_URL, "buy the mug", {})]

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
                {"index": 1, "label": "Pay", "site": "shop.test", "kind": "pay", "why": "It pays."},
            ),
            (tools.browser_fill, {"goal": "fill it", "done_when": "filled"}),
            (tools.browser_read, {"query": "the total"}),
            (
                tools.browser_handoff,
                {"reason": "sign in", "kind": "sign_in", "mode": "take_over"},
            ),
            (tools.browser_close, {"summary": "done"}),
        ],
    )
    async def test_every_tool_says_to_open_one_first(
        self, native: _Native, tool: BaseTool, args: dict[str, object]
    ) -> None:
        native.open_browser = None

        with pytest.raises(BrowserNotOpen, match=re.escape(NO_BROWSER_OPEN)):
            await _call(tool, args)
        assert (native.ran, native.snapshots, native.ended) == ([], 0, [])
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
        assert native.ran == [[Click(action="click", index=1), Scroll(action="scroll", down=True)]]
        assert await _touched(native)

    async def test_submit_clicks_the_approved_element(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {
                "index": 1,
                "label": " Pay ",
                "site": "www.shop.test",
                "kind": "pay",
                "why": "It pays $8.",
            },
        )

        assert answer == f"Clicked [1] Pay\n{_SNAPSHOT}"
        assert native.clicked == [
            SubmitApproval(index=1, label=" Pay ", site="www.shop.test", kind=IrreversibleKind.PAY)
        ]
        assert await _touched(native)

    async def test_submit_refuses_a_page_that_left_the_approved_site(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 1, "label": "Pay", "site": "pay.test", "kind": "pay", "why": "It pays."},
        )

        assert answer == SUBMIT_SITE_CHANGED.format(site="pay.test", actual="shop.test")
        assert native.clicked == []

    async def test_submit_refuses_an_element_whose_label_changed(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {
                "index": 1,
                "label": "Cancel",
                "site": "shop.test",
                "kind": "delete",
                "why": "It cancels.",
            },
        )

        assert answer == SUBMIT_LABEL_CHANGED.format(index=1, actual="Pay", label="Cancel")
        assert native.clicked == []

    async def test_submit_refuses_an_element_that_is_gone(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 9, "label": "Pay", "site": "shop.test", "kind": "pay", "why": "It pays."},
        )

        assert answer == SUBMIT_LABEL_CHANGED.format(index=9, actual="", label="Pay")
        assert native.clicked == []

    async def test_submit_refuses_an_approval_of_a_lesser_kind(self, native: _Native) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 1, "label": "Pay", "site": "shop.test", "kind": "submit", "why": "Sends it."},
        )

        assert answer == SUBMIT_KIND_CHANGED.format(
            index=1, label="Pay", actual="pay", kind="submit"
        )
        assert native.clicked == []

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

    async def test_handoff_returns_at_once_without_a_snapshot(self, native: _Native) -> None:
        """A3: browser_handoff blocked until the user answered, then took a snapshot."""
        answer = await _call(
            tools.browser_handoff,
            {"reason": "sign in to the shop", "kind": "sign_in", "mode": "take_over"},
        )

        assert answer == "Handed over."
        assert native.handed == [
            ("sign in to the shop", NativeHandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
        ]
        assert native.snapshots == 0

    async def test_act_takes_the_secrets_passed_again(self, native: _Native) -> None:
        secrets = {"pw": BrowserSecret(value="hunter22", site="shop.test")}

        await _call(
            tools.browser_act, {"steps": [{"action": "click", "index": 1}], "secrets": secrets}
        )

        assert native.browser.secrets.names == ["pw"]


class TestBrowserClose:
    async def test_close_releases_through_the_one_path_and_returns_the_guesses(
        self, native: _Native
    ) -> None:
        native.browser.record.guesses["Size"] = "M"
        native.browser.secrets.add({"pw": BrowserSecret(value="hunter22", site="shop.test")})

        answer = await _call(tools.browser_close, {"summary": "Bought the mug with hunter22"})

        assert answer == f"{BROWSER_CLOSED}\n{GUESSED_VALUES_HEADER}\n- Size: M"
        assert native.ended == [("c1", Ending(BrowserEnd.CLOSED, "Bought the mug with [hidden]"))]
