from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import fakeredis.aioredis
import pytest

from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.run_stop import request_stop
from app.constants.browser import JEV_GOAL_QUOTES_A_NAME, JevOperation, JevStop
from app.schemas.browser import BrowserAction, BrowserSecret
from app.services.browser.jev.loop import BurstContext, BurstResult, JevStep
from app.services.browser.jev.page import FinalStepWithheld, PageAction, WithholdFn
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.jev.tool import report
from app.services.browser.metering import MeterFn
from app.services.browser.native import jev
from app.services.browser.native.live import NativeBrowser
from tests.unit.services.browser.native.conftest import (
    FakeDriver,
    browser_owner,
    button,
    element,
    form,
    native_browser,
)

_CLIENT = object()
_TEXT_MODEL = object()
_PHOTO = b"step-photo"


def _step(label: str) -> JevStep:
    return JevStep(
        operation=JevOperation.CLICK,
        label=label,
        ident="",
        href="",
        text=None,
        url="https://shop.test/cart",
        page_changed=False,
    )


def _result(steps: list[JevStep]) -> BurstResult:
    return BurstResult(
        goal="add the blue mug",
        done_when="the mug is in the cart",
        stop=JevStop.DONE,
        detail="It is.",
        steps=steps,
        url="https://shop.test/cart",
        title="Cart",
        hidden_frames=[],
    )


@dataclass
class _Card:
    browser: NativeBrowser
    caption: str
    actions: list[BrowserAction]
    url: str | None
    title: str | None
    photo: bytes | None


@dataclass
class _Seams:
    """What fill handed its seams: the runners built, the bursts run, the clients opened and the cards shown."""

    result: BurstResult = field(default_factory=lambda: _result([]))
    runners: list[dict[str, object]] = field(default_factory=list)
    bursts: list[tuple[str, str]] = field(default_factory=list)
    opened: int = 0
    closed: int = 0
    meters: list[MeterFn] = field(default_factory=list)
    #: Each JevPage fill opened: the tab it drives and the withhold it vets actions with.
    pages: list[tuple[object, WithholdFn]] = field(default_factory=list)
    cards: list[_Card] = field(default_factory=list)
    photographed: list[NativeBrowser] = field(default_factory=list)

    @property
    def context(self) -> BurstContext:
        run = self.runners[-1]["run"]
        assert isinstance(run, BurstContext)
        return run


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> _Seams:
    seen = _Seams()

    class _Runner:
        def __init__(self, **kwargs: object) -> None:
            seen.runners.append(kwargs)

        async def burst(self, goal: str, done_when: str) -> BurstResult:
            seen.bursts.append((goal, done_when))
            return seen.result

    @asynccontextmanager
    async def open_client() -> AsyncIterator[object]:
        seen.opened += 1
        yield _CLIENT
        seen.closed += 1

    def build_text_model(meter: MeterFn) -> object:
        seen.meters.append(meter)
        return _TEXT_MODEL

    def show_step(
        browser: NativeBrowser,
        *,
        caption: str,
        actions: list[BrowserAction],
        url: str | None,
        title: str | None,
        photo: bytes | None,
    ) -> None:
        seen.cards.append(_Card(browser, caption, actions, url, title, photo))

    async def photograph(browser: NativeBrowser) -> bytes:
        seen.photographed.append(browser)
        return _PHOTO

    def jev_page(tab: object, withhold: WithholdFn) -> tuple[object, WithholdFn]:
        seen.pages.append((tab, withhold))
        return seen.pages[-1]

    monkeypatch.setattr(jev, "JevPage", jev_page)
    monkeypatch.setattr(jev, "JevRunner", _Runner)
    monkeypatch.setattr(jev, "open_jev_client", open_client)
    monkeypatch.setattr(jev, "build_text_model", build_text_model)
    monkeypatch.setattr(jev, "show_step", show_step)
    monkeypatch.setattr(jev, "photograph", photograph)
    return seen


async def _withhold(seams: _Seams, action: PageAction, text: str | None = None) -> None:
    """Run the withhold fill opened Jev's tab with on one action and the text it types."""
    [(_, withhold)] = seams.pages
    await withhold(action, text)


class TestFill:
    async def test_a_burst_runs_the_goal_on_the_current_page_and_returns_its_report(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        browser = native_browser(driver)

        answer = await jev.fill(browser, "add the blue mug", "the mug is in the cart")

        assert answer == report(seams.result)
        assert seams.bursts == [("add the blue mug", "the mug is in the cart")]
        runner = seams.runners[0]
        [page] = seams.pages
        assert runner["page"] is page
        assert page[0] is driver.tab
        assert runner["client"] is _CLIENT
        assert runner["text_model"] is _TEXT_MODEL
        assert seams.meters == [browser.meter]
        assert seams.context.meter == browser.meter
        assert seams.context.secrets is browser.secrets
        assert seams.context.stalls is driver.stalls

    async def test_the_jev_client_opens_once_and_closes_with_the_browser(
        self, seams: _Seams
    ) -> None:
        browser = native_browser()

        await jev.fill(browser, "first", "done")
        await jev.fill(browser, "second", "done")

        assert (seams.opened, seams.closed) == (1, 0)
        assert browser.jev_client is _CLIENT
        assert [runner["client"] for runner in seams.runners] == [_CLIENT, _CLIENT]
        await browser.scope.aclose()
        assert seams.closed == 1

    async def test_a_burst_that_took_steps_shows_them_as_one_card(self, seams: _Seams) -> None:
        seams.result = _result([_step("Blue mug"), _step("Add to cart")])

        browser = native_browser()

        await jev.fill(browser, "add the blue mug", "the mug is in the cart")

        [card] = seams.cards
        assert card.browser is browser
        assert seams.photographed == [browser]
        assert [action.target for action in card.actions] == ["Blue mug", "Add to cart"]
        assert card.caption
        assert (card.url, card.title, card.photo) == ("https://shop.test/cart", "Cart", _PHOTO)

    async def test_a_burst_that_took_no_step_shows_no_card(self, seams: _Seams) -> None:
        await jev.fill(native_browser(), "add the blue mug", "the mug is in the cart")

        assert seams.cards == []

    async def test_a_goal_quoting_a_secrets_name_is_refused_before_anything_runs(
        self, seams: _Seams
    ) -> None:
        secrets = RunSecrets(
            {
                "card_pin": BrowserSecret(value="4242", site="shop.test"),
                "account_password": BrowserSecret(value="hunter2", site="shop.test"),
            }
        )
        browser = native_browser(secrets=secrets)

        answer = await jev.fill(
            browser, 'type "card_pin" then "account_password" and "blue"', "done"
        )

        assert answer == JEV_GOAL_QUOTES_A_NAME.format(names="account_password, card_pin")
        assert (seams.opened, seams.bursts) == (0, [])

    async def test_a_goal_naming_a_secret_by_its_placeholder_runs(self, seams: _Seams) -> None:
        secrets = RunSecrets({"card_pin": BrowserSecret(value="4242", site="shop.test")})

        await jev.fill(native_browser(secrets=secrets), "type <secret>card_pin</secret>", "done")

        assert len(seams.bursts) == 1


#: A field whose form's Enter presses Place order.
_ORDER_FIELD = element(
    "Address", form=form(substantial=False, button=button("Place order", substantial=False))
)


class TestWithhold:
    async def test_a_click_on_a_final_button_is_withheld(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[7] = element("Pay $20", tag="button")
        await jev.fill(native_browser(driver), "pay", "paid")

        with pytest.raises(FinalStepWithheld, match='"Pay \\$20" is a final pay step'):
            await _withhold(seams, {"id": "a7", "kind": "click", "label": "Pay $20", "node": 7})

    async def test_a_click_on_a_button_that_moves_on_goes_through(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[7] = element("Continue", tag="button")
        await jev.fill(native_browser(driver), "go on", "next page")

        await _withhold(seams, {"id": "a7", "kind": "click", "label": "Continue", "node": 7})

    async def test_a_click_on_a_node_the_page_no_longer_has_goes_through(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        await jev.fill(native_browser(driver), "pay", "paid")

        await _withhold(seams, {"id": "a7", "kind": "click", "label": "Pay $20", "node": 7})

    async def test_a_click_with_no_node_goes_through(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[0] = element("Pay $20", tag="button")
        await jev.fill(native_browser(driver), "pay", "paid")

        await _withhold(seams, {"id": "a0", "kind": "click", "label": "Pay $20"})

    async def test_enter_that_submits_a_final_form_is_withheld(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.focused_on = _ORDER_FIELD
        await jev.fill(native_browser(driver), "order", "ordered")

        with pytest.raises(FinalStepWithheld, match='"Address" is a final pay step'):
            await _withhold(seams, {"id": "a1", "kind": "enter", "label": "Address"})

    async def test_a_line_break_jev_types_is_an_enter_and_is_withheld(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[3] = _ORDER_FIELD
        await jev.fill(native_browser(driver), "order", "ordered")

        with pytest.raises(FinalStepWithheld, match='"Address" is a final pay step'):
            await _withhold(
                seams, {"id": "a3", "kind": "fill", "label": "Address", "node": 3}, "1 Main St\n"
            )

    async def test_a_line_break_in_a_lone_field_is_a_submit_and_is_withheld(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        driver.jev_targets[3] = element("Comment")
        await jev.fill(native_browser(driver), "comment", "commented")

        with pytest.raises(FinalStepWithheld, match="final submit step"):
            await _withhold(
                seams, {"id": "a3", "kind": "fill", "label": "Comment", "node": 3}, "Nice\r"
            )

    async def test_enter_with_nothing_focused_goes_through(self, seams: _Seams) -> None:
        driver = FakeDriver()
        await jev.fill(native_browser(driver), "search", "results")

        await _withhold(seams, {"id": "a1", "kind": "enter", "label": "Search"})

    async def test_a_fill_on_a_final_looking_node_goes_through(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[7] = element("Pay $20", tag="button")
        driver.focused_on = _ORDER_FIELD
        await jev.fill(native_browser(driver), "pay", "paid")

        await _withhold(seams, {"id": "a7", "kind": "fill", "label": "Pay $20", "node": 7}, "20")

    async def test_a_code_the_user_never_gave_is_withheld_though_it_presses_no_key(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        driver.jev_targets[5] = element("Code").model_copy(update={"autocomplete": "one-time-code"})
        await jev.fill(native_browser(driver), "verify", "verified")

        with pytest.raises(FinalStepWithheld, match="user's own step"):
            await _withhold(
                seams, {"id": "a5", "kind": "fill", "label": "Code", "node": 5}, "482913"
            )


class TestBurstContext:
    async def test_a_stop_of_the_owners_run_stops_the_burst(
        self, seams: _Seams, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        owner = browser_owner(user_id="u1", conversation_id="c1", stream_id="stream-1")
        await jev.fill(native_browser(owner=owner), "pay", "paid")

        assert await seams.context.should_stop() is False
        await request_stop("stream-other")
        assert await seams.context.should_stop() is False
        await request_stop("stream-1")
        assert await seams.context.should_stop() is True

    async def test_a_run_with_no_stream_is_never_stopped(
        self, seams: _Seams, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await jev.fill(native_browser(), "pay", "paid")
        await request_stop("None")

        assert await seams.context.should_stop() is False

    async def test_a_message_waiting_for_the_executor_ends_the_burst(
        self, seams: _Seams, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await jev.fill(native_browser(), "pay", "paid")

        assert await seams.context.user_waiting() is False
        await ExecutorInbox("c-other").append("m0", "elsewhere")
        assert await seams.context.user_waiting() is False
        await ExecutorInbox("c1").append("m1", "stop, use the other card")
        assert await seams.context.user_waiting() is True
