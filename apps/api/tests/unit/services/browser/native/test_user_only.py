from __future__ import annotations

import pytest

from app.constants.browser_native import (
    ALREADY_ON_PAGE,
    GOING_IN_CIRCLES,
    PAGE_HELD,
    PAGE_STATE_REVISITS,
    SECURITY_WARNING_UNNAMED,
    USER_ONLY_REFUSED,
    UserOnlyStep,
)
from app.schemas.browser import BrowserSecret
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.native.actions import open_page, run_steps
from app.services.browser.native.driver.page import (
    BlockingField,
    FormField,
    PageElement,
    PageForm,
    SignInPage,
)
from app.services.browser.native.live import BrowserOwner
from app.services.browser.native.steps import Click, Navigate, Press, Type
from app.services.browser.native.user_only import Typed, user_only_step
from tests.unit.services.browser.native.conftest import FakeDriver, element, native_browser

_SIGN_IN = PageForm(
    fields=(FormField(type="text", autocomplete=""), FormField(type="password", autocomplete="")),
    frames=0,
    default_button=None,
)
_CERT_ERROR = "NET::ERR_CERT_AUTHORITY_INVALID"
_GUESS = Typed(guessed=True, from_user=False, refused_secret=False)


def _checkbox(*texts: str) -> PageElement:
    return element(texts[0], input_type="checkbox").model_copy(update={"toggle_texts": texts})


def _proceed_link() -> PageElement:
    return element("Proceed to localhost (unsafe)", tag="a", input_type="").model_copy(
        update={"document_url": "chrome-error://chromewebdata/", "error_code": _CERT_ERROR}
    )


@pytest.mark.parametrize(
    "check",
    [
        _checkbox("I'm not a robot"),
        _checkbox("I am not a robot"),
        element("Verify you are human", tag="div", input_type=""),
        element("", tag="iframe", input_type="").model_copy(
            update={"frame_src": "https://www.google.com/recaptcha/api2/anchor?k=x"}
        ),
        element("", tag="iframe", input_type="").model_copy(
            update={
                "frame_src": "https://newassets.hcaptcha.com/captcha/v1/abc/static/hcaptcha.html"
            }
        ),
        element("", tag="iframe", input_type="").model_copy(
            update={"frame_src": "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b"}
        ),
        element("", tag="div", input_type="").model_copy(
            update={
                "role": "checkbox",
                "document_url": "https://www.google.com/recaptcha/api2/anchor",
            }
        ),
        element("", tag="div", input_type="").model_copy(
            update={"ancestry": ("rc-anchor", "g-recaptcha")}
        ),
        element("", tag="div", input_type="").model_copy(update={"ancestry": ("cf-turnstile",)}),
        element("Enter the characters shown (CAPTCHA)"),
    ],
)
def test_a_human_check_is_the_users(check: PageElement) -> None:
    assert user_only_step(check) is UserOnlyStep.HUMAN_CHECK


def test_anything_on_the_browser_s_security_warning_is_never_the_executor_s() -> None:
    assert user_only_step(_proceed_link()) is UserOnlyStep.SECURITY_WARNING


@pytest.mark.parametrize(
    "field",
    [element("Password", input_type="password"), element("Username", form=_SIGN_IN)],
)
def test_a_sign_in_field_is_never_typed_from_a_guess(field: PageElement) -> None:
    assert user_only_step(field, _GUESS) is UserOnlyStep.GUESSED_SIGN_IN
    assert user_only_step(field) is None


@pytest.mark.parametrize(
    "ordinary",
    [
        element("City"),
        _checkbox("Remember me"),
        element("Sign in", tag="button", input_type="submit", form=_SIGN_IN),
        element("Robotics club", tag="a", input_type=""),
    ],
)
def test_an_ordinary_step_is_the_executor_s(ordinary: PageElement) -> None:
    assert user_only_step(ordinary, _GUESS) is None


async def test_browser_act_refuses_the_robot_box_and_points_to_a_captcha_handoff() -> None:
    driver = FakeDriver({3: _checkbox("I'm not a robot"), 4: element("Name")})
    lines = await run_steps(
        native_browser(driver),
        [Click(action="click", index=3), Type(action="type", index=4, text="Ada")],
    )
    expected = USER_ONLY_REFUSED[UserOnlyStep.HUMAN_CHECK].format(
        index=3, label="I'm not a robot", error=SECURITY_WARNING_UNNAMED
    )
    assert lines == [f"1. {expected}"]
    assert "kind='captcha'" in expected
    assert driver.acted == []


async def test_browser_act_never_clicks_through_a_certificate_warning() -> None:
    driver = FakeDriver({7: _proceed_link()})
    lines = await run_steps(native_browser(driver), [Click(action="click", index=7)])
    assert lines == [
        "1. "
        + USER_ONLY_REFUSED[UserOnlyStep.SECURITY_WARNING].format(
            index=7, label="Proceed to localhost (unsafe)", error=_CERT_ERROR
        )
    ]
    assert driver.acted == []


async def test_enter_on_a_focused_proceed_link_is_refused_too() -> None:
    driver = FakeDriver({})
    driver.focused_on = _proceed_link()
    lines = await run_steps(native_browser(driver), [Press(action="press", keys="Enter")])
    assert _CERT_ERROR in lines[0]
    assert driver.acted == []


async def test_a_guessed_username_is_not_typed() -> None:
    driver = FakeDriver({3: element("Username", form=_SIGN_IN)})
    lines = await run_steps(
        native_browser(driver), [Type(action="type", index=3, text="admin", guessed=True)]
    )
    assert "Never guess an account" in lines[0]
    assert driver.acted == []


_CODE = element("Code").model_copy(update={"inputmode": "numeric"})
_PASSWORD = element("Password", input_type="password", form=_SIGN_IN)
_SIGN_IN_BUTTON = element("Sign in", tag="button", input_type="submit", form=_SIGN_IN)
_REFUSED = "<secret>password</secret>"
_SECRETS_GIVEN = {"password": BrowserSecret(value="hunter22", site="shop.test")}


@pytest.mark.parametrize(
    "field",
    [
        _CODE,
        element("Verification code").model_copy(update={"max_length": 6}),
        element("").model_copy(update={"autocomplete": "one-time-code"}),
        element("Enter OTP").model_copy(update={"inputmode": "numeric"}),
    ],
)
def test_a_one_time_code_the_user_never_gave_is_theirs_to_type(field: PageElement) -> None:
    unsaid = Typed(guessed=False, from_user=False, refused_secret=False)
    said = Typed(guessed=False, from_user=True, refused_secret=False)
    assert user_only_step(field, unsaid) is UserOnlyStep.ONE_TIME_CODE
    assert user_only_step(field, said) is None


def test_a_long_free_text_field_named_code_is_not_a_one_time_code() -> None:
    promo = element("Promo code")
    assert (
        user_only_step(promo, Typed(guessed=False, from_user=False, refused_secret=False)) is None
    )


async def test_a_guessed_code_is_not_typed_and_the_users_own_is() -> None:
    driver = FakeDriver({3: _CODE})
    owner = BrowserOwner(user_id="u1", conversation_id="c1", said_by_user=("the code is 482913",))
    browser = native_browser(driver, owner=owner)

    guessed = await run_steps(browser, [Type(action="type", index=3, text="123456")])
    given = await run_steps(browser, [Type(action="type", index=3, text="482913")])

    assert "Never guess a code" in guessed[0]
    assert [params["text"] for _, params, _ in driver.acted] == ["482913"]
    assert "Never guess a code" not in given[0]


async def test_a_password_the_site_refused_is_never_sent_again() -> None:
    driver = FakeDriver({4: _PASSWORD, 5: _SIGN_IN_BUTTON}, url="https://shop.test/login")
    driver.moves["click"] = "https://shop.test/login?error=1"
    driver.signing_in = _login_page()
    browser = native_browser(driver, secrets=RunSecrets(_SECRETS_GIVEN))

    await run_steps(
        browser,
        [Type(action="type", index=4, text=_REFUSED), Click(action="click", index=5)],
    )
    again = await run_steps(browser, [Type(action="type", index=4, text=_REFUSED)])

    assert "refused that password" in again[0]
    assert [name for name, _, _ in driver.acted] == ["input", "click"]


async def test_a_password_the_site_took_may_be_typed_again_later() -> None:
    driver = FakeDriver({4: _PASSWORD, 5: _SIGN_IN_BUTTON}, url="https://shop.test/login")
    driver.moves["click"] = "https://shop.test/account"
    browser = native_browser(driver, secrets=RunSecrets(_SECRETS_GIVEN))

    await run_steps(
        browser,
        [Type(action="type", index=4, text=_REFUSED), Click(action="click", index=5)],
    )
    again = await run_steps(browser, [Type(action="type", index=4, text=_REFUSED)])

    assert "refused" not in again[0]
    assert browser.record.refused_secrets == []


async def test_next_and_back_forever_stops_going_in_circles() -> None:
    next_button = element("Next", tag="button", input_type="submit")
    driver = FakeDriver({1: next_button}, url="https://shop.test/apply")
    browser = native_browser(driver)
    pages = ["https://shop.test/apply/2", "https://shop.test/apply"]
    said: list[list[str]] = []
    for turn in range(2 * PAGE_STATE_REVISITS):
        driver.moves["click"] = pages[turn % 2]
        said.append(await run_steps(browser, [Click(action="click", index=1)]))

    circling = GOING_IN_CIRCLES.format(page=browser.record.task, count=PAGE_STATE_REVISITS)
    assert said[2 * PAGE_STATE_REVISITS - 2][-1] == circling
    assert said[-1] == [circling]
    assert len(driver.acted) == 2 * PAGE_STATE_REVISITS - 1


async def test_a_new_run_starts_counting_afresh() -> None:
    next_button = element("Next", tag="button", input_type="submit")
    driver = FakeDriver({1: next_button}, url="https://shop.test/apply")
    driver.moves["click"] = "https://shop.test/apply/2"
    browser = native_browser(driver, owner=BrowserOwner("u1", "c1", stream_id="run-1"))
    for _ in range(PAGE_STATE_REVISITS - 1):
        await run_steps(browser, [Click(action="click", index=1)])
    browser.owner = BrowserOwner("u1", "c1", stream_id="run-2")

    lines = await run_steps(browser, [Click(action="click", index=1)])

    assert "going in circles" not in lines[-1]


def _login_page(*, empty: bool = False, invalid: bool = False, alert: str = "") -> SignInPage:
    return SignInPage(
        password_field=True, password_empty=empty, password_invalid=invalid, alert=alert
    )


@pytest.mark.parametrize(
    "page",
    [
        _login_page(alert="Your username or password is incorrect."),
        _login_page(invalid=True),
        _login_page(empty=True),
    ],
)
async def test_a_password_refused_in_place_is_never_sent_again(page: SignInPage) -> None:
    """Most sites answer a wrong password on the same URL: an error, aria-invalid, or the field emptied."""
    driver = FakeDriver({4: _PASSWORD, 5: _SIGN_IN_BUTTON}, url="https://shop.test/login")
    driver.signing_in = page
    browser = native_browser(driver, secrets=RunSecrets(_SECRETS_GIVEN))

    await run_steps(
        browser,
        [Type(action="type", index=4, text=_REFUSED), Click(action="click", index=5)],
    )
    again = await run_steps(browser, [Type(action="type", index=4, text=_REFUSED)])

    assert "refused that password" in again[0]
    assert [name for name, _, _ in driver.acted] == ["input", "click"]


async def test_a_sign_in_still_answering_in_place_waits_for_its_answer() -> None:
    driver = FakeDriver({4: _PASSWORD, 5: _SIGN_IN_BUTTON}, url="https://shop.test/login")
    driver.signing_in = _login_page()
    browser = native_browser(driver, secrets=RunSecrets(_SECRETS_GIVEN))

    await run_steps(
        browser,
        [Type(action="type", index=4, text=_REFUSED), Click(action="click", index=5)],
    )

    assert browser.record.refused_secrets == []
    assert browser.record.typed_secrets == ["password"]


async def test_opening_the_page_a_reopened_browser_is_on_keeps_its_fields() -> None:
    """Regression: a late reply reopened the paused form filled, and browser_open loaded it again, empty."""
    driver = FakeDriver({}, url="https://shop.test/apply")
    browser = native_browser(driver)
    browser.resume_note = "Reopened on https://shop.test/apply, its fields re-filled."

    lines = await open_page(browser, Navigate(action="navigate", url="https://shop.test/apply"))

    assert lines == [f"1. {ALREADY_ON_PAGE.format(url='https://shop.test/apply')}"]
    assert driver.acted == []


async def test_opening_the_same_page_again_and_again_stops_going_in_circles() -> None:
    """Regression: the real model called browser_open on the form four times in one run."""
    driver = FakeDriver({}, url="about:blank")
    driver.moves["navigate"] = "https://shop.test/apply"
    browser = native_browser(driver)
    opening = Navigate(action="navigate", url="https://shop.test/apply")

    said = [await open_page(browser, opening) for _ in range(PAGE_STATE_REVISITS + 1)]

    circling = GOING_IN_CIRCLES.format(page=browser.record.task, count=PAGE_STATE_REVISITS)
    assert said[PAGE_STATE_REVISITS - 1][-1] == circling
    assert said[-1] == [circling]
    assert len(driver.acted) == PAGE_STATE_REVISITS


async def test_the_same_action_that_changes_nothing_stops_going_in_circles() -> None:
    """Regression: the real model clicked Next five times on a form whose required city was empty."""
    next_button = element("Next", tag="button", input_type="submit")
    driver = FakeDriver({1: next_button}, url="https://shop.test/apply")
    browser = native_browser(driver)

    said = [
        await run_steps(browser, [Click(action="click", index=1)])
        for _ in range(PAGE_STATE_REVISITS + 1)
    ]

    circling = GOING_IN_CIRCLES.format(page=browser.record.task, count=PAGE_STATE_REVISITS)
    assert said[PAGE_STATE_REVISITS - 1][-1] == circling
    assert said[-1] == [circling]
    assert len(driver.acted) == PAGE_STATE_REVISITS


async def test_a_step_held_by_the_page_s_validation_names_the_field_that_holds_it() -> None:
    next_button = element("Next", tag="button", input_type="submit")
    driver = FakeDriver({1: next_button}, url="https://shop.test/apply")
    driver.blocking = [
        BlockingField(label="City", missing=True, message="Please fill out this field."),
        BlockingField(label="Email", missing=False, message="Please include an '@'."),
    ]

    lines = await run_steps(native_browser(driver), [Click(action="click", index=1)])

    assert lines[-1] == PAGE_HELD.format(
        fields="required field City is empty; Email: Please include an '@'."
    )


async def test_a_step_that_moves_on_names_no_field() -> None:
    next_button = element("Next", tag="button", input_type="submit")
    driver = FakeDriver({1: next_button}, url="https://shop.test/apply")
    driver.moves["click"] = "https://shop.test/apply/2"
    driver.blocking = [BlockingField(label="City", missing=True, message="")]

    lines = await run_steps(native_browser(driver), [Click(action="click", index=1)])

    assert not any("did not move" in line for line in lines)
