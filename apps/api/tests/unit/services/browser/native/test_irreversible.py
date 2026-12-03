from __future__ import annotations

import pytest

from app.services.browser.native.driver.page import PageElement
from app.services.browser.native.irreversible import IrreversibleKind, classify_click

_PLAIN: dict[str, str | bool | tuple[str, ...]] = {
    "input_type": "",
    "role": "",
    "toggle_texts": (),
    "in_form": False,
    "substantial_form": False,
}


def _element(tag: str, label: str = "", **fields: str | bool | tuple[str, ...]) -> PageElement:
    return PageElement.model_validate({**_PLAIN, "tag": tag, "label": label, **fields})


def _button(label: str, input_type: str = "", *, substantial: bool = False) -> PageElement:
    return _element(
        "button", label, input_type=input_type, in_form=substantial, substantial_form=substantial
    )


def _checkbox(*texts: str, substantial: bool = False) -> PageElement:
    return _element(
        "input",
        input_type="checkbox",
        toggle_texts=texts,
        in_form=substantial,
        substantial_form=substantial,
    )


@pytest.mark.parametrize("label", ["Next", "Continue", "Continue to payment", "Sign in", "Search"])
def test_moving_on_or_signing_in_is_never_final(label: str) -> None:
    assert classify_click(_button(label, "submit", substantial=True)) is None


def test_a_short_form_s_unlabelled_button_is_not_final() -> None:
    assert classify_click(_element("button", "Lookup", in_form=True)) is None


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Submit application", IrreversibleKind.SUBMIT),
        ("Pay $20", IrreversibleKind.PAY),
        ("Place order", IrreversibleKind.PAY),
        ("Send", IrreversibleKind.SEND),
        ("Cancel subscription", IrreversibleKind.DELETE),
        ("Delete account", IrreversibleKind.DELETE),
        ("I agree to the Terms", IrreversibleKind.AGREE),
    ],
)
def test_a_final_label_is_its_kind(label: str, kind: IrreversibleKind) -> None:
    assert classify_click(_button(label)) is kind


def test_cancel_alone_is_not_final() -> None:
    assert classify_click(_button("Cancel")) is None


@pytest.mark.parametrize("input_type", ["", "submit"])
def test_a_neutral_submit_button_in_a_long_form_is_a_submit(input_type: str) -> None:
    assert classify_click(_button("Done", input_type, substantial=True)) is IrreversibleKind.SUBMIT


def test_a_plain_button_in_a_long_form_is_not_a_submit() -> None:
    assert classify_click(_button("Done", "button", substantial=True)) is None


def test_a_submit_input_in_a_long_form_is_a_submit() -> None:
    submit = _element("input", "Done", input_type="submit", in_form=True, substantial_form=True)
    assert classify_click(submit) is IrreversibleKind.SUBMIT


def test_a_text_input_in_a_long_form_is_not_a_submit() -> None:
    field = _element("input", "Done", input_type="text", in_form=True, substantial_form=True)
    assert classify_click(field) is None


def test_a_link_is_final_only_for_pay_delete_or_send() -> None:
    assert classify_click(_element("a", "Delete account")) is IrreversibleKind.DELETE
    assert classify_click(_element("a", "Book a demo")) is None
    assert classify_click(_element("a", "About us")) is None


@pytest.mark.parametrize("text", ["I agree to the Terms of Service", "Accept the privacy policy"])
def test_a_standalone_consent_box_is_agree(text: str) -> None:
    assert classify_click(_checkbox(text)) is IrreversibleKind.AGREE


def test_a_consent_switch_is_agree() -> None:
    switch = _element("div", role="switch", toggle_texts=("Accept terms and conditions",))
    assert classify_click(switch) is IrreversibleKind.AGREE


def test_a_consent_box_in_a_form_to_submit_waits_for_that_submit() -> None:
    assert classify_click(_checkbox("I agree to the Terms of Service", substantial=True)) is None


@pytest.mark.parametrize(
    "text", ["Remember me", "I agree to receive the newsletter", "Read the privacy policy"]
)
def test_a_box_that_is_not_consent_to_terms_is_not_final(text: str) -> None:
    assert classify_click(_checkbox(text)) is None
