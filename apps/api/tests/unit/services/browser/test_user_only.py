from __future__ import annotations

import pytest

from app.constants.browser import UserOnlyStep
from app.services.browser.elements import FormField, PageElement, PageForm
from app.services.browser.user_only import typed_by_gaia_only, user_only_step
from tests.unit.services.browser.conftest import element

_SIGN_IN = PageForm(
    fields=(FormField(type="text", autocomplete=""), FormField(type="password", autocomplete="")),
    frames=0,
    default_button=None,
    toggle_texts=(),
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
    "ordinary",
    [
        element("City"),
        element("City").model_copy(update={"ancestry": ("main", "address-row")}),
        _checkbox("Remember me"),
        element("Sign in", tag="button", input_type="submit", form=_SIGN_IN),
        element("Robotics club", tag="a", input_type=""),
    ],
)
def test_an_ordinary_click_is_the_executor_s(ordinary: PageElement) -> None:
    assert user_only_step(ordinary) is None


def test_a_password_field_takes_only_gaia_s_typing() -> None:
    assert (
        typed_by_gaia_only(element("Password", input_type="password", form=_SIGN_IN))
        is UserOnlyStep.PASSWORD_FIELD
    )


@pytest.mark.parametrize(
    "field",
    [
        element("Code").model_copy(update={"inputmode": "numeric"}),
        element("Verification code").model_copy(update={"max_length": 1}),
        element("Verification code").model_copy(update={"max_length": 6}),
        element("Verification code").model_copy(update={"max_length": 10}),
        element("").model_copy(update={"autocomplete": "one-time-code"}),
        element("Enter OTP").model_copy(update={"inputmode": "numeric"}),
    ],
)
def test_a_one_time_code_field_takes_only_gaia_s_typing(field: PageElement) -> None:
    assert typed_by_gaia_only(field) is UserOnlyStep.ONE_TIME_CODE


@pytest.mark.parametrize(
    "field",
    [
        element("Promo code"),
        element("Verification code").model_copy(update={"max_length": 11}),
        element("Username", form=_SIGN_IN),
        element("Email", input_type="email", form=_SIGN_IN),
        element("Message", tag="textarea", input_type=""),
    ],
)
def test_any_other_field_the_sandbox_may_type_into(field: PageElement) -> None:
    """A username or a sign-in form's other fields are ordinary: only the secret itself is GAIA's."""
    assert typed_by_gaia_only(field) is None
