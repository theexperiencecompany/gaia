from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import pytest

from app.constants.browser import (
    ALREADY_ON_PAGE,
    GOING_IN_CIRCLES,
    GUESSED_VALUES_HEADER,
    IRREVERSIBLE_REFUSED,
    NO_SNAPSHOT_YET,
    PAGE_CHANGED_STOP,
    PAGE_HELD,
    PAGE_STATE_REVISITS,
    UNKNOWN_ELEMENT,
    UNREACHABLE,
    JevStop,
    StepOutcome,
)
from app.schemas.browser import BrowserAction, BrowserSecret
from app.services.browser import actions
from app.services.browser.actions import (
    click_approved,
    guessed_lines,
    open_page,
    run_steps,
)
from app.services.browser.approval import SubmitApproval
from app.services.browser.driver.page import ActionOutcome, BlockingField, PageElement, PageLoad
from app.services.browser.jev.loop import BurstResult
from app.services.browser.live import LiveBrowser
from app.services.browser.secrets import RunSecrets
from app.services.browser.steps import (
    BrowserStep,
    Click,
    Navigate,
    PageContext,
    Press,
    Scroll,
    Select,
    StepKind,
    Tense,
    Type,
    Wait,
    caption,
)
from tests.unit.services.browser.conftest import (
    FakeDriver,
    browser_owner,
    button,
    element,
    form,
    live_browser,
)


@dataclass
class _Shown:
    caption: str
    actions: list[BrowserAction]
    url: str | None
    title: str | None
    photo: bytes | None


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> list[_Shown]:
    """Capture every step card run_steps shows, each with the photo the page gave."""
    cards: list[_Shown] = []

    def show_step(
        browser: LiveBrowser,
        *,
        caption: str,
        actions: list[BrowserAction],
        url: str | None,
        title: str | None,
        photo: bytes | None,
    ) -> None:
        assert isinstance(browser, LiveBrowser)
        cards.append(_Shown(caption, actions, url, title, photo))

    async def photograph(browser: LiveBrowser) -> bytes | None:
        return b"photo-of-" + (await browser.driver.url()).encode()

    monkeypatch.setattr(actions, "show_step", show_step)
    monkeypatch.setattr(actions, "photograph", photograph)
    return cards


_PAY = element("Pay $20", tag="button", input_type="")
_NAME = element("Name")


async def test_an_unknown_element_after_a_snapshot_says_to_take_a_fresh_one(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver()
    browser = live_browser(driver)
    browser.snapshotted = True
    lines = await run_steps(browser, [Click(action=StepKind.CLICK, index=5)])
    assert lines == [f"1. {UNKNOWN_ELEMENT.format(index=5)}"]
    assert driver.acted == []
    assert shown == []


async def test_an_unknown_element_before_any_snapshot_says_to_take_one_first(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver({1: _NAME})
    lines = await run_steps(
        live_browser(driver),
        [Type(action=StepKind.TYPE, index=1, text="Ada"), Click(action=StepKind.CLICK, index=5)],
    )
    assert lines[1] == f"2. {NO_SNAPSHOT_YET}"
    assert [name for name, _, _ in driver.acted] == ["input"]


async def test_a_final_click_is_refused_and_nothing_after_it_runs(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME, 3: _PAY})
    lines = await run_steps(
        live_browser(driver),
        [Click(action=StepKind.CLICK, index=3), Type(action=StepKind.TYPE, index=1, text="Ada")],
    )
    assert lines == [f"1. {IRREVERSIBLE_REFUSED.format(index=3, label='Pay $20', kind='pay')}"]
    assert driver.acted == []
    assert shown == []


async def test_an_approved_final_click_runs(shown: list[_Shown]) -> None:
    driver = FakeDriver({3: _PAY})
    browser = live_browser(driver)
    browser.snapshotted = True
    approval = SubmitApproval(index=3, label="Pay $20", site="shop.test")
    lines = await click_approved(browser, approval)
    assert driver.acted == [("click", {"index": 3}, None)]
    assert lines == [
        f"1. {caption([BrowserAction(name='click', inputs={'index': 3}, target='Pay $20')], Tense.PAST)}"
    ]


_ROBOT_BOX = element(input_type="checkbox").model_copy(
    update={"label": "I'm not a robot", "toggle_texts": ("I'm not a robot",)}
)
_PROCEED_UNSAFE = element("Proceed to shop.test (unsafe)", tag="a", input_type="").model_copy(
    update={"document_url": "chrome-error://chromewebdata/", "error_code": "NET::ERR_CERT_INVALID"}
)


@pytest.mark.parametrize(
    ("approved", "said", "holds_the_site"),
    [(_ROBOT_BOX, "human check", True), (_PROCEED_UNSAFE, "security warning", False)],
)
async def test_an_approved_click_on_the_users_own_step_is_never_clicked(
    approved: PageElement, said: str, holds_the_site: bool, shown: list[_Shown]
) -> None:
    driver = FakeDriver({3: approved}, url="https://shop.test/checkout")
    browser = live_browser(driver)
    browser.snapshotted = True
    approval = SubmitApproval(index=3, label=approved.label, site="shop.test")

    lines = await click_approved(browser, approval)

    assert driver.acted == []
    assert said in lines[0]
    # A bot check waits on the user, so unattended runs are held from its site; a warning does not.
    step = browser.record.user_step
    assert (step.url if step else None) == (
        "https://shop.test/checkout" if holds_the_site else None
    )


async def test_an_approved_click_that_leaves_the_page_where_it_was_goes_in_circles() -> None:
    driver = FakeDriver({3: element("Next", tag="button", input_type="submit")})
    browser = live_browser(driver)
    browser.snapshotted = True
    approval = SubmitApproval(index=3, label="Next", site="shop.test")

    said = [await click_approved(browser, approval) for _ in range(PAGE_STATE_REVISITS + 1)]

    circling = GOING_IN_CIRCLES.format(page=browser.record.task, count=PAGE_STATE_REVISITS)
    assert said[PAGE_STATE_REVISITS - 1][-1] == circling
    assert said[-1] == [circling]
    assert len(driver.acted) == PAGE_STATE_REVISITS


async def test_what_ended_a_step_run_is_kept_as_its_outcome(shown: list[_Shown]) -> None:
    browser = live_browser(FakeDriver({1: _NAME, 3: _PAY}))

    await run_steps(browser, [Click(action=StepKind.CLICK, index=3)])

    assert browser.outcome is StepOutcome.IRREVERSIBLE_REFUSED


async def test_a_run_going_in_circles_is_kept_as_its_outcome() -> None:
    driver = FakeDriver({3: element("Next", tag="button", input_type="submit")})
    browser = live_browser(driver)
    browser.snapshotted = True
    approval = SubmitApproval(index=3, label="Next", site="shop.test")

    for _ in range(PAGE_STATE_REVISITS + 1):
        await click_approved(browser, approval)

    assert browser.outcome is StepOutcome.CIRCLING


async def test_a_retyped_value_that_changes_nothing_is_never_kept_in_the_runs_visits(
    shown: list[_Shown],
) -> None:
    """B15: the loop guard keyed a no-op step by its JSON, so a literal password landed in Redis."""
    browser = live_browser(FakeDriver({1: _NAME}))
    retype = Type(action=StepKind.TYPE, index=1, text="hunter22-literal")

    await run_steps(browser, [retype])
    await run_steps(browser, [retype])

    visits = browser.this_run().visits
    assert visits and all("hunter22-literal" not in key for key in visits)
    assert max(visits.values()) == 2


async def test_a_step_shows_its_card_with_its_page_and_photo(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    driver.moves["input"] = "https://shop.test/cart?typed"
    browser = live_browser(driver)
    await run_steps(browser, [Type(action=StepKind.TYPE, index=1, text="Ada")])
    assert shown == [
        _Shown(
            caption="Filled Name on Cart",
            actions=[
                BrowserAction(
                    name="type",
                    inputs={"index": 1, "text": "Ada"},
                    target="Name",
                )
            ],
            url="https://shop.test/cart?typed",
            title="Cart",
            photo=b"photo-of-https://shop.test/cart?typed",
        )
    ]


async def test_a_step_on_no_element_looks_none_up(shown: list[_Shown]) -> None:
    driver = FakeDriver({2: _NAME})
    lines = await run_steps(live_browser(driver), [Scroll(action=StepKind.SCROLL)])
    assert driver.acted == [("scroll", {"down": True, "pages": 1.0, "index": None}, None)]
    assert shown[0].actions[0].target is None
    assert lines == [
        f"1. {caption([BrowserAction(name='scroll', inputs={}, target=None)], Tense.PAST)}"
    ]


async def test_secrets_reach_the_action_only_when_the_run_has_some(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    secrets = RunSecrets({"pw": BrowserSecret(value="hunter22", site="shop.test")})
    await run_steps(
        live_browser(driver, secrets=secrets), [Type(action=StepKind.TYPE, index=1, text="Ada")]
    )
    assert driver.acted[0][2] == secrets.sensitive_data()


async def test_a_failed_step_says_so_masked_and_stops_the_sequence(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    driver.outcomes["input"] = ActionOutcome(error="field hunter22\n  is gone", content=None)
    secrets = RunSecrets({"pw": BrowserSecret(value="hunter22", site="shop.test")})
    lines = await run_steps(
        live_browser(driver, secrets=secrets),
        [Type(action=StepKind.TYPE, index=1, text="Ada"), Click(action=StepKind.CLICK, index=1)],
    )
    described = caption(
        [BrowserAction(name="type", inputs={"index": 1, "text": "Ada"}, target="Name")],
        Tense.PAST,
    )
    assert lines == [f"1. {described}: failed: field <secret>pw</secret> is gone"]
    assert len(driver.acted) == 1
    assert shown == []


async def test_what_a_step_read_is_said_collapsed_and_cut(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    driver.outcomes["click"] = ActionOutcome(error=None, content="a  b\n" + "x" * 700)
    lines = await run_steps(live_browser(driver), [Click(action=StepKind.CLICK, index=1)])
    detail = lines[0].split(": ", 1)[1]
    assert detail.startswith("a b xxx")
    assert len(detail) == 600
    assert detail.endswith("…")


async def test_a_result_cut_inside_a_secret_keeps_no_prefix_of_it(shown: list[_Shown]) -> None:
    """A2: the result was cut before it was masked, so the cut half of a secret stayed."""
    driver = FakeDriver({1: _NAME})
    driver.outcomes["click"] = ActionOutcome(error=None, content="x" * 595 + "hunter22 and on")
    secrets = RunSecrets({"pw": BrowserSecret(value="hunter22", site="shop.test")})
    lines = await run_steps(
        live_browser(driver, secrets=secrets), [Click(action=StepKind.CLICK, index=1)]
    )
    assert "hunt" not in lines[0]
    assert lines[0].endswith("x…")


async def test_a_result_of_exactly_the_cap_is_not_cut(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    driver.outcomes["click"] = ActionOutcome(error=None, content="y" * 600)
    lines = await run_steps(live_browser(driver), [Click(action=StepKind.CLICK, index=1)])
    assert lines[0].endswith(": " + "y" * 600)


async def test_a_page_change_stops_the_sequence_and_says_how_many_were_skipped(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver({1: _NAME, 2: _NAME})
    driver.moves["click"] = "https://shop.test/next"
    lines = await run_steps(
        live_browser(driver),
        [
            Click(action=StepKind.CLICK, index=1),
            Type(action=StepKind.TYPE, index=2, text="a"),
            Type(action=StepKind.TYPE, index=2, text="b"),
        ],
    )
    assert lines[1] == PAGE_CHANGED_STOP.format(count=2)
    assert [name for name, _, _ in driver.acted] == ["click"]


async def test_a_tab_switch_is_a_page_change(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    driver.switches["click"] = "CD34"
    lines = await run_steps(
        live_browser(driver),
        [Click(action=StepKind.CLICK, index=1), Click(action=StepKind.CLICK, index=1)],
    )
    assert lines[1] == PAGE_CHANGED_STOP.format(count=1)


async def test_a_page_change_on_the_last_step_says_nothing_more(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    driver.moves["click"] = "https://shop.test/next"
    lines = await run_steps(live_browser(driver), [Click(action=StepKind.CLICK, index=1)])
    assert len(lines) == 1


async def test_steps_on_an_unchanged_page_all_run(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    lines = await run_steps(
        live_browser(driver),
        [
            Type(action=StepKind.TYPE, index=1, text="a"),
            Type(action=StepKind.TYPE, index=1, text="b"),
        ],
    )
    assert [line[:2] for line in lines] == ["1.", "2."]


async def test_a_guessed_value_is_recorded_under_its_field(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME, 2: element("")})
    browser = live_browser(driver)
    await run_steps(
        browser,
        [
            Type(action=StepKind.TYPE, index=1, text="Ada", guessed=True),
            Type(action=StepKind.TYPE, index=2, text="42", guessed=True),
            Type(action=StepKind.TYPE, index=1, text="Ada Lovelace"),
        ],
    )
    assert browser.record.guesses == {"Name": "Ada", "[2]": "42"}
    assert guessed_lines(browser) == [GUESSED_VALUES_HEADER, "- Name: Ada", "- [2]: 42"]


async def test_typing_on_a_label_replaces_what_its_field_holds(shown: list[_Shown]) -> None:
    # Browser-Use clears the node it is given; a label holds no text, so a retyped value was appended.
    driver = FakeDriver({18: element("Email", tag="label", input_type=""), 3: element("Email")})
    driver.label_fields[18] = 3
    lines = await run_steps(
        live_browser(driver), [Type(action=StepKind.TYPE, index=18, text="ada@work.test")]
    )
    assert [(name, params["index"]) for name, params, _ in driver.acted] == [("input", 3)]
    assert lines == ["1. Filled Email"]


_REFUSED = ActionOutcome(error="net::ERR_CONNECTION_REFUSED", content=None)


async def test_a_page_that_fails_to_load_once_is_opened_on_the_retry(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    driver.queued["navigate"] = [_REFUSED]
    opening = Navigate(action=StepKind.NAVIGATE, url="https://shop.test/checkout")
    lines = await open_page(live_browser(driver), opening)
    assert [params["url"] for _, params, _ in driver.acted] == ["https://shop.test/checkout"] * 2
    assert lines == ["1. Opened the page"]


async def test_a_page_that_fails_twice_is_told_with_its_error(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    driver.queued["navigate"] = [_REFUSED, _REFUSED]
    opening = Navigate(action=StepKind.NAVIGATE, url="https://shop.test/checkout")
    lines = await open_page(live_browser(driver), opening)
    assert len(driver.acted) == 2
    assert lines == ["1. Opened the page: failed: net::ERR_CONNECTION_REFUSED"]


async def test_a_failed_open_and_its_retry_show_no_card_captioned_as_done(
    shown: list[_Shown],
) -> None:
    """Regression: a refused open and its retry showed two "Opened localhost" cards on Telegram."""
    driver = FakeDriver()
    driver.queued["navigate"] = [_REFUSED, _REFUSED]
    await open_page(
        live_browser(driver), Navigate(action=StepKind.NAVIGATE, url="https://shop.test/checkout")
    )
    assert shown == []


async def test_an_open_that_loads_on_its_retry_shows_one_card(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    driver.queued["navigate"] = [_REFUSED]
    await open_page(
        live_browser(driver), Navigate(action=StepKind.NAVIGATE, url="https://shop.test/checkout")
    )
    assert [card.caption for card in shown] == ["Opened Cart"]


async def test_a_card_names_where_the_step_left_the_page_as_the_page_states_it(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver({1: element("Next", tag="button", input_type="submit")})
    driver.moves["click"] = "https://apply.test/founders/2"
    driver.context = PageContext(
        title="Founder Program Application",
        headings=("Founder Program Application", "Your company"),
        step=2,
        steps=3,
    )
    lines = await run_steps(live_browser(driver), [Click(action=StepKind.CLICK, index=1)])
    assert [card.caption for card in shown] == ["Moved to page 2 of 3: Your company"]
    assert [card.title for card in shown] == ["Founder Program Application"]
    assert lines == ["1. Moved to the next page"]


async def test_a_card_never_shows_a_held_secret_the_page_title_carries_even_clipped(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver({1: _NAME})
    driver.context = PageContext(title="Account for the vault: correct horse\nbattery staple today")
    browser = live_browser(driver)
    browser.secrets.learn("correct horse battery staple")
    await run_steps(browser, [Type(action=StepKind.TYPE, index=1, text="Ada")])
    [card] = shown
    assert "horse" not in card.caption
    assert "horse" not in (card.title or "")


async def test_a_card_masks_a_held_secret_whose_spacing_the_caption_collapses(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver({1: _NAME})
    driver.context = PageContext(title="Vault: correct  horse battery staple")
    browser = live_browser(driver)
    browser.secrets.learn("correct  horse battery staple")
    await run_steps(browser, [Type(action=StepKind.TYPE, index=1, text="Ada")])
    [card] = shown
    assert "horse" not in card.caption
    assert "horse" not in (card.title or "")


async def test_a_step_that_failed_shows_no_card(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: element("Details", tag="button", input_type="")})
    driver.outcomes["click"] = ActionOutcome(error="Element is not clickable", content=None)
    lines = await run_steps(live_browser(driver), [Click(action=StepKind.CLICK, index=1)])
    assert shown == []
    assert "failed: Element is not clickable" in lines[0]


def test_no_guesses_say_nothing() -> None:
    assert guessed_lines(live_browser()) == []


async def test_a_password_typed_into_a_password_field_is_learned(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: element("Password", input_type="password"), 2: _NAME})
    browser = live_browser(driver)
    await run_steps(browser, [Type(action=StepKind.TYPE, index=1, text="s3cret!")])
    await run_steps(browser, [Type(action=StepKind.TYPE, index=2, text="Ada")])
    assert "s3cret!" not in browser.secrets.redact("pw s3cret!")
    assert "Ada" in browser.secrets.redact("name Ada")


def _field(button_label: str, *, substantial: bool) -> PageElement:
    """Return a field whose form's Enter presses a submit button labelled button_label."""
    pressed = button(button_label, substantial=substantial)
    return element("Name", form=form(substantial=substantial, button=pressed))


async def test_enter_in_a_long_form_is_refused(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    driver.focused_on = _field("", substantial=True)
    lines = await run_steps(
        live_browser(driver), [Press(action=StepKind.PRESS, keys="Control+ENTER")]
    )
    assert lines == [f"1. {IRREVERSIBLE_REFUSED.format(index=None, label='', kind='submit')}"]
    assert driver.acted == []


async def test_enter_on_a_focused_pay_button_is_refused_as_a_payment(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    driver.focused_on = element("Place order", tag="button", input_type="button")
    lines = await run_steps(live_browser(driver), [Press(action=StepKind.PRESS, keys="Enter")])
    assert lines == [f"1. {IRREVERSIBLE_REFUSED.format(index=None, label='', kind='pay')}"]
    assert driver.acted == []


@pytest.mark.parametrize(
    "focused", [_field("", substantial=False), _field("Search", substantial=True), None]
)
async def test_enter_that_commits_nothing_runs(
    focused: PageElement | None, shown: list[_Shown]
) -> None:
    driver = FakeDriver()
    driver.focused_on = focused
    await run_steps(live_browser(driver), [Press(action=StepKind.PRESS, keys="Enter")])
    assert driver.acted == [("send_keys", {"keys": "Enter"}, None)]


async def test_a_key_other_than_enter_is_never_classified(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    driver.focused_on = _field("Place order", substantial=False)
    await run_steps(live_browser(driver), [Press(action=StepKind.PRESS, keys="Tab")])
    assert driver.acted == [("send_keys", {"keys": "Tab"}, None)]


async def test_typing_into_a_final_looking_field_is_not_refused(shown: list[_Shown]) -> None:
    driver = FakeDriver({3: _PAY})
    await run_steps(live_browser(driver), [Type(action=StepKind.TYPE, index=3, text="x")])
    assert [name for name, _, _ in driver.acted] == ["input"]


async def test_a_secret_another_process_holds_types_nothing_and_is_asked_for_again(
    shown: list[_Shown],
) -> None:
    """S7: reattached in another process, a step with a placeholder went to the page with no value for it."""
    driver = FakeDriver({1: _NAME, 2: element("Password", input_type="password")})
    browser = live_browser(driver)
    browser.record.secret_names = ["pw"]
    lines = await run_steps(
        browser,
        [
            Type(action=StepKind.TYPE, index=1, text="ada"),
            Type(action=StepKind.TYPE, index=2, text="<secret>pw</secret>"),
            Click(action=StepKind.CLICK, index=1),
        ],
    )
    assert [name for name, _, _ in driver.acted] == ["input"]
    assert lines[1].startswith("2. pw cannot be typed")
    assert "Pass the secrets again" in lines[1]
    assert len(lines) == 2


@pytest.mark.parametrize("keys", ["Return", "Shift+Return", "\n", "x\r"])
async def test_every_spelling_of_enter_in_a_long_form_is_refused(
    keys: str, shown: list[_Shown]
) -> None:
    driver = FakeDriver()
    driver.focused_on = _field("", substantial=True)
    lines = await run_steps(live_browser(driver), [Press(action=StepKind.PRESS, keys=keys)])
    assert lines == [f"1. {IRREVERSIBLE_REFUSED.format(index=None, label='', kind='submit')}"]
    assert driver.acted == []


@pytest.mark.parametrize("text", ["Ada\n", "Ada\r"])
async def test_a_line_break_typed_into_a_long_forms_field_is_refused(
    text: str, shown: list[_Shown]
) -> None:
    driver = FakeDriver({1: _field("", substantial=True)})
    lines = await run_steps(live_browser(driver), [Type(action=StepKind.TYPE, index=1, text=text)])
    assert lines[0].startswith("1. [1] (Name) is a final submit step"), lines
    assert driver.acted == []


@pytest.mark.parametrize("keys", ["Space", "space", " ", "Shift+Space", "NumpadEnter"])
async def test_a_key_that_activates_a_focused_pay_button_is_refused(
    keys: str, shown: list[_Shown]
) -> None:
    driver = FakeDriver()
    driver.focused_on = element("Place order", tag="button", input_type="button")
    lines = await run_steps(live_browser(driver), [Press(action=StepKind.PRESS, keys=keys)])
    assert lines == [f"1. {IRREVERSIBLE_REFUSED.format(index=None, label='', kind='pay')}"]
    assert driver.acted == []


async def test_space_ticking_a_standalone_consent_box_is_refused(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    box = element(input_type="checkbox").model_copy(
        update={"toggle_texts": ("I agree to the Terms",)}
    )
    driver.focused_on = box
    lines = await run_steps(live_browser(driver), [Press(action=StepKind.PRESS, keys="Space")])
    assert lines == [f"1. {IRREVERSIBLE_REFUSED.format(index=None, label='', kind='agree')}"]


async def test_space_typed_into_a_long_forms_field_runs(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    driver.focused_on = _field("", substantial=True)
    await run_steps(live_browser(driver), [Press(action=StepKind.PRESS, keys="Space")])
    assert driver.acted == [("send_keys", {"keys": "Space"}, None)]


async def test_choosing_an_option_on_a_final_looking_element_runs(shown: list[_Shown]) -> None:
    driver = FakeDriver({4: element("Place order", tag="select", input_type="")})
    await run_steps(live_browser(driver), [Select(action=StepKind.SELECT, index=4, option="Two")])
    assert [name for name, _, _ in driver.acted] == ["select_dropdown"]


_CITY_MISSING = BlockingField(label="City", missing=True, message="")


async def test_a_press_that_is_not_enter_is_never_judged_as_a_submit(shown: list[_Shown]) -> None:
    driver = FakeDriver()
    driver.blocking = [_CITY_MISSING]
    browser = live_browser(driver)

    tabbed = await run_steps(browser, [Press(action=StepKind.PRESS, keys="Tab")])
    entered = await run_steps(browser, [Press(action=StepKind.PRESS, keys="Enter")])

    assert not any("City" in line for line in tabbed)
    assert entered[-1] == PAGE_HELD.format(fields="required field City is empty")


async def test_different_steps_that_change_nothing_are_not_the_same_loop(
    shown: list[_Shown],
) -> None:
    browser = live_browser(FakeDriver({1: _NAME}))

    said = [
        await run_steps(browser, [Type(action=StepKind.TYPE, index=1, text=str(attempt))])
        for attempt in range(PAGE_STATE_REVISITS)
    ]

    assert not any("going in circles" in line.lower() for lines in said for line in lines)
    assert sorted(browser.this_run().visits.values()) == [1] * PAGE_STATE_REVISITS


async def test_a_step_on_no_element_never_asks_what_the_page_has_focused(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver()
    driver.focused_on = _ROBOT_BOX

    await run_steps(live_browser(driver), [Scroll(action=StepKind.SCROLL)])

    assert [name for name, _, _ in driver.acted] == ["scroll"]


@pytest.mark.parametrize(
    ("on", "asked"),
    [
        ("https://shop.test/cart/", "https://shop.test/cart"),
        ("https://shop.test/cart", "https://shop.test/cart/"),
    ],
)
async def test_a_trailing_slash_does_not_make_another_page(
    on: str, asked: str, shown: list[_Shown]
) -> None:
    driver = FakeDriver(url=on)

    lines = await open_page(live_browser(driver), Navigate(action=StepKind.NAVIGATE, url=asked))

    assert driver.acted == []
    assert lines == [f"1. {ALREADY_ON_PAGE.format(url=asked)}"]


async def test_a_page_whose_address_ends_in_a_capital_x_is_the_page_it_is_on(
    shown: list[_Shown],
) -> None:
    on = "https://shop.test/pageX"
    driver = FakeDriver(url=on)

    lines = await open_page(live_browser(driver), Navigate(action=StepKind.NAVIGATE, url=on))

    assert driver.acted == []
    assert lines == [f"1. {ALREADY_ON_PAGE.format(url=on)}"]


async def test_once_the_users_site_is_down_another_page_of_it_may_still_open(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver(url="about:blank")
    driver.outcomes["navigate"] = ActionOutcome(error="net::ERR_CONNECTION_REFUSED", content=None)
    owner = browser_owner(stream_id="run-1", said_by_user=("Check shop.test",))
    browser = live_browser(driver, owner=owner)
    await open_page(browser, Navigate(action=StepKind.NAVIGATE, url="https://shop.test/cart"))

    await open_page(browser, Navigate(action=StepKind.NAVIGATE, url="https://shop.test/orders"))

    assert [params["url"] for _, params, _ in driver.acted][-1] == "https://shop.test/orders"


async def test_the_error_that_kept_the_users_site_from_opening_ends_the_run_saying_it(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver(url="about:blank")
    driver.outcomes["navigate"] = ActionOutcome(error="net::ERR_CONNECTION_REFUSED", content=None)
    owner = browser_owner(stream_id="run-1", said_by_user=("Check shop.test",))

    lines = await open_page(
        live_browser(driver, owner=owner),
        Navigate(action=StepKind.NAVIGATE, url="https://shop.test/cart"),
    )

    assert lines[-1] == UNREACHABLE.format(host="shop.test", error="net::ERR_CONNECTION_REFUSED")


async def test_the_whole_error_that_kept_the_users_site_from_opening_is_said(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver(url="about:blank")
    error = "proxy: failed: ERR_CONNECTION_REFUSED"
    driver.outcomes["navigate"] = ActionOutcome(error=error, content=None)
    owner = browser_owner(stream_id="run-1", said_by_user=("Check shop.test",))

    lines = await open_page(
        live_browser(driver, owner=owner),
        Navigate(action=StepKind.NAVIGATE, url="https://shop.test/cart"),
    )

    assert lines[-1] == UNREACHABLE.format(host="shop.test", error=error)


_NEXT = element("Next", tag="button", input_type="submit")
_ROBOT = element("I'm not a robot", input_type="checkbox").model_copy(
    update={"toggle_texts": ("I'm not a robot",)}
)
_USERS_SITE = "https://shop.test/cart"


async def _held(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _fake(browser).elements_by_index[1] = _NEXT
    _fake(browser).blocking = [BlockingField(label="City", missing=True, message="")]
    return await run_steps(browser, [Click(action=StepKind.CLICK, index=1)])


async def _users_own(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _fake(browser).elements_by_index[3] = _ROBOT
    return await run_steps(browser, [Click(action=StepKind.CLICK, index=3)])


async def _moved_mid_sequence(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _fake(browser).elements_by_index.update({1: _NAME, 2: _NAME})
    _fake(browser).moves["click"] = "https://shop.test/next"
    steps: list[BrowserStep] = [
        Click(action=StepKind.CLICK, index=1),
        Type(action=StepKind.TYPE, index=2, text="a"),
    ]
    return await run_steps(browser, steps)


async def _moved_by_a_burst(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    driver = _fake(browser)
    driver.elements_by_index.update({1: _NAME, 2: element("City"), 3: _NAME})

    async def fill_fields(browser: LiveBrowser, fields: object) -> BurstResult:
        driver.current_url = "https://shop.test/next"
        return BurstResult(
            goal="",
            done_when="",
            stop=JevStop.DONE,
            detail="",
            steps=[],
            url="",
            title="",
            hidden_frames=[],
        )

    monkeypatch.setattr(actions, "fill_fields", fill_fields)
    steps: list[BrowserStep] = [
        Type(action=StepKind.TYPE, index=1, text="Ada"),
        Type(action=StepKind.TYPE, index=2, text="Pune"),
        Click(action=StepKind.CLICK, index=3),
    ]
    return await run_steps(browser, steps)


async def _unknown_element(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    browser.snapshotted = True
    return await run_steps(browser, [Click(action=StepKind.CLICK, index=9)])


async def _navigate_on_a_secret_not_held(
    browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    browser.record.secret_names = ["token"]
    url = "https://shop.test/<secret>token</secret>"
    return await open_page(browser, Navigate(action=StepKind.NAVIGATE, url=url))


async def _failed(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _fake(browser).elements_by_index[1] = _NAME
    _fake(browser).outcomes["input"] = ActionOutcome(error="field is gone", content=None)
    return await run_steps(browser, [Type(action=StepKind.TYPE, index=1, text="Ada")])


async def _detour(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    browser.this_run().unreachable = "I couldn't reach shop.test: ERR_CONNECTION_REFUSED"
    return await open_page(browser, Navigate(action=StepKind.NAVIGATE, url="https://other.test"))


async def _already_there(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    return await open_page(browser, Navigate(action=StepKind.NAVIGATE, url=_USERS_SITE))


async def _not_reached(browser: LiveBrowser, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _fake(browser).current_url = "about:blank"
    _fake(browser).queued["navigate"] = [_REFUSED, _REFUSED]
    return await open_page(browser, Navigate(action=StepKind.NAVIGATE, url=_USERS_SITE))


def _fake(browser: LiveBrowser) -> FakeDriver:
    assert isinstance(browser.driver, FakeDriver)
    return browser.driver


@pytest.mark.parametrize(
    ("drive", "outcome", "said"),
    [
        (_held, StepOutcome.HELD, "The page did not move"),
        (_users_own, StepOutcome.USER_ONLY_REFUSED, "I'm not a robot"),
        (_moved_mid_sequence, StepOutcome.PAGE_CHANGED, PAGE_CHANGED_STOP.format(count=1)),
        (_moved_by_a_burst, StepOutcome.PAGE_CHANGED, PAGE_CHANGED_STOP.format(count=1)),
        (_unknown_element, StepOutcome.UNRUNNABLE, UNKNOWN_ELEMENT.format(index=9)),
        (_navigate_on_a_secret_not_held, StepOutcome.UNRUNNABLE, "token cannot be typed"),
        (_failed, StepOutcome.FAILED, "failed: field is gone"),
        (_detour, StepOutcome.DETOUR_REFUSED, "Not opened: https://other.test"),
        (_already_there, StepOutcome.ALREADY_ON_PAGE, "it was not reloaded"),
        (_not_reached, StepOutcome.NOT_REACHED, "I couldn't reach shop.test"),
    ],
)
async def test_each_way_a_call_ends_is_said_and_kept_as_its_outcome(
    shown: list[_Shown],
    monkeypatch: pytest.MonkeyPatch,
    drive: Callable[[LiveBrowser, pytest.MonkeyPatch], Awaitable[list[str]]],
    outcome: StepOutcome,
    said: str,
) -> None:
    owner = browser_owner(said_by_user=("Check my cart on shop.test",))
    browser = live_browser(FakeDriver(), owner=owner)

    lines = await drive(browser, monkeypatch)

    assert said in lines[-1]
    assert browser.outcome is outcome


async def test_a_run_going_in_circles_is_marked_to_stop() -> None:
    driver = FakeDriver({3: element("Next", tag="button", input_type="submit")})
    browser = live_browser(driver)
    browser.snapshotted = True
    approval = SubmitApproval(index=3, label="Next", site="shop.test")

    for _ in range(PAGE_STATE_REVISITS - 1):
        await click_approved(browser, approval)
    assert not browser.this_run().went_in_circles
    await click_approved(browser, approval)

    assert browser.this_run().went_in_circles


async def test_coming_back_to_a_page_with_changed_values_is_progress_not_a_circle(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver({1: _NEXT}, url="https://shop.test/apply/3")
    browser = live_browser(driver)
    for values in ("city=", "city=", "city=Pune", "city=Pune"):
        driver.form_state = values
        await run_steps(browser, [Click(action=StepKind.CLICK, index=1)])

    assert not browser.this_run().went_in_circles


async def test_a_key_that_commits_nothing_is_never_held_by_the_page(shown: list[_Shown]) -> None:
    driver = FakeDriver({1: _NAME})
    driver.blocking = [BlockingField(label="City", missing=True, message="")]

    tab = await run_steps(live_browser(driver), [Press(action=StepKind.PRESS, keys="Tab")])

    assert not any("did not move" in line for line in tab)


async def test_two_different_steps_that_change_nothing_are_not_one_circle(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver({1: _NAME, 2: element("City")})
    browser = live_browser(driver)
    first = Type(action=StepKind.TYPE, index=1, text="Ada")
    second = Type(action=StepKind.TYPE, index=2, text="Pune")

    for step in (first, second, first, second):
        await run_steps(browser, [step])

    assert not browser.this_run().went_in_circles


async def test_a_step_on_an_element_is_judged_by_that_element_not_by_what_has_focus(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver({1: _NAME})
    driver.focused_on = _ROBOT

    lines = await run_steps(live_browser(driver), [Type(action=StepKind.TYPE, index=1, text="Ada")])

    assert [name for name, _, _ in driver.acted] == ["input"]
    assert not any("robot" in line for line in lines)


async def test_a_burst_shows_one_card_naming_each_field_and_what_went_in(
    shown: list[_Shown], monkeypatch: pytest.MonkeyPatch
) -> None:
    driver = FakeDriver({1: _NAME, 2: element("City")})

    async def fill_fields(browser: LiveBrowser, fields: object) -> BurstResult:
        return BurstResult(
            goal="",
            done_when="",
            stop=JevStop.DONE,
            detail="",
            steps=[],
            url="",
            title="",
            hidden_frames=[],
        )

    monkeypatch.setattr(actions, "fill_fields", fill_fields)

    await run_steps(
        live_browser(driver),
        [
            Type(action=StepKind.TYPE, index=1, text="Ada"),
            Type(action=StepKind.TYPE, index=2, text="Pune"),
        ],
    )

    assert [(a.target, a.inputs) for a in shown[-1].actions] == [
        ("Name", {"index": 1, "text": "Ada"}),
        ("City", {"index": 2, "text": "Pune"}),
    ]


async def test_opening_the_page_the_browser_is_on_ignores_a_trailing_slash(
    shown: list[_Shown],
) -> None:
    driver = FakeDriver(url="https://shop.test/apply/")

    lines = await open_page(
        live_browser(driver), Navigate(action=StepKind.NAVIGATE, url="https://shop.test/apply")
    )

    assert lines == [f"1. {ALREADY_ON_PAGE.format(url='https://shop.test/apply')}"]
    assert driver.acted == []


async def test_once_the_users_site_is_unreachable_it_may_still_be_opened_again(
    shown: list[_Shown],
) -> None:
    owner = browser_owner(said_by_user=("Check my cart on shop.test",))
    driver = FakeDriver(url="about:blank")
    browser = live_browser(driver, owner=owner)
    browser.this_run().unreachable = "I couldn't reach shop.test: ERR_CONNECTION_REFUSED"

    await open_page(browser, Navigate(action=StepKind.NAVIGATE, url=_USERS_SITE))

    assert [name for name, _, _ in driver.acted] == ["navigate"]


async def test_a_users_site_that_fails_onto_the_browsers_error_page_is_told_with_its_error(
    shown: list[_Shown],
) -> None:
    owner = browser_owner(said_by_user=("Check my cart on shop.test",))
    driver = FakeDriver(url="about:blank")
    driver.outcomes["navigate"] = ActionOutcome(error="net: failed: refused", content=None)
    driver.loaded = PageLoad(url="chrome-error://chromewebdata/", error_code="", status=0)

    lines = await open_page(
        live_browser(driver, owner=owner), Navigate(action=StepKind.NAVIGATE, url=_USERS_SITE)
    )

    assert lines[-1] == "I couldn't reach shop.test: net: failed: refused"


@pytest.mark.parametrize(
    "step",
    [
        Wait(action=StepKind.WAIT, seconds=3),
        Scroll(action=StepKind.SCROLL, down=True),
    ],
    ids=["wait", "scroll"],
)
async def test_a_step_that_changes_no_page_state_by_design_is_never_a_circle(
    shown: list[_Shown], step: BrowserStep
) -> None:
    """A slow page needs several waits and a long one several scrolls: three of either ended the run as circling."""
    browser = live_browser(FakeDriver({1: _NAME}))

    for _ in range(PAGE_STATE_REVISITS + 1):
        lines = await run_steps(browser, [step])

    assert not browser.this_run().went_in_circles
    assert browser.outcome is not StepOutcome.CIRCLING
    assert not any("circles" in line for line in lines)
