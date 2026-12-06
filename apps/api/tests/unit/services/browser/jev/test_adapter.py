from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import fakeredis.aioredis
import pytest

from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.run_stop import request_stop
from app.constants.browser import PAGE_CHANGED_STOP, JevOperation, JevStop
from app.schemas.browser import BrowserAction, BrowserSecret
from app.services.browser import actions
from app.services.browser.actions import run_steps
from app.services.browser.jev import adapter as jev
from app.services.browser.jev.adapter import FormField, burst_line, stopped_line
from app.services.browser.jev.loop import BurstContext, BurstResult, JevStep
from app.services.browser.jev.page import (
    FinalStepWithheld,
    JevActionKind,
    PageAction,
    WithholdFn,
)
from app.services.browser.live import LiveBrowser
from app.services.browser.metering import MeterFn
from app.services.browser.secrets import RunSecrets
from app.services.browser.steps import BrowserStep, Click, Select, StepKind, Type
from app.services.browser.user_only import Typed
from tests.integration.real.browser._stack.fake_models import JevMove, form_moves
from tests.unit.services.browser.conftest import (
    FakeDriver,
    browser_owner,
    button,
    element,
    form,
    live_browser,
)

_CLIENT = object()
_TEXT_MODEL = object()
_PHOTO = b"step-photo"


@dataclass
class _Card:
    browser: LiveBrowser
    caption: str
    actions: list[BrowserAction]
    url: str | None
    title: str | None
    photo: bytes | None


@dataclass
class _Seams:
    """What fill_fields handed its seams: the runners built, the bursts run and the clients opened."""

    result: BurstResult = field(default_factory=lambda: _ended(JevStop.DONE, []))
    runners: list[dict[str, object]] = field(default_factory=list)
    bursts: list[tuple[str, str]] = field(default_factory=list)
    opened: int = 0
    closed: int = 0
    meters: list[MeterFn] = field(default_factory=list)
    #: Each JevPage fill_fields opened: the tab it drives and the withhold it vets actions with.
    pages: list[tuple[object, WithholdFn]] = field(default_factory=list)
    #: Runs inside each burst, as a page the burst left behind would.
    during_burst: Callable[[], None] = lambda: None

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
            seen.during_burst()
            return seen.result

    @asynccontextmanager
    async def open_client() -> AsyncIterator[object]:
        seen.opened += 1
        yield _CLIENT
        seen.closed += 1

    def build_text_model(meter: MeterFn) -> object:
        seen.meters.append(meter)
        return _TEXT_MODEL

    def jev_page(tab: object, withhold: WithholdFn) -> tuple[object, WithholdFn]:
        seen.pages.append((tab, withhold))
        return seen.pages[-1]

    monkeypatch.setattr(jev, "JevPage", jev_page)
    monkeypatch.setattr(jev, "JevRunner", _Runner)
    monkeypatch.setattr(jev, "open_jev_client", open_client)
    monkeypatch.setattr(jev, "build_text_model", build_text_model)
    return seen


async def _withhold(seams: _Seams, action: PageAction, text: str | None = None) -> None:
    """Run the withhold fill_fields opened Jev's tab with on one action and the text it types."""
    [(_, withhold)] = seams.pages
    await withhold(action, text)


_FIELDS: list[FormField] = [
    (Type(action=StepKind.TYPE, index=1, text="Ada"), element("Name")),
    (Select(action=StepKind.SELECT, index=2, option="Founder"), element("Role", tag="select")),
]


async def _fill(browser: LiveBrowser) -> BurstResult | None:
    return await jev.fill_fields(browser, _FIELDS)


class TestFillFields:
    async def test_a_burst_types_each_value_into_its_field_and_returns_jevs_result(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        browser = live_browser(driver)

        result = await _fill(browser)

        assert result is seams.result
        [(goal, done_when)] = seams.bursts
        assert goal == (
            'Fill only these fields, then stop: type "Ada" into "Name"; choose "Founder" in "Role".'
        )
        assert done_when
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
        browser = live_browser()

        await _fill(browser)
        await _fill(browser)

        assert (seams.opened, seams.closed) == (1, 0)
        assert browser.jev_client is _CLIENT
        await browser.scope.aclose()
        assert seams.closed == 1

    async def test_a_value_naming_a_secret_outright_is_declined_before_anything_runs(
        self, seams: _Seams
    ) -> None:
        secrets = RunSecrets({"card_pin": BrowserSecret(value="4242", site="shop.test")})
        fields: list[FormField] = [
            (Type(action=StepKind.TYPE, index=1, text="card_pin"), element("PIN")),
            _FIELDS[0],
        ]

        assert await jev.fill_fields(live_browser(secrets=secrets), fields) is None
        assert (seams.opened, seams.bursts) == (0, [])

    async def test_a_value_with_a_double_quote_is_declined(self, seams: _Seams) -> None:
        fields: list[FormField] = [
            (Type(action=StepKind.TYPE, index=1, text='The "Ada" Co'), element("Company")),
            _FIELDS[0],
        ]

        assert await jev.fill_fields(live_browser(), fields) is None
        assert seams.bursts == []

    async def test_the_driven_stacks_fake_jev_fills_exactly_the_fields_the_goal_lists(
        self, seams: _Seams
    ) -> None:
        """Regression: every 2+-field browser_act asked the driven stack's Jev for an unscripted run."""
        await _fill(live_browser())

        [(goal, _)] = seams.bursts

        assert form_moves(goal) == [
            JevMove("TYPE_TEXT", "Name", value="Ada"),
            JevMove("SELECT", "Role", option="Founder"),
            JevMove("DONE"),
        ]
        assert form_moves("add the blue mug to the cart") is None

    async def test_a_secret_named_by_its_placeholder_runs(self, seams: _Seams) -> None:
        secrets = RunSecrets({"card_pin": BrowserSecret(value="4242", site="shop.test")})
        fields: list[FormField] = [
            (Type(action=StepKind.TYPE, index=1, text="<secret>card_pin</secret>"), element("PIN"))
        ]

        await jev.fill_fields(live_browser(secrets=secrets), fields)

        assert len(seams.bursts) == 1


#: A field whose form's Enter presses Place order.
_ORDER_FIELD = element(
    "Address", form=form(substantial=False, button=button("Place order", substantial=False))
)


class TestWithhold:
    async def test_a_click_on_a_final_button_is_withheld(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[7] = element("Pay $20", tag="button")
        await _fill(live_browser(driver))

        with pytest.raises(FinalStepWithheld, match='"Pay \\$20" is a final pay step'):
            await _withhold(
                seams, {"id": "a7", "kind": JevActionKind.CLICK, "label": "Pay $20", "node": 7}
            )

    async def test_what_jev_types_is_never_read_as_a_guess(
        self, seams: _Seams, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Jev writes values the executor gave: a guessed sign-in value is the executor's own call."""
        seen: list[Typed | None] = []

        def user_only_step(target: object, typed: Typed | None) -> None:
            seen.append(typed)

        monkeypatch.setattr(jev, "user_only_step", user_only_step)
        driver = FakeDriver()
        driver.jev_targets[7] = element("Name")
        await _fill(live_browser(driver))

        await _withhold(
            seams, {"id": "a7", "kind": JevActionKind.FILL, "label": "Name", "node": 7}, "Ada"
        )

        assert seen == [Typed(guessed=False, from_user=False, refused_secret=False)]

    async def test_a_click_on_a_button_that_moves_on_goes_through(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[7] = element("Continue", tag="button")
        await _fill(live_browser(driver))

        await _withhold(
            seams, {"id": "a7", "kind": JevActionKind.CLICK, "label": "Continue", "node": 7}
        )

    async def test_a_click_on_a_node_the_page_no_longer_has_goes_through(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        await _fill(live_browser(driver))

        await _withhold(
            seams, {"id": "a7", "kind": JevActionKind.CLICK, "label": "Pay $20", "node": 7}
        )

    async def test_a_click_with_no_node_goes_through(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[0] = element("Pay $20", tag="button")
        await _fill(live_browser(driver))

        await _withhold(seams, {"id": "a0", "kind": JevActionKind.CLICK, "label": "Pay $20"})

    async def test_enter_that_submits_a_final_form_is_withheld(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.focused_on = _ORDER_FIELD
        await _fill(live_browser(driver))

        with pytest.raises(FinalStepWithheld, match='"Address" is a final pay step'):
            await _withhold(seams, {"id": "a1", "kind": JevActionKind.ENTER, "label": "Address"})

    async def test_a_line_break_jev_types_is_an_enter_and_is_withheld(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[3] = _ORDER_FIELD
        await _fill(live_browser(driver))

        with pytest.raises(FinalStepWithheld, match='"Address" is a final pay step'):
            await _withhold(
                seams,
                {"id": "a3", "kind": JevActionKind.FILL, "label": "Address", "node": 3},
                "1 Main St\n",
            )

    async def test_a_line_break_in_a_lone_field_is_a_submit_and_is_withheld(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        driver.jev_targets[3] = element("Comment")
        await _fill(live_browser(driver))

        with pytest.raises(FinalStepWithheld, match="final submit step"):
            await _withhold(
                seams,
                {"id": "a3", "kind": JevActionKind.FILL, "label": "Comment", "node": 3},
                "Nice\r",
            )

    async def test_enter_with_nothing_focused_goes_through(self, seams: _Seams) -> None:
        driver = FakeDriver()
        await _fill(live_browser(driver))

        await _withhold(seams, {"id": "a1", "kind": JevActionKind.ENTER, "label": "Search"})

    async def test_a_fill_on_a_final_looking_node_goes_through(self, seams: _Seams) -> None:
        driver = FakeDriver()
        driver.jev_targets[7] = element("Pay $20", tag="button")
        driver.focused_on = _ORDER_FIELD
        await _fill(live_browser(driver))

        await _withhold(
            seams, {"id": "a7", "kind": JevActionKind.FILL, "label": "Pay $20", "node": 7}, "20"
        )

    async def test_a_code_the_user_never_gave_is_withheld_though_it_presses_no_key(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        driver.jev_targets[5] = element("Code").model_copy(update={"autocomplete": "one-time-code"})
        await _fill(live_browser(driver))

        with pytest.raises(FinalStepWithheld, match="user's own step"):
            await _withhold(
                seams,
                {"id": "a5", "kind": JevActionKind.FILL, "label": "Code", "node": 5},
                "482913",
            )

    async def test_text_jev_types_into_a_password_field_is_the_users_own_not_a_guess(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver()
        driver.jev_targets[5] = element("Password", input_type="password")
        await _fill(live_browser(driver))

        await _withhold(
            seams,
            {"id": "a5", "kind": JevActionKind.FILL, "label": "Password", "node": 5},
            "hunter2",
        )

    async def test_a_human_check_jev_reaches_holds_the_page_from_unattended_runs(
        self, seams: _Seams
    ) -> None:
        driver = FakeDriver(url="https://shop.test/checkout")
        driver.jev_targets[5] = element(input_type="checkbox").model_copy(
            update={"label": "I'm not a robot", "toggle_texts": ("I'm not a robot",)}
        )
        browser = live_browser(driver)
        await _fill(browser)

        with pytest.raises(FinalStepWithheld, match="user's own step"):
            await _withhold(
                seams, {"id": "a5", "kind": JevActionKind.CLICK, "label": "Robot", "node": 5}
            )

        step = browser.record.user_step
        assert step is not None and step.url == "https://shop.test/checkout"


class TestBurstContext:
    async def test_a_stop_of_the_owners_run_stops_the_burst(
        self, seams: _Seams, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        owner = browser_owner(user_id="u1", conversation_id="c1", stream_id="stream-1")
        await _fill(live_browser(owner=owner))

        assert await seams.context.should_stop() is False
        await request_stop("stream-other")
        assert await seams.context.should_stop() is False
        await request_stop("stream-1")
        assert await seams.context.should_stop() is True

    async def test_a_run_with_no_stream_is_never_stopped(
        self, seams: _Seams, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _fill(live_browser())
        await request_stop("None")

        assert await seams.context.should_stop() is False

    async def test_a_message_waiting_for_the_executor_ends_the_burst(
        self, seams: _Seams, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _fill(live_browser())

        assert await seams.context.user_waiting() is False
        await ExecutorInbox("c-other").append("m0", "elsewhere")
        assert await seams.context.user_waiting() is False
        await ExecutorInbox("c1").append("m1", "stop, use the other card")
        assert await seams.context.user_waiting() is True


def _typed(label: str, text: str) -> JevStep:
    return JevStep(
        operation=JevOperation.TYPE_TEXT,
        label=label,
        ident="",
        href="",
        text=text,
        url="https://shop.test/cart",
        page_changed=False,
    )


def _ended(stop: JevStop, steps: list[JevStep]) -> BurstResult:
    return BurstResult(
        goal="fill",
        done_when="filled",
        stop=stop,
        detail="Stopped.",
        steps=steps,
        url="https://shop.test/cart",
        title="Cart",
        hidden_frames=[],
    )


@pytest.fixture
def act_cards(monkeypatch: pytest.MonkeyPatch) -> list[_Card]:
    """Capture the step cards the act path shows."""
    cards: list[_Card] = []

    def show_step(
        browser: LiveBrowser,
        *,
        caption: str,
        actions: list[BrowserAction],
        url: str | None,
        title: str | None,
        photo: bytes | None,
    ) -> None:
        cards.append(_Card(browser, caption, actions, url, title, photo))

    async def photograph(browser: LiveBrowser) -> bytes:
        return _PHOTO

    monkeypatch.setattr(actions, "show_step", show_step)
    monkeypatch.setattr(actions, "photograph", photograph)
    return cards


def _form_driver() -> FakeDriver:
    return FakeDriver(
        {
            1: element("Name"),
            2: element("Email"),
            3: element("Role", tag="select"),
            5: button("Next"),
        }
    )


_TWO_FIELDS: list[BrowserStep] = [
    Type(action=StepKind.TYPE, index=1, text="Ada"),
    Type(action=StepKind.TYPE, index=2, text="ada@shop.test"),
]


class TestFormBurst:
    async def test_two_fields_run_as_one_burst_with_one_card_and_a_line_each(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        seams.result = _ended(
            JevStop.DONE, [_typed("Name", "Ada"), _typed("Email", "ada@shop.test")]
        )
        driver = _form_driver()

        lines = await run_steps(live_browser(driver), _TWO_FIELDS)

        [(goal, _)] = seams.bursts
        assert '"Ada"' in goal and '"Name"' in goal
        assert '"ada@shop.test"' in goal and '"Email"' in goal
        assert driver.acted == []
        assert lines[:2] == ["1. Filled Name", "2. Filled Email"]
        [card] = act_cards
        assert card.caption == "Filled Name and Email on Cart"

    async def test_a_select_joins_the_burst_and_a_click_after_it_runs_on_its_own(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        seams.result = _ended(JevStop.DONE, [_typed("Name", "Ada")])
        driver = _form_driver()

        lines = await run_steps(
            live_browser(driver),
            [
                Type(action=StepKind.TYPE, index=1, text="Ada"),
                Select(action=StepKind.SELECT, index=3, option="Founder"),
                Click(action=StepKind.CLICK, index=5),
            ],
        )

        [(goal, _)] = seams.bursts
        assert '"Founder"' in goal and '"Role"' in goal
        assert [name for name, _, _ in driver.acted] == ["click"]
        assert lines[-1] == "3. Moved to the next page"

    async def test_a_burst_that_leaves_the_page_skips_the_steps_after_it(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        driver = _form_driver()
        seams.during_burst = lambda: setattr(driver, "current_url", "https://shop.test/next")

        lines = await run_steps(
            live_browser(driver),
            [*_TWO_FIELDS, Click(action=StepKind.CLICK, index=5)],
        )

        assert lines[-1] == PAGE_CHANGED_STOP.format(count=1)
        assert driver.acted == []

    async def test_the_burst_card_shows_each_step_with_what_it_typed(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        await run_steps(live_browser(_form_driver()), _TWO_FIELDS)

        [card] = act_cards
        assert card.actions == [
            BrowserAction(name="type", inputs=step.inputs(), target=label)
            for step, label in zip(_TWO_FIELDS, ("Name", "Email"), strict=True)
        ]

    async def test_a_burst_that_stops_early_falls_back_to_one_step_at_a_time(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        seams.result = _ended(JevStop.UNFINISHED, [_typed("Name", "Ada")])
        driver = _form_driver()

        lines = await run_steps(live_browser(driver), _TWO_FIELDS)

        assert len(seams.bursts) == 1
        assert [name for name, _, _ in driver.acted] == ["input", "input"]
        assert "unfinished" in lines[0]
        assert lines[1:] == ["1. Filled Name", "2. Filled Email"]
        assert [card.caption for card in act_cards] == [
            "Filled Name on Cart",
            "Filled Email on Cart",
        ]

    async def test_one_field_runs_on_its_own(self, seams: _Seams, act_cards: list[_Card]) -> None:
        driver = _form_driver()

        await run_steps(live_browser(driver), [Type(action=StepKind.TYPE, index=1, text="Ada")])

        assert seams.bursts == []
        assert [name for name, _, _ in driver.acted] == ["input"]

    async def test_fields_sharing_a_label_run_one_at_a_time(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        driver = FakeDriver({1: element("Phone"), 2: element("Phone")})

        await run_steps(
            live_browser(driver),
            [
                Type(action=StepKind.TYPE, index=1, text="1"),
                Type(action=StepKind.TYPE, index=2, text="2"),
            ],
        )

        assert seams.bursts == []
        assert len(driver.acted) == 2

    async def test_a_final_step_among_the_fields_is_refused_as_browser_act_refuses_it(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        driver = FakeDriver({1: element("Name"), 2: element("Comment")})

        lines = await run_steps(
            live_browser(driver),
            [
                Type(action=StepKind.TYPE, index=1, text="Ada"),
                Type(action=StepKind.TYPE, index=2, text="Hi\n"),
            ],
        )

        assert seams.bursts == []
        assert lines[-1].startswith("2. ") and "browser_submit" in lines[-1]

    async def test_a_guessed_value_the_burst_typed_is_listed_as_a_guess(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        seams.result = _ended(JevStop.DONE, [])
        browser = live_browser(_form_driver())

        await run_steps(
            browser,
            [
                Type(action=StepKind.TYPE, index=1, text="Ada"),
                Type(action=StepKind.TYPE, index=2, text="ada@shop.test", guessed=True),
            ],
        )

        assert browser.record.guesses == {"Email": "ada@shop.test"}

    async def test_a_password_sent_in_the_burst_is_held_for_the_sign_in_check(
        self, seams: _Seams, act_cards: list[_Card]
    ) -> None:
        seams.result = _ended(JevStop.DONE, [])
        secrets = RunSecrets({"password": BrowserSecret(value="hunter2", site="shop.test")})
        driver = FakeDriver({1: element("Email"), 2: element("Password", input_type="password")})
        browser = live_browser(driver, secrets=secrets)

        await run_steps(
            browser,
            [
                Type(action=StepKind.TYPE, index=1, text="ada@shop.test"),
                Type(action=StepKind.TYPE, index=2, text="<secret>password</secret>"),
            ],
        )

        [(goal, _)] = seams.bursts
        assert "<secret>password</secret>" in goal and "hunter2" not in goal
        assert browser.record.typed_secrets == ["password"]

    async def test_a_password_spelled_out_is_held_as_a_secret_before_jev_types_it(
        self, seams: _Seams, act_cards: list[_Card], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        driver = FakeDriver({1: element("Email"), 2: element("Password", input_type="password")})
        browser = live_browser(driver)
        masked_when_jev_ran: list[bool] = []

        class _Runner:
            def __init__(self, **kwargs: object) -> None:
                pass

            async def burst(self, goal: str, done_when: str) -> BurstResult:
                masked_when_jev_ran.append("s3cret!" not in browser.secrets.redact(goal))
                return _ended(JevStop.DONE, [_typed("Password", "s3cret!")])

        monkeypatch.setattr(jev, "JevRunner", _Runner)

        lines = await run_steps(
            browser,
            [
                Type(action=StepKind.TYPE, index=1, text="ada@shop.test"),
                Type(action=StepKind.TYPE, index=2, text="s3cret!"),
            ],
        )

        assert masked_when_jev_ran == [True]
        assert "s3cret!" not in "\n".join(lines)


# --- what a burst says in browser_act's answer ---


def _burst(stop: JevStop, *steps: JevStep) -> BurstResult:
    return BurstResult(
        goal="g",
        done_when="d",
        stop=stop,
        detail="It used its budget.",
        steps=list(steps),
        url="https://site.test/b",
        title="B",
        hidden_frames=[],
    )


def test_each_action_says_what_it_targeted_set_typed_and_whether_the_page_changed() -> None:
    steps = [
        JevStep(JevOperation.CLICK, "Next", "next-btn", "https://site.test/b", None, "u", True),
        JevStep(JevOperation.TYPE_TEXT, "Phone", "", "", "5551234", "u", False, held='"5551"'),
        JevStep(JevOperation.SELECT, "Size", "", "", None, "u", True, option="Large"),
        JevStep(JevOperation.SCROLL_DOWN, "Scroll down", "", "", None, "u", None),
    ]

    assert burst_line(_burst(JevStop.DONE, *steps)) == (
        "Jev filled these in one burst. Its actions: "
        "CLICK Next [#next-btn] -> https://site.test/b (page changed); "
        'TYPE_TEXT Phone = "5551234" (the field holds "5551") (no change); '
        'SELECT Size -> "Large" (page changed); '
        "SCROLL_DOWN Scroll down."
    )


def test_a_burst_with_no_actions_says_none() -> None:
    assert burst_line(_burst(JevStop.DONE)) == "Jev filled these in one burst. Its actions: none."


def test_a_burst_that_stopped_short_says_why_and_that_the_steps_ran_one_at_a_time() -> None:
    assert stopped_line(_burst(JevStop.UNFINISHED)) == (
        "Jev stopped before filling every field (unfinished: It used its budget.); "
        "the steps then ran one at a time."
    )
