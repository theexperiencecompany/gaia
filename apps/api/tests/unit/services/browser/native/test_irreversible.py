from browser_use.dom.views import EnhancedAXNode, EnhancedDOMTreeNode, NodeType
import pytest

from app.services.browser.native.driver import page_element
from app.services.browser.native.irreversible import (
    IrreversibleKind,
    classify_click,
    classify_label,
)

_next_id = iter(range(1, 10_000))


def _node(
    tag: str,
    attrs: dict[str, str] | None = None,
    children: list[EnhancedDOMTreeNode] | None = None,
    ax_name: str | None = None,
) -> EnhancedDOMTreeNode:
    node_id = next(_next_id)
    node = EnhancedDOMTreeNode(
        node_id=node_id,
        backend_node_id=node_id,
        node_type=NodeType.ELEMENT_NODE,
        node_name=tag.upper(),
        node_value="",
        attributes=attrs or {},
        is_scrollable=None,
        is_visible=True,
        absolute_position=None,
        target_id="target",
        frame_id=None,
        session_id=None,
        content_document=None,
        shadow_root_type=None,
        shadow_roots=None,
        parent_node=None,
        children_nodes=children or [],
        ax_node=None
        if ax_name is None
        else EnhancedAXNode(
            ax_node_id=str(node_id),
            ignored=False,
            role=None,
            name=ax_name,
            description=None,
            properties=None,
            child_ids=None,
        ),
        snapshot_node=None,
    )
    for child in node.children_nodes or []:
        child.parent_node = node
    return node


def _text(value: str) -> EnhancedDOMTreeNode:
    node = _node("#text")
    node.node_type = NodeType.TEXT_NODE
    node.node_value = value
    return node


def _button(label: str, attrs: dict[str, str] | None = None) -> EnhancedDOMTreeNode:
    return _node("button", attrs, [_text(label)])


def _form(button: EnhancedDOMTreeNode, fields: list[EnhancedDOMTreeNode]) -> EnhancedDOMTreeNode:
    _node("form", None, [*fields, button])
    return button


def _fields(count: int) -> list[EnhancedDOMTreeNode]:
    return [_node("input", {"type": "text"}) for _ in range(count)]


@pytest.mark.parametrize("label", ["Next", "Continue"])
def test_step_navigation_submit_buttons_are_safe(label: str) -> None:
    button = _form(_button(label, {"type": "submit"}), _fields(6))
    assert classify_click(page_element(button)) is None


def test_search_form_with_one_field_is_safe() -> None:
    button = _form(_button("Lookup"), _fields(1))
    assert classify_click(page_element(button)) is None


def test_submit_application_is_submit() -> None:
    assert classify_click(page_element(_button("Submit application"))) is IrreversibleKind.SUBMIT


def test_unlabelled_default_button_in_large_form_is_submit() -> None:
    button = _form(_button("Done"), _fields(6))
    assert classify_click(page_element(button)) is IrreversibleKind.SUBMIT


def test_default_button_with_textarea_is_submit() -> None:
    button = _form(_button("Done"), [_node("textarea")])
    assert classify_click(page_element(button)) is IrreversibleKind.SUBMIT


def test_non_submit_button_in_large_form_is_safe() -> None:
    button = _form(_button("Done", {"type": "button"}), _fields(6))
    assert classify_click(page_element(button)) is None


def test_submit_input_uses_value_as_label() -> None:
    node = _node("input", {"type": "submit", "value": "Place order"})
    assert classify_click(page_element(node)) is IrreversibleKind.PAY


def test_pay_amount_is_pay() -> None:
    assert classify_click(page_element(_button("Pay $20"))) is IrreversibleKind.PAY


def test_place_order_is_pay() -> None:
    assert classify_click(page_element(_button("Place order"))) is IrreversibleKind.PAY


def test_delete_account_link_is_delete() -> None:
    link = _node("a", {"href": "/delete"}, [_text("Delete account")])
    assert classify_click(page_element(link)) is IrreversibleKind.DELETE


def test_ordinary_link_is_safe() -> None:
    assert classify_click(page_element(_node("a", None, [_text("About us")]))) is None


def test_link_with_submit_vocabulary_is_safe() -> None:
    assert classify_click(page_element(_node("a", None, [_text("Book a demo")]))) is None


def test_sign_in_in_login_form_is_safe() -> None:
    button = _form(_button("Sign in", {"type": "submit"}), _fields(4))
    assert classify_click(page_element(button)) is None


def test_send_is_send() -> None:
    assert classify_click(page_element(_button("Send"))) is IrreversibleKind.SEND


def test_cancel_subscription_is_delete_not_safe_cancel() -> None:
    assert classify_click(page_element(_button("Cancel subscription"))) is IrreversibleKind.DELETE


def test_bare_cancel_is_safe() -> None:
    assert classify_click(page_element(_button("Cancel"))) is None


def test_ax_name_wins_over_visible_text() -> None:
    node = _node("button", None, [_text("Go")], ax_name="Delete project")
    assert classify_click(page_element(node)) is IrreversibleKind.DELETE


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
    box = _node("input", {"type": "checkbox"})
    _node("label", None, [box, _text("I agree to the Terms of Service")])
    assert classify_click(page_element(box)) is IrreversibleKind.AGREE


def test_terms_checkbox_labelled_by_for_sibling_is_agree() -> None:
    box = _node("input", {"type": "checkbox", "id": "tos"})
    other = _node("label", {"for": "newsletter"}, [_text("Remember me")])
    label = _node("label", {"for": "tos"}, [_text("Accept the privacy policy")])
    _node("div", None, [box, other, label])
    assert classify_click(page_element(box)) is IrreversibleKind.AGREE


def test_other_checkbox_label_is_not_attributed_by_for_mismatch() -> None:
    box = _node("input", {"type": "checkbox", "id": "remember"})
    label = _node("label", {"for": "tos"}, [_text("I agree to the Terms")])
    _node("div", None, [box, label])
    assert classify_click(page_element(box)) is None


def test_remember_me_checkbox_is_safe() -> None:
    box = _node("input", {"type": "checkbox"})
    _node("label", None, [box, _text("Remember me")])
    assert classify_click(page_element(box)) is None


def test_a_consent_box_in_a_form_to_submit_waits_for_that_submit() -> None:
    box = _node("input", {"type": "checkbox"})
    label = _node("label", None, [box, _text("I agree to the Terms of Service")])
    _node("form", None, [_node("textarea"), label, _button("Submit application")])
    assert classify_click(page_element(box)) is None


def test_switch_role_with_aria_label_is_agree() -> None:
    switch = _node("div", {"role": "switch", "aria-label": "Accept terms and conditions"})
    assert classify_click(page_element(switch)) is IrreversibleKind.AGREE


def test_an_agree_button_is_agree() -> None:
    assert classify_click(page_element(_button("I agree to the Terms"))) is IrreversibleKind.AGREE


def test_a_submit_input_in_a_long_form_is_a_submit() -> None:
    submit = _form(_node("input", {"type": "submit", "value": "Done"}), _fields(6))
    assert classify_click(page_element(submit)) is IrreversibleKind.SUBMIT


def test_a_text_input_in_a_long_form_is_not_a_submit() -> None:
    field = _form(_node("input", {"type": "text", "aria-label": "Done"}), _fields(6))
    assert classify_click(page_element(field)) is None


def test_an_explicit_submit_button_in_a_long_form_is_a_submit() -> None:
    button = _form(_button("Done", {"type": "submit"}), _fields(6))
    assert classify_click(page_element(button)) is IrreversibleKind.SUBMIT


@pytest.mark.parametrize("text", ["I agree to receive the newsletter", "Read the privacy policy"])
def test_a_box_that_names_only_consent_or_only_terms_is_not_agree(text: str) -> None:
    box = _node("input", {"type": "checkbox"})
    _node("label", None, [box, _text(text)])
    assert classify_click(page_element(box)) is None
