import pytest

from app.services.browser.native.driver import page_element
from app.services.browser.native.irreversible import (
    IrreversibleKind,
    classify_click,
    classify_label,
)
from tests.unit.services.browser.native.conftest import button, fields, form, node, text


@pytest.mark.parametrize("label", ["Next", "Continue"])
def test_step_navigation_submit_buttons_are_safe(label: str) -> None:
    target = form(button(label, {"type": "submit"}), fields(6))
    assert classify_click(page_element(target)) is None


def test_search_form_with_one_field_is_safe() -> None:
    target = form(button("Lookup"), fields(1))
    assert classify_click(page_element(target)) is None


def test_submit_application_is_submit() -> None:
    assert classify_click(page_element(button("Submit application"))) is IrreversibleKind.SUBMIT


def test_unlabelled_default_button_in_large_form_is_submit() -> None:
    target = form(button("Done"), fields(6))
    assert classify_click(page_element(target)) is IrreversibleKind.SUBMIT


def test_default_button_with_textarea_is_submit() -> None:
    target = form(button("Done"), [node("textarea")])
    assert classify_click(page_element(target)) is IrreversibleKind.SUBMIT


def test_non_submit_button_in_large_form_is_safe() -> None:
    target = form(button("Done", {"type": "button"}), fields(6))
    assert classify_click(page_element(target)) is None


def test_submit_input_uses_value_as_label() -> None:
    target = node("input", {"type": "submit", "value": "Place order"})
    assert classify_click(page_element(target)) is IrreversibleKind.PAY


def test_pay_amount_is_pay() -> None:
    assert classify_click(page_element(button("Pay $20"))) is IrreversibleKind.PAY


def test_place_order_is_pay() -> None:
    assert classify_click(page_element(button("Place order"))) is IrreversibleKind.PAY


def test_delete_account_link_is_delete() -> None:
    link = node("a", {"href": "/delete"}, [text("Delete account")])
    assert classify_click(page_element(link)) is IrreversibleKind.DELETE


def test_ordinary_link_is_safe() -> None:
    assert classify_click(page_element(node("a", None, [text("About us")]))) is None


def test_link_with_submit_vocabulary_is_safe() -> None:
    assert classify_click(page_element(node("a", None, [text("Book a demo")]))) is None


def test_sign_in_in_login_form_is_safe() -> None:
    target = form(button("Sign in", {"type": "submit"}), fields(4))
    assert classify_click(page_element(target)) is None


def test_send_is_send() -> None:
    assert classify_click(page_element(button("Send"))) is IrreversibleKind.SEND


def test_cancel_subscription_is_delete_not_safe_cancel() -> None:
    assert classify_click(page_element(button("Cancel subscription"))) is IrreversibleKind.DELETE


def test_bare_cancel_is_safe() -> None:
    assert classify_click(page_element(button("Cancel"))) is None


def test_ax_name_wins_over_visibletext() -> None:
    target = node("button", None, [text("Go")], ax_name="Delete project")
    assert classify_click(page_element(target)) is IrreversibleKind.DELETE


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Apply filters", None),
        ("Apply now", IrreversibleKind.SUBMIT),
        ("Buy now", IrreversibleKind.PAY),
        ("Continue", None),
        ("", None),
    ],
)
def test_classify_label(label: str, expected: IrreversibleKind | None) -> None:
    assert classify_label(label) is expected


def test_terms_checkbox_wrapped_in_label_is_agree() -> None:
    box = node("input", {"type": "checkbox"})
    node("label", None, [box, text("I agree to the Terms of Service")])
    assert classify_click(page_element(box)) is IrreversibleKind.AGREE


def test_terms_checkbox_labelled_by_for_sibling_is_agree() -> None:
    box = node("input", {"type": "checkbox", "id": "tos"})
    other = node("label", {"for": "newsletter"}, [text("Remember me")])
    label = node("label", {"for": "tos"}, [text("Accept the privacy policy")])
    node("div", None, [box, other, label])
    assert classify_click(page_element(box)) is IrreversibleKind.AGREE


def test_other_checkbox_label_is_not_attributed_by_for_mismatch() -> None:
    box = node("input", {"type": "checkbox", "id": "remember"})
    label = node("label", {"for": "tos"}, [text("I agree to the Terms")])
    node("div", None, [box, label])
    assert classify_click(page_element(box)) is None


def test_remember_me_checkbox_is_safe() -> None:
    box = node("input", {"type": "checkbox"})
    node("label", None, [box, text("Remember me")])
    assert classify_click(page_element(box)) is None


def test_a_consent_box_in_a_form_to_submit_waits_for_that_submit() -> None:
    box = node("input", {"type": "checkbox"})
    label = node("label", None, [box, text("I agree to the Terms of Service")])
    node("form", None, [node("textarea"), label, button("Submit application")])
    assert classify_click(page_element(box)) is None


def test_switch_role_with_aria_label_is_agree() -> None:
    switch = node("div", {"role": "switch", "aria-label": "Accept terms and conditions"})
    assert classify_click(page_element(switch)) is IrreversibleKind.AGREE


def test_an_agree_button_is_agree() -> None:
    assert classify_click(page_element(button("I agree to the Terms"))) is IrreversibleKind.AGREE


def test_a_submit_input_in_a_long_form_is_a_submit() -> None:
    submit = form(node("input", {"type": "submit", "value": "Done"}), fields(6))
    assert classify_click(page_element(submit)) is IrreversibleKind.SUBMIT


def test_a_text_input_in_a_long_form_is_not_a_submit() -> None:
    field = form(node("input", {"type": "text", "aria-label": "Done"}), fields(6))
    assert classify_click(page_element(field)) is None


def test_an_explicit_submit_button_in_a_long_form_is_a_submit() -> None:
    target = form(button("Done", {"type": "submit"}), fields(6))
    assert classify_click(page_element(target)) is IrreversibleKind.SUBMIT


@pytest.mark.parametrize("phrase", ["I agree to receive the newsletter", "Read the privacy policy"])
def test_a_box_that_names_only_consent_or_only_terms_is_not_agree(phrase: str) -> None:
    box = node("input", {"type": "checkbox"})
    node("label", None, [box, text(phrase)])
    assert classify_click(page_element(box)) is None
