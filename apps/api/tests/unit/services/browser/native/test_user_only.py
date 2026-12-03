from __future__ import annotations

import pytest

from app.constants.browser_native import (
    SECURITY_WARNING_UNNAMED,
    USER_ONLY_REFUSED,
    UserOnlyStep,
)
from app.services.browser.native.actions import run_steps
from app.services.browser.native.driver.page import FormField, PageElement, PageForm
from app.services.browser.native.steps import Click, Press, Type
from app.services.browser.native.user_only import user_only_step
from tests.unit.services.browser.native.conftest import FakeDriver, element, native_browser

_SIGN_IN = PageForm(
    fields=(FormField(type="text", autocomplete=""), FormField(type="password", autocomplete="")),
    frames=0,
    default_button=None,
)
_CERT_ERROR = "NET::ERR_CERT_AUTHORITY_INVALID"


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
    assert user_only_step(field, typed_guess=True) is UserOnlyStep.GUESSED_SIGN_IN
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
    assert user_only_step(ordinary, typed_guess=True) is None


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
