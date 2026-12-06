from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import re

import fakeredis.aioredis
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import ValidationError
import pytest

from app.agents.tools import browser_tools as tools
from app.constants.browser import (
    BROWSER_CLOSED,
    BROWSER_RATE_LIMIT_FEATURE,
    GUESSED_VALUES_HEADER,
    NO_BROWSER_OPEN,
    SUBMIT_DONE_CHECK,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_SITE_CHANGED,
    UNSAFE_URL,
    BrowserEnd,
    HandoffKind,
    HandoffMode,
    StepOutcome,
)
from app.models.chat_models import ConversationSource
from app.schemas.browser import BrowserSecret
from app.services.browser import cards, live
from app.services.browser.approval import SubmitApproval, approved_index
from app.services.browser.ending import Ending
from app.services.browser.exceptions import BrowserNotOpen
from app.services.browser.live import BrowserOwner, LiveBrowser
from app.services.browser.sinks import CardSink
from app.services.browser.steps import BrowserStep, Click, Navigate, Scroll, StepKind
from app.services.browser.store import load_record
from shared.py.conversation_wire import ToolDataEntry
from tests.helpers import captured_wide_event
from tests.unit.services.browser.conftest import (
    FakeDriver,
    FakeHostClient,
    browser_owner,
    element,
    live_browser,
)

pytestmark = pytest.mark.unit

_USER = "6812f0b3c9a14e2b7d5a91cc"
_CONFIG: RunnableConfig = {"configurable": {"user_id": _USER, "conversation_id": "c1"}}
_SNAPSHOT = "<page>[1]<button>Pay</button></page>"
_SAFE_URL = "https://shop.test/cart"


@dataclass
class _BrowserService:
    """The service browser service as the tools reach it: what each seam was asked, and what it answers."""

    browser: LiveBrowser
    open_browser: LiveBrowser | None = None
    created: bool = True
    owners: list[BrowserOwner] = field(default_factory=list)
    opened: list[tuple[str, str, dict[str, BrowserSecret]]] = field(default_factory=list)
    charges: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    charged: list[tuple[str, str]] = field(default_factory=list)
    ran: list[list[BrowserStep]] = field(default_factory=list)
    clicked: list[SubmitApproval] = field(default_factory=list)
    step_lines: list[str] = field(default_factory=lambda: ["Clicked [1] Pay"])
    #: What ends each step run in turn; a run past the list ends as the real one does, done.
    step_outcomes: list[StepOutcome] = field(default_factory=list)
    snapshots: int = 0
    reads: list[str] = field(default_factory=list)
    handed: list[tuple[str, HandoffKind, HandoffMode]] = field(default_factory=list)
    sessions_shown: list[str] = field(default_factory=list)
    ended: list[tuple[str, Ending]] = field(default_factory=list)


@pytest.fixture
def service(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> _BrowserService:
    seen = _BrowserService(
        browser=live_browser(
            FakeDriver({1: element("Pay", tag="button")}),
            owner=browser_owner(user_id=_USER, conversation_id="c1"),
        )
    )
    seen.open_browser = seen.browser
    seen.browser.snapshotted = True
    # Open in this process, as open_browser leaves it: each call saves it afterwards.
    monkeypatch.setattr(live, "_LIVE", {seen.browser.owner.conversation_id: seen.browser})
    # Each save holds the host context as long as the record lives; no host is reached here.
    monkeypatch.setattr(live, "host_client", FakeHostClient())

    def mine(browser: LiveBrowser) -> None:
        assert browser is seen.browser

    async def open_browser(
        owner: BrowserOwner,
        start_url: str,
        task: str,
        secrets: dict[str, BrowserSecret],
        charge: Callable[[], Awaitable[None]],
    ) -> tuple[LiveBrowser, bool]:
        seen.owners.append(owner)
        seen.opened.append((start_url, task, secrets))
        seen.charges.append(charge)
        return seen.browser, seen.created

    async def attached_browser(owner: BrowserOwner) -> LiveBrowser | None:
        seen.owners.append(owner)
        live = seen.open_browser
        return live if live is not None and live.owner == owner else None

    async def enforce_tiered_limit(user_id: str, feature: str) -> None:
        seen.charged.append((user_id, feature))

    async def run_steps(browser: LiveBrowser, steps: list[BrowserStep]) -> list[str]:
        mine(browser)
        seen.ran.append(steps)
        if seen.step_outcomes:
            browser.outcome = seen.step_outcomes.pop(0)
        return seen.step_lines

    async def open_page(browser: LiveBrowser, opening: Navigate) -> list[str]:
        return await run_steps(browser, [opening])

    async def click_approved(browser: LiveBrowser, approval: SubmitApproval) -> list[str]:
        mine(browser)
        await approved_index(browser, approval)
        seen.clicked.append(approval)
        if seen.step_outcomes:
            browser.outcome = seen.step_outcomes.pop(0)
        return seen.step_lines[:1]

    async def take_snapshot(browser: LiveBrowser) -> str:
        mine(browser)
        seen.snapshots += 1
        return _SNAPSHOT

    async def read_page(browser: LiveBrowser, query: str) -> str:
        mine(browser)
        seen.reads.append(query)
        return "The total is $8"

    async def hand_over(
        browser: LiveBrowser, reason: str, kind: HandoffKind, mode: HandoffMode
    ) -> str:
        mine(browser)
        seen.handed.append((reason, kind, mode))
        return "Handed over."

    async def shown(entry: ToolDataEntry, words: str) -> None:
        card = entry["data"]
        assert isinstance(card, dict)
        if card.get("kind") == "session":
            seen.sessions_shown.append(words)

    async def streamed(entry: ToolDataEntry, words: str) -> None:
        raise AssertionError("the tool only hands the sink on")

    async def end_browser(conversation_id: str, ending: Ending, show: CardSink) -> bool:
        assert show is streamed
        seen.ended.append((conversation_id, ending))
        return True

    monkeypatch.setattr(tools, "stream_sink", lambda: streamed)

    for name, seam in {
        "open_browser": open_browser,
        "attached_browser": attached_browser,
        "enforce_tiered_limit": enforce_tiered_limit,
        "run_steps": run_steps,
        "open_page": open_page,
        "click_approved": click_approved,
        "take_snapshot": take_snapshot,
        "read_page": read_page,
        "hand_over": hand_over,
        "end_browser": end_browser,
    }.items():
        monkeypatch.setattr(tools, name, seam)
    monkeypatch.setattr(cards, "stream_sink", lambda: shown)
    return seen


async def _call(tool: BaseTool, args: dict[str, object], config: RunnableConfig = _CONFIG) -> str:
    answer = await tool.ainvoke(args, config=config)
    assert isinstance(answer, str)
    return answer


async def _touched(service: _BrowserService) -> bool:
    """Whether the call saved the browser's record, restarting its idle window."""
    return await load_record(service.browser.owner.conversation_id) is not None


class TestOwner:
    async def test_the_owner_is_the_runs_user_conversation_request_source_and_stream(
        self, service: _BrowserService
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

        assert service.owners == [
            BrowserOwner(
                user_id=_USER,
                conversation_id="c1",
                root_request_id="req-1",
                source=ConversationSource.TELEGRAM,
                stream_id="stream-1",
            )
        ]

    async def test_the_owner_carries_what_the_user_said_their_messages_then_their_request(
        self, service: _BrowserService
    ) -> None:
        config: RunnableConfig = {
            "configurable": {
                "user_id": _USER,
                "conversation_id": "c1",
                "user_messages": ["open shop.test", "use the red one"],
                "user_request": "buy the mug",
            }
        }

        with pytest.raises(BrowserNotOpen):
            await _call(tools.browser_snapshot, {}, config)

        assert [owner.said_by_user for owner in service.owners] == [
            ("open shop.test", "use the red one", "buy the mug")
        ]

    async def test_a_background_run_is_an_unattended_owner(self, service: _BrowserService) -> None:
        config: RunnableConfig = {
            "configurable": {
                "user_id": _USER,
                "conversation_id": "c1",
                "execution_mode": "background",
            }
        }

        with pytest.raises(BrowserNotOpen):
            await _call(tools.browser_snapshot, {}, config)

        assert [owner.unattended for owner in service.owners] == [True]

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
        self, service: _BrowserService, configurable: dict[str, object]
    ) -> None:
        with pytest.raises(
            ValueError, match=r"^A browser tool ran with no user or conversation in its config\.$"
        ):
            await _call(tools.browser_snapshot, {}, {"configurable": configurable})

        assert service.owners == []


class TestBrowserOpen:
    async def test_a_new_browser_shows_its_session_card_and_answers_with_the_page(
        self, service: _BrowserService
    ) -> None:
        secrets = {"pin": BrowserSecret(value="4242", site="shop.test")}

        answer = await _call(
            tools.browser_open,
            {"task": "buy the mug", "url": _SAFE_URL, "secrets": secrets},
        )

        assert answer == f"Clicked [1] Pay\n{_SNAPSHOT}"
        assert service.opened == [(_SAFE_URL, "buy the mug", secrets)]
        assert service.owners[0].user_id == _USER
        assert service.sessions_shown == ["buy the mug"]
        assert service.ran == [[Navigate(action=StepKind.NAVIGATE, url=_SAFE_URL)]]
        assert service.snapshots == 1
        assert await _touched(service)

    async def test_opening_charges_the_users_browser_quota(self, service: _BrowserService) -> None:
        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})

        assert service.charged == []
        await service.charges[0]()
        assert service.charged == [(_USER, BROWSER_RATE_LIMIT_FEATURE)]

    async def test_no_secrets_opens_with_none(self, service: _BrowserService) -> None:
        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})

        assert service.opened == [(_SAFE_URL, "buy the mug", {})]

    async def test_reusing_the_browser_this_run_opened_shows_no_new_session(
        self, service: _BrowserService
    ) -> None:
        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})
        service.created = False

        await _call(tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL})

        assert service.sessions_shown == ["buy the mug"]
        assert len(service.ran) == 2

    async def test_a_later_run_reattaching_shows_the_session_on_its_own_card_once(
        self, service: _BrowserService
    ) -> None:
        """A later run's card must name the browser it drives, or the earlier card never yields to it."""
        later: RunnableConfig = {
            "configurable": {"user_id": _USER, "conversation_id": "c1", "stream_id": "run-b"}
        }
        service.browser.owner = browser_owner(
            user_id=_USER, conversation_id="c1", stream_id="run-b"
        )

        await _call(tools.browser_snapshot, {}, later)
        await _call(tools.browser_snapshot, {}, later)

        assert service.sessions_shown == [service.browser.record.task]

    async def test_an_unsafe_url_is_refused_before_any_browser_opens(
        self, service: _BrowserService
    ) -> None:
        url = "file:///etc/passwd"
        with pytest.raises(ValidationError) as refused:
            Navigate(action=StepKind.NAVIGATE, url=url)

        answer = await _call(tools.browser_open, {"task": "read it", "url": url})

        assert answer == UNSAFE_URL.format(url=url, error=refused.value.errors()[0]["msg"])
        assert service.opened == []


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
            (tools.browser_read, {"query": "the total"}),
            (
                tools.browser_handoff,
                {"reason": "sign in", "kind": "sign_in", "mode": "take_over"},
            ),
            (tools.browser_close, {"summary": "done"}),
        ],
    )
    async def test_every_tool_says_to_open_one_first(
        self, service: _BrowserService, tool: BaseTool, args: dict[str, object]
    ) -> None:
        service.open_browser = None

        with pytest.raises(BrowserNotOpen, match=re.escape(NO_BROWSER_OPEN)):
            await _call(tool, args)
        assert (service.ran, service.snapshots, service.ended) == ([], 0, [])
        assert not await _touched(service)


class TestBrowserTools:
    async def test_snapshot_answers_with_the_page(self, service: _BrowserService) -> None:
        assert await _call(tools.browser_snapshot, {}) == _SNAPSHOT
        assert await _touched(service)

    async def test_act_runs_the_steps_unapproved_and_says_the_guesses(
        self, service: _BrowserService
    ) -> None:
        service.browser.record.guesses["Size"] = "M"

        answer = await _call(
            tools.browser_act,
            {"steps": [{"action": "click", "index": 1}, {"action": "scroll", "down": True}]},
        )

        assert answer == f"Clicked [1] Pay\n{GUESSED_VALUES_HEADER}\n- Size: M\n{_SNAPSHOT}"
        assert service.ran == [
            [Click(action=StepKind.CLICK, index=1), Scroll(action=StepKind.SCROLL, down=True)]
        ]
        assert await _touched(service)

    async def test_each_call_logs_what_ended_it_and_how_long_its_answer_was(
        self, service: _BrowserService
    ) -> None:
        async with captured_wide_event() as event:
            answer = await _call(tools.browser_act, {"steps": [{"action": "click", "index": 1}]})
            snapshot = await _call(tools.browser_snapshot, {})

        assert event["browser"]["tool_results"] == [
            {"tool": "browser_act", "outcome": "done", "chars": len(answer)},
            {"tool": "browser_snapshot", "outcome": "snapshot", "chars": len(snapshot)},
        ]

    async def test_what_ended_one_call_never_carries_into_the_next(
        self, service: _BrowserService
    ) -> None:
        service.step_outcomes = [StepOutcome.HELD]
        act: dict[str, object] = {"steps": [{"action": "click", "index": 1}]}

        async with captured_wide_event() as event:
            held = await _call(tools.browser_act, act)
            next_call = await _call(tools.browser_act, act)

        assert event["browser"]["tool_results"] == [
            {"tool": "browser_act", "outcome": "held", "chars": len(held)},
            {"tool": "browser_act", "outcome": "done", "chars": len(next_call)},
        ]

    async def test_submit_clicks_the_approved_element(self, service: _BrowserService) -> None:
        answer = await _call(
            tools.browser_submit,
            {
                "index": 1,
                "label": " Pay ",
                "site": "www.shop.test",
                "why": "It pays $8.",
            },
        )

        assert answer == f"Clicked [1] Pay\n{_SNAPSHOT}\n{SUBMIT_DONE_CHECK}"
        assert service.clicked == [SubmitApproval(index=1, label=" Pay ", site="www.shop.test")]
        assert await _touched(service)

    @pytest.mark.parametrize("ended", [StepOutcome.HELD, StepOutcome.FAILED, StepOutcome.CIRCLING])
    async def test_a_submit_that_did_not_go_through_is_not_told_to_stop(
        self, service: _BrowserService, ended: StepOutcome
    ) -> None:
        """The stop-after-the-goal line rides only a click that went through; one that held or failed still has work."""
        service.step_outcomes = [ended]

        answer = await _call(
            tools.browser_submit,
            {"index": 1, "label": "Pay", "site": "shop.test", "why": "It pays $8."},
        )

        assert answer == f"Clicked [1] Pay\n{_SNAPSHOT}"

    async def test_submit_refuses_a_page_that_left_the_approved_site(
        self, service: _BrowserService
    ) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 1, "label": "Pay", "site": "pay.test", "why": "It pays."},
        )

        assert answer == SUBMIT_SITE_CHANGED.format(site="pay.test", actual="shop.test")
        assert service.clicked == []

    async def test_submit_refuses_an_element_whose_label_changed(
        self, service: _BrowserService
    ) -> None:
        answer = await _call(
            tools.browser_submit,
            {
                "index": 1,
                "label": "Cancel",
                "site": "shop.test",
                "why": "It cancels.",
            },
        )

        assert answer == SUBMIT_LABEL_CHANGED.format(index=1, actual="Pay", label="Cancel")
        assert service.clicked == []

    async def test_submit_refuses_an_element_that_is_gone(self, service: _BrowserService) -> None:
        answer = await _call(
            tools.browser_submit,
            {"index": 9, "label": "Pay", "site": "shop.test", "why": "It pays."},
        )

        assert answer == SUBMIT_LABEL_CHANGED.format(index=9, actual="", label="Pay")
        assert service.clicked == []

    async def test_read_answers_with_what_the_page_says(self, service: _BrowserService) -> None:
        assert await _call(tools.browser_read, {"query": "the total"}) == "The total is $8"
        assert service.reads == ["the total"]
        assert service.snapshots == 0
        assert await _touched(service)

    async def test_handoff_returns_at_once_without_a_snapshot(
        self, service: _BrowserService
    ) -> None:
        """A3: browser_handoff blocked until the user answered, then took a snapshot."""
        answer = await _call(
            tools.browser_handoff,
            {"reason": "sign in to the shop", "kind": "sign_in", "mode": "take_over"},
        )

        assert answer == "Handed over."
        assert service.handed == [
            ("sign in to the shop", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
        ]
        assert service.snapshots == 0

    async def test_handoff_leads_with_the_reopened_note_and_logs_its_answer(
        self, service: _BrowserService
    ) -> None:
        """A7: browser_handoff skipped _said, so it logged no result and never said the browser was reopened."""
        service.browser.resume_note = "Reopened on https://shop.test/apply."

        async with captured_wide_event() as event:
            answer = await _call(
                tools.browser_handoff,
                {"reason": "sign in to the shop", "kind": "sign_in", "mode": "take_over"},
            )

        assert answer == "Reopened on https://shop.test/apply.\nHanded over."
        assert event["browser"]["tool_results"] == [
            {"tool": "browser_handoff", "outcome": "done", "chars": len(answer)}
        ]

    async def test_act_takes_the_secrets_passed_again(self, service: _BrowserService) -> None:
        secrets = {"pw": BrowserSecret(value="hunter22", site="shop.test")}

        await _call(
            tools.browser_act, {"steps": [{"action": "click", "index": 1}], "secrets": secrets}
        )

        assert service.browser.secrets.names == ["pw"]


class TestBrowserClose:
    async def test_close_releases_through_the_one_path_and_returns_the_guesses(
        self, service: _BrowserService
    ) -> None:
        service.browser.record.guesses["Size"] = "M"
        service.browser.secrets.add({"pw": BrowserSecret(value="hunter22", site="shop.test")})

        answer = await _call(tools.browser_close, {"summary": "Bought the mug with hunter22"})

        assert answer == f"{BROWSER_CLOSED}\n{GUESSED_VALUES_HEADER}\n- Size: M"
        assert service.ended == [("c1", Ending(BrowserEnd.CLOSED, "Bought the mug with [hidden]"))]
