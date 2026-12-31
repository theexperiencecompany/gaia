from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
import contextlib
from dataclasses import dataclass, field, replace
import re
import time

import fakeredis.aioredis
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool
import pytest

from app.agents.llm.multimodal import ContentBlock, text_content_block
from app.agents.tools import browser_tools as tools
from app.browser_host.sandbox_wire import RefusalKind
from app.browser_host.wire import PageLoad
from app.config.settings import settings
from app.constants.browser import (
    ALREADY_ON_PAGE,
    BROWSER_CLOSED,
    BROWSER_RATE_LIMIT_FEATURE,
    NO_BROWSER_OPEN,
    SUBMIT_APPROVED,
    SUBMIT_NOT_PERMITTABLE,
    UNREACHABLE,
    UNSAFE_URL,
    WORKER_BROWSER_UNNAMED,
    BrowserEnd,
    HandoffKind,
    HandoffMode,
    IrreversibleKind,
    UserOnlyStep,
)
from app.constants.chat import TemporaryChat
from app.models.chat_models import ConversationSource
from app.schemas.browser import BrowserSecret
from app.services.browser import cards, live
from app.services.browser.ending import Ending
from app.services.browser.exceptions import BrowserNotOpen
from app.services.browser.live import BrowserOwner, LiveBrowser
from app.services.browser.session import BrowserHostSession
from app.services.browser.sinks import CardSink
from app.services.browser.store import FinalStep, StoppedStep, load_record
from app.utils.url_safety import assert_safe_url_shape
from shared.py.conversation_wire import ToolDataEntry
from tests.browser_factories import refusal_info
from tests.unit.services.browser.conftest import FakeHostClient, browser_owner, live_browser

pytestmark = pytest.mark.unit

_USER = "6812f0b3c9a14e2b7d5a91cc"
_CONFIG: RunnableConfig = {"configurable": {"user_id": _USER, "conversation_id": "c1"}}
_SAFE_URL = "https://shop.test/cart"
_PAGE = "Page: Cart — https://shop.test/cart"
_FORBIDDEN = PageLoad(url="https://shop.test/cart", error_code="", status=403)
_REFUSED = PageLoad(
    url="chrome-error://chromewebdata/", error_code="ERR_CONNECTION_REFUSED", status=0
)


@dataclass
class _BrowserService:
    """The browser service as the tools reach it: what each seam was asked, and what it answers."""

    browser: LiveBrowser
    host: FakeHostClient
    open_browser: LiveBrowser | None = None
    created: bool = True
    owners: list[BrowserOwner] = field(default_factory=list)
    opened: list[tuple[str, str, dict[str, BrowserSecret]]] = field(default_factory=list)
    charges: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    charged: list[tuple[str, str]] = field(default_factory=list)
    prepared: list[str] = field(default_factory=list)
    runners: list[tuple[str, str, str]] = field(default_factory=list)
    #: Whether each runner was kept from the user's memory folders.
    blind: list[bool] = field(default_factory=list)
    cells: list[tuple[str, str]] = field(default_factory=list)
    said: str | list[ContentBlock] = _PAGE
    handed: list[tuple[str, HandoffKind, HandoffMode]] = field(default_factory=list)
    sessions_shown: list[str] = field(default_factory=list)
    ended: list[tuple[str, Ending]] = field(default_factory=list)


@pytest.fixture
def service(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> _BrowserService:
    host = FakeHostClient()
    host.url = "https://shop.test/"
    seen = _BrowserService(
        browser=live_browser(owner=browser_owner(user_id=_USER, conversation_id="c1")), host=host
    )
    seen.open_browser = seen.browser
    # Open in this process, as open_browser leaves it: each call saves it afterwards.
    monkeypatch.setattr(live, "_LIVE", {seen.browser.owner.conversation_id: seen.browser})
    monkeypatch.setattr(live, "host_client", host)
    monkeypatch.setattr(tools, "host_client", host)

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

    async def prepare_sandbox(user_id: str) -> None:
        seen.prepared.append(user_id)

    async def start_cell_runner(
        user_id: str, conversation_id: str, host: BrowserHostSession, *, hide_memories: bool
    ) -> None:
        seen.runners.append((user_id, conversation_id, host.session_id))
        seen.blind.append(hide_memories)

    async def run_python(browser: LiveBrowser, code: str, goal: str) -> str | list[ContentBlock]:
        assert browser is seen.browser
        seen.cells.append((code, goal))
        return seen.said

    async def hand_over(
        browser: LiveBrowser, reason: str, kind: HandoffKind, mode: HandoffMode
    ) -> str:
        assert browser is seen.browser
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
        "prepare_sandbox": prepare_sandbox,
        "start_cell_runner": start_cell_runner,
        "run_python": run_python,
        "hand_over": hand_over,
        "end_browser": end_browser,
    }.items():
        monkeypatch.setattr(tools, name, seam)
    monkeypatch.setattr(cards, "stream_sink", lambda: shown)
    return seen


async def _call(
    tool: BaseTool, args: Mapping[str, object], config: RunnableConfig = _CONFIG
) -> str | list[ContentBlock]:
    return await tool.ainvoke(dict(args), config=config)


async def _touched(service: _BrowserService) -> bool:
    """Whether the call saved the browser's record, restarting its idle window."""
    return await load_record(service.browser.owner.conversation_id) is not None


_PYTHON = {"code": "page_info()", "goal": "Read the page"}
_OPEN_GOAL = "Opened your shop cart"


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
            await _call(tools.browser_python, _PYTHON, config)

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
            await _call(tools.browser_python, _PYTHON, config)

        assert [owner.said_by_user for owner in service.owners] == [
            ("open shop.test", "use the red one", "buy the mug")
        ]

    async def test_a_title_gaia_gave_the_run_is_no_word_of_the_users(
        self, service: _BrowserService
    ) -> None:
        config: RunnableConfig = {
            "configurable": {
                "user_id": _USER,
                "conversation_id": "c1",
                "user_messages": [],
                "user_request": "Confirm the order on shop.test",
            }
        }

        await _call(tools.browser_python, _PYTHON, config)

        assert [owner.said_by_user for owner in service.owners] == [()]

    async def test_a_background_run_is_an_unattended_owner(self, service: _BrowserService) -> None:
        config: RunnableConfig = {
            "configurable": {
                "user_id": _USER,
                "conversation_id": "c1",
                "execution_mode": "background",
            }
        }

        with pytest.raises(BrowserNotOpen):
            await _call(tools.browser_python, _PYTHON, config)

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
            await _call(tools.browser_python, _PYTHON, {"configurable": configurable})

        assert service.owners == []


class TestBrowserOpen:
    async def test_a_new_browser_wakes_the_sandbox_shows_its_card_and_goes_to_the_page(
        self, service: _BrowserService
    ) -> None:
        secrets = {"pin": BrowserSecret(value="4242", site="shop.test")}

        answer = await _call(
            tools.browser_open,
            {"task": "buy the mug", "url": _SAFE_URL, "secrets": secrets, "goal": _OPEN_GOAL},
        )

        assert answer == _PAGE
        assert [(o.user_id, o.conversation_id) for o in service.owners] == [(_USER, "c1")]
        assert service.opened == [(_SAFE_URL, "buy the mug", secrets)]
        assert service.prepared == [_USER]
        assert service.sessions_shown == ["buy the mug"]
        assert service.cells == [('_ = goto_url("https://shop.test/cart")', _OPEN_GOAL)]
        assert await _touched(service)

    async def test_a_browser_already_on_the_page_is_not_sent_there_again(
        self, service: _BrowserService
    ) -> None:
        service.host.url = f"{_SAFE_URL}/"

        answer = await _call(
            tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL, "goal": _OPEN_GOAL}
        )

        assert answer == ALREADY_ON_PAGE.format(url=_SAFE_URL)
        assert service.cells == []

    @pytest.mark.parametrize("created", [True, False], ids=["opened-now", "reattached"])
    async def test_only_a_browser_opened_now_starts_its_cell_runner_before_the_first_cell(
        self, service: _BrowserService, created: bool
    ) -> None:
        service.created = created

        await _call(
            tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL, "goal": _OPEN_GOAL}
        )

        session = service.browser.host.session_id
        assert service.runners == ([(_USER, "c1", session)] if created else [])

    async def test_opening_charges_the_users_browser_quota(self, service: _BrowserService) -> None:
        await _call(
            tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL, "goal": _OPEN_GOAL}
        )

        assert service.charged == []
        await service.charges[0]()
        assert service.charged == [(_USER, BROWSER_RATE_LIMIT_FEATURE)]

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

        await _call(tools.browser_python, _PYTHON, later)
        await _call(tools.browser_python, _PYTHON, later)

        assert service.sessions_shown == [service.browser.record.task]

    @pytest.mark.parametrize(
        ("on", "asked"),
        [(f"{_SAFE_URL}/", _SAFE_URL), (_SAFE_URL, f"{_SAFE_URL}/")],
        ids=["browser-slash", "asked-slash"],
    )
    async def test_a_trailing_slash_does_not_send_the_browser_to_its_own_page(
        self, service: _BrowserService, on: str, asked: str
    ) -> None:
        service.host.url = on

        answer = await _call(
            tools.browser_open, {"task": "buy the mug", "url": asked, "goal": _OPEN_GOAL}
        )

        assert answer == ALREADY_ON_PAGE.format(url=asked)
        assert service.cells == []

    async def test_a_page_missed_once_is_opened_again_and_answers_as_reached(
        self, service: _BrowserService
    ) -> None:
        service.host.loads = [_REFUSED]

        answer = await _call(
            tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL, "goal": _OPEN_GOAL}
        )

        assert answer == _PAGE
        assert len(service.cells) == 2
        assert service.browser.this_run().unreachable is None

    async def test_a_page_refused_once_is_opened_again_and_answers_as_served(
        self, service: _BrowserService
    ) -> None:
        """A site may answer 403 while its own check of the browser runs, then let it in."""
        service.host.loads = [_FORBIDDEN]

        answer = await _call(
            tools.browser_open, {"task": "buy the mug", "url": _SAFE_URL, "goal": _OPEN_GOAL}
        )

        assert answer == _PAGE
        assert len(service.cells) == 2

    async def test_a_page_refused_twice_is_answered_with_what_the_site_said(
        self, service: _BrowserService
    ) -> None:
        service.browser.owner = browser_owner(
            user_id=_USER, conversation_id="c1", said_by_user=("check shop.test for me",)
        )
        service.host.loads = [_FORBIDDEN, _FORBIDDEN]

        answer = await _call(
            tools.browser_open, {"task": "check it", "url": _SAFE_URL, "goal": _OPEN_GOAL}
        )

        said = "[shop.test answered HTTP 403]"
        assert answer == [text_content_block(_PAGE), text_content_block(said)]
        assert len(service.cells) == 2
        # The page may still hold what was asked, or a check the user can pass: the run goes on.
        assert service.browser.this_run().unreachable is None

    async def test_the_users_own_site_missed_twice_ends_the_run_saying_why(
        self, service: _BrowserService
    ) -> None:
        service.browser.owner = browser_owner(
            user_id=_USER, conversation_id="c1", said_by_user=("check shop.test for me",)
        )
        service.host.loads = [_REFUSED, _REFUSED]

        answer = await _call(
            tools.browser_open, {"task": "check it", "url": _SAFE_URL, "goal": _OPEN_GOAL}
        )

        said = UNREACHABLE.format(host="shop.test", error="ERR_CONNECTION_REFUSED")
        assert answer == [text_content_block(_PAGE), text_content_block(said)]
        assert len(service.cells) == 2
        assert service.browser.this_run().unreachable == said

    async def test_a_site_the_user_never_named_missed_twice_answers_the_page_as_it_is(
        self, service: _BrowserService
    ) -> None:
        service.host.loads = [_REFUSED, _REFUSED]

        answer = await _call(
            tools.browser_open, {"task": "check it", "url": _SAFE_URL, "goal": _OPEN_GOAL}
        )

        assert answer == _PAGE
        assert service.browser.this_run().unreachable is None

    @pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)"])
    async def test_an_unsafe_url_is_refused_before_any_browser_opens(
        self, service: _BrowserService, url: str
    ) -> None:
        answer = await _call(
            tools.browser_open, {"task": "read it", "url": url, "goal": _OPEN_GOAL}
        )

        with pytest.raises(ValueError) as refused:
            assert_safe_url_shape(url)
        assert answer == UNSAFE_URL.format(url=url, error=str(refused.value))
        assert (service.opened, service.prepared) == ([], [])


class TestNoBrowserOpen:
    @pytest.mark.parametrize(
        ("tool", "args"),
        [
            (tools.browser_python, _PYTHON),
            (tools.browser_submit, {"refusal_id": "r1", "why": "It pays."}),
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
        assert (service.cells, service.ended, service.host.permitted) == ([], [], [])
        assert not await _touched(service)


class TestBrowserTools:
    async def test_python_runs_its_cell_on_the_browser_and_saves_it(
        self, service: _BrowserService
    ) -> None:
        answer = await _call(tools.browser_python, _PYTHON)

        assert answer == _PAGE
        assert service.cells == [("page_info()", "Read the page")]
        assert await _touched(service)

    async def test_the_first_answer_after_a_reopen_is_led_by_the_reopen_note(
        self, service: _BrowserService
    ) -> None:
        service.browser.resume_note = "Reopened on https://shop.test/apply."

        first = await _call(tools.browser_python, _PYTHON)
        second = await _call(tools.browser_python, _PYTHON)

        assert first == f"Reopened on https://shop.test/apply.\n{_PAGE}"
        assert second == _PAGE

    async def test_a_run_near_its_time_cap_is_told_so_once_after_the_page(
        self, service: _BrowserService
    ) -> None:
        run = service.browser.this_run()
        run.started_at = time.time() - settings.BROWSER_RUN_CAP_SECONDS * 0.9

        first = await _call(tools.browser_python, _PYTHON)
        second = await _call(tools.browser_python, _PYTHON)

        assert isinstance(first, list)
        page, warning = first
        assert page == {"type": "text", "text": _PAGE}
        assert "Carry on here" in str(warning["text"])
        assert "a new browser starts with its full time" in str(warning["text"])
        assert second == _PAGE

    async def test_a_cell_that_showed_an_image_keeps_it_behind_the_reopen_note(
        self, service: _BrowserService
    ) -> None:
        image: ContentBlock = {"type": "image", "base64": "aGk=", "mime_type": "image/png"}
        service.said = [{"type": "text", "text": _PAGE}, image]
        service.browser.resume_note = "Reopened."

        answer = await _call(tools.browser_python, _PYTHON)

        assert answer == [{"type": "text", "text": "Reopened."}, *service.said]

    async def test_submit_lets_the_stopped_step_through_once(
        self, service: _BrowserService
    ) -> None:
        service.host.refusals["r1"] = refusal_info(
            RefusalKind.NEEDS_APPROVAL, step=IrreversibleKind.PAY, url=_SAFE_URL
        )

        answer = await _call(tools.browser_submit, {"refusal_id": "r1", "why": "It pays."})

        assert answer == SUBMIT_APPROVED
        assert service.host.permitted == ["r1"]

    async def test_an_approval_that_lands_after_the_pause_carries_to_the_reopened_page(
        self, service: _BrowserService
    ) -> None:
        """Approving after a 30-minute pause asked the user a second time on the reopened page."""
        step = FinalStep(final=IrreversibleKind.PAY, summary="Click Pay", site="shop.test")
        service.browser.record.stopped = StoppedStep(refusal_id="r1", session_id="s0", step=step)

        answer = await _call(tools.browser_submit, {"refusal_id": "r1", "why": "It pays."})

        assert answer == SUBMIT_APPROVED
        assert service.host.permitted == []
        kept = await load_record("c1")
        assert kept is not None
        assert kept.stopped is None
        assert kept.carried is not None and kept.carried.step == step

    async def test_submit_of_a_step_only_the_user_may_take_lets_nothing_through(
        self, service: _BrowserService
    ) -> None:
        service.host.refusals["r1"] = refusal_info(
            RefusalKind.USER_ONLY,
            step=UserOnlyStep.HUMAN_CHECK,
            summary="Click the CAPTCHA",
            url=_SAFE_URL,
        )

        answer = await _call(tools.browser_submit, {"refusal_id": "r1", "why": "Solve it."})

        assert answer == SUBMIT_NOT_PERMITTABLE
        assert service.host.permitted == []

    async def test_handoff_hands_the_step_to_the_user(self, service: _BrowserService) -> None:
        answer = await _call(
            tools.browser_handoff,
            {"reason": "Sign in to shop", "kind": "sign_in", "mode": "take_over"},
        )

        assert answer == "Handed over."
        assert service.handed == [("Sign in to shop", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)]


class TestBrowserClose:
    async def test_close_releases_through_the_one_path_with_its_summary_redacted(
        self, service: _BrowserService
    ) -> None:
        service.browser.secrets.add({"pw": BrowserSecret(value="hunter22", site="shop.test")})

        answer = await _call(tools.browser_close, {"summary": "Bought the mug with hunter22"})

        assert answer == BROWSER_CLOSED
        assert service.ended == [("c1", Ending(BrowserEnd.CLOSED, "Bought the mug with [hidden]"))]


@pytest.mark.parametrize("temporary", [None, *TemporaryChat])
async def test_only_a_chat_with_memories_off_keeps_the_browsers_python_from_the_memory_folders(
    service: _BrowserService, temporary: TemporaryChat | None
) -> None:
    config: RunnableConfig = {
        "configurable": {"user_id": _USER, "conversation_id": "c1", "temporary": temporary}
    }
    service.created = True
    await _call(tools.browser_open, {"task": "buy", "url": _SAFE_URL, "goal": _OPEN_GOAL}, config)
    off = temporary is TemporaryChat.WITHOUT_MEMORY
    assert service.blind == [off]
    assert service.owners[0].memories_off is off


_WORKER_CONFIG: RunnableConfig = {
    "configurable": {"user_id": _USER, "conversation_id": "c1", "thread_id": "spawn_c1_call1"}
}


class TestNamedBrowsers:
    @pytest.mark.parametrize(
        ("tool", "args"),
        [
            (tools.browser_open, {"task": "Join", "url": _SAFE_URL, "goal": _OPEN_GOAL}),
            (tools.browser_python, _PYTHON),
            (tools.browser_submit, {"refusal_id": "r1", "why": "Joins."}),
            (tools.browser_handoff, {"reason": "Look", "kind": "review", "mode": "take_over"}),
            (tools.browser_close, {"summary": "Done"}),
        ],
        ids=lambda value: getattr(value, "name", ""),
    )
    async def test_every_tool_drives_the_browser_it_names(
        self, service: _BrowserService, tool: BaseTool, args: dict[str, object]
    ) -> None:
        service.browser.owner = browser_owner(user_id=_USER, conversation_id="c1")

        with contextlib.suppress(BrowserNotOpen):  # the fixture holds the main browser alone
            await _call(tool, {**args, "browser": "  Tally   form "})

        assert [owner.browser for owner in service.owners] == ["Tally form"]
        assert not service.owners[0].worker

    async def test_a_handoff_and_a_close_act_on_the_browser_they_reached(
        self, service: _BrowserService
    ) -> None:
        named = replace(service.browser.owner, browser="Tally")
        service.browser.owner = named

        await _call(
            tools.browser_handoff,
            {"reason": "Look", "kind": "review", "mode": "take_over", "browser": "Tally"},
        )
        await _call(tools.browser_close, {"summary": "Done", "browser": "Tally"})

        assert service.handed == [("Look", HandoffKind.REVIEW, HandoffMode.TAKE_OVER)]
        assert service.ended == [(named.key, Ending(BrowserEnd.CLOSED, "Done"))]

    async def test_a_subagent_must_name_its_browser(self, service: _BrowserService) -> None:
        """Unnamed, two siblings would type into the executor's one page."""
        with pytest.raises(BrowserNotOpen, match=re.escape(WORKER_BROWSER_UNNAMED)):
            await _call(tools.browser_python, _PYTHON, _WORKER_CONFIG)
        assert service.owners == []

    async def test_a_subagents_browser_is_known_as_a_workers(
        self, service: _BrowserService
    ) -> None:
        with pytest.raises(BrowserNotOpen):
            await _call(tools.browser_python, {**_PYTHON, "browser": "Tally"}, _WORKER_CONFIG)

        assert [(owner.browser, owner.worker) for owner in service.owners] == [("Tally", True)]
