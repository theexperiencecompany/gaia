from __future__ import annotations

import pytest

from app.browser_host.elements import FormField, PageElement, PageForm
from app.browser_host.irreversible import (
    Gesture,
    final_kind,
    plainly_harmless,
    signs_in,
)
from app.constants.browser import IrreversibleKind
from tests.browser_factories import element, form


def _link(label: str, method: str = "") -> PageElement:
    return element(label, tag="a", input_type="").model_copy(update={"method": method})


def _button(label: str, input_type: str = "", *, substantial: bool = False) -> PageElement:
    owner = form(substantial=True) if substantial else None
    return element(label, tag="button", input_type=input_type, form=owner)


def _checkbox(*texts: str, owner: PageForm | None = None) -> PageElement:
    return element(input_type="checkbox", form=owner).model_copy(update={"toggle_texts": texts})


_TERMS = "I agree to the Terms of Service"


def _consent_form(*, button: PageElement | None = None, substantial: bool = False) -> PageForm:
    """Return a form holding a terms box: a name field and the box, plus two more fields when substantial."""
    count = 3 if substantial else 1
    fields = (
        *(FormField(type="text", autocomplete="") for _ in range(count)),
        FormField(type="checkbox", autocomplete=""),
    )
    return PageForm(fields=fields, frames=0, default_button=button, toggle_texts=(_TERMS, _TERMS))


def _consent_submit(label: str, *, substantial: bool = False) -> PageElement:
    return element(
        label, tag="button", input_type="submit", form=_consent_form(substantial=substantial)
    )


def _editable(label: str) -> PageElement:
    return element(label, tag="div", input_type="").model_copy(update={"editable": True})


def _click(target: PageElement) -> IrreversibleKind | None:
    return final_kind(target, Gesture.CLICK)


def _enter(target: PageElement) -> IrreversibleKind | None:
    return final_kind(target, Gesture.ENTER)


@pytest.mark.parametrize("label", ["Next", "Continue", "Continue to payment", "Sign in", "Search"])
def test_moving_on_or_signing_in_is_never_final(label: str) -> None:
    assert _click(_button(label, "submit", substantial=True)) is None


def test_a_short_form_s_unlabelled_button_is_not_final() -> None:
    assert (
        _click(element("Lookup", tag="button", input_type="", form=form(substantial=False))) is None
    )


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Submit application", IrreversibleKind.SUBMIT),
        ("Pay $20", IrreversibleKind.PAY),
        ("Place order", IrreversibleKind.PAY),
        ("Add funds", IrreversibleKind.PAY),
        ("Top up", IrreversibleKind.PAY),
        ("Send", IrreversibleKind.SEND),
        ("Cancel subscription", IrreversibleKind.DELETE),
        ("Delete account", IrreversibleKind.DELETE),
        ("I agree to the Terms", IrreversibleKind.AGREE),
    ],
)
def test_a_final_label_is_its_kind(label: str, kind: IrreversibleKind) -> None:
    assert _click(_button(label)) is kind


def test_cancel_alone_is_not_final() -> None:
    assert _click(_button("Cancel")) is None


@pytest.mark.parametrize("input_type", ["", "submit"])
def test_a_neutral_submit_button_in_a_long_form_is_a_submit(input_type: str) -> None:
    assert _click(_button("Done", input_type, substantial=True)) is IrreversibleKind.SUBMIT


def test_a_plain_button_in_a_long_form_is_not_a_submit() -> None:
    assert _click(_button("Done", "button", substantial=True)) is None


def test_a_submit_input_in_a_long_form_is_a_submit() -> None:
    submit = element("Done", input_type="submit", form=form(substantial=True))
    assert _click(submit) is IrreversibleKind.SUBMIT


def test_a_text_input_in_a_long_form_is_not_a_submit() -> None:
    field = element("Done", input_type="text", form=form(substantial=True))
    assert _click(field) is None


def test_a_link_reads_its_label_and_a_plain_one_is_not_final() -> None:
    assert _click(_link("Delete account")) is IrreversibleKind.DELETE
    assert _click(_link("About us")) is None


@pytest.mark.parametrize("text", ["I agree to the Terms of Service", "Accept the privacy policy"])
def test_a_standalone_consent_box_is_agree(text: str) -> None:
    assert _click(_checkbox(text)) is IrreversibleKind.AGREE


def test_a_consent_switch_is_agree() -> None:
    switch = element(tag="div", input_type="").model_copy(
        update={"role": "switch", "toggle_texts": ("Accept terms and conditions",)}
    )
    assert _click(switch) is IrreversibleKind.AGREE


@pytest.mark.parametrize("substantial", [False, True])
def test_a_consent_box_in_a_form_with_a_submit_waits_for_that_submit(substantial: bool) -> None:
    owner = _consent_form(button=_consent_submit("Sign up"), substantial=substantial)
    assert _click(_checkbox(_TERMS, owner=owner)) is None
    assert final_kind(_checkbox(_TERMS, owner=owner), _CLICK) is None


def test_a_consent_box_in_a_form_with_no_submit_is_its_own_agree() -> None:
    assert _click(_checkbox(_TERMS, owner=_consent_form())) is IrreversibleKind.AGREE


@pytest.mark.parametrize("label", ["Done", "Go", "Continue", "Next", "Sign in"])
def test_a_light_form_s_submit_carrying_a_consent_box_is_agree(label: str) -> None:
    assert _click(_consent_submit(label)) is IrreversibleKind.AGREE


@pytest.mark.parametrize(
    ("label", "substantial", "kind"),
    [
        ("Sign up", False, IrreversibleKind.SUBMIT),
        ("Pay $20", False, IrreversibleKind.PAY),
        ("Delete account", False, IrreversibleKind.DELETE),
        ("Done", True, IrreversibleKind.SUBMIT),
    ],
)
def test_a_consent_carrying_submit_keeps_the_stronger_kind_its_label_or_form_says(
    label: str, substantial: bool, kind: IrreversibleKind
) -> None:
    assert _click(_consent_submit(label, substantial=substantial)) is kind


def test_enter_in_a_light_form_carrying_a_consent_box_is_agree() -> None:
    field = element("Name", form=_consent_form(button=_consent_submit("Done")))
    assert _enter(field) is IrreversibleKind.AGREE


def test_a_plain_button_beside_a_consent_box_is_not_its_submit() -> None:
    owner = _consent_form()
    assert _click(element("Show terms", tag="button", input_type="button", form=owner)) is None


@pytest.mark.parametrize(
    "text", ["Remember me", "I agree to receive the newsletter", "Read the privacy policy"]
)
def test_a_box_that_is_not_consent_to_terms_is_not_final(text: str) -> None:
    assert _click(_checkbox(text)) is None


@pytest.mark.parametrize(
    ("words", "kind"),
    [
        ("Place order", IrreversibleKind.PAY),
        ("Delete account", IrreversibleKind.DELETE),
        ("Send me offers", None),
        ("Remote", None),
        ("", None),
    ],
)
def test_a_box_ticked_by_a_label_that_pays_or_deletes_asks_and_no_other_does(
    words: str, kind: IrreversibleKind | None
) -> None:
    box = _checkbox(words, owner=_consent_form(button=_button("Save")))

    assert _click(box.model_copy(update={"clicked_label": words})) is kind
    assert _click(box) is None


def test_a_light_form_whose_boxes_are_not_consent_is_judged_by_its_submit_alone() -> None:
    owner = PageForm(
        fields=(FormField(type="text", autocomplete=""),),
        frames=0,
        default_button=None,
        toggle_texts=("Remember me", "Read the privacy policy"),
    )
    assert _click(element("Done", tag="button", input_type="submit", form=owner)) is None


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Continue and pay", IrreversibleKind.PAY),
        ("Next: pay $20", IrreversibleKind.PAY),
        ("Upload & publish", IrreversibleKind.SEND),
        ("Continue and delete", IrreversibleKind.DELETE),
        ("Place your order", IrreversibleKind.PAY),
        ("Order now", IrreversibleKind.PAY),
        ("Checkout", IrreversibleKind.PAY),
        ("Start subscription", IrreversibleKind.PAY),
        ("Transfer", IrreversibleKind.PAY),
        ("Withdraw $50", IrreversibleKind.PAY),
        ("Buying now", IrreversibleKind.PAY),
        ("Cancel order", IrreversibleKind.DELETE),
    ],
)
def test_a_pay_send_or_delete_word_outranks_a_safe_prefix_and_matches_its_forms(
    label: str, kind: IrreversibleKind
) -> None:
    assert _click(_button(label)) is kind


@pytest.mark.parametrize(
    "label", ["Continue to payment", "Apply filters", "Search posts", "Next", "Payment methods"]
)
def test_a_noun_or_a_filter_behind_a_safe_prefix_stays_safe(label: str) -> None:
    assert _click(_button(label)) is None


@pytest.mark.regression
@pytest.mark.parametrize("label", ["New request", "+ New feature request", "New post", "New reply"])
def test_a_button_that_names_a_new_thing_only_opens_its_form(label: str) -> None:
    """Asked to file two requests, GAIA waited on an approval to open the form and never filed them."""
    assert _click(_button(label)) is None
    assert _click(_link(label)) is None


@pytest.mark.parametrize(
    ("target", "kind"),
    [
        (_button("New request", "submit", substantial=True), IrreversibleKind.SUBMIT),
        (_button("Request a new card"), IrreversibleKind.SUBMIT),
        (_button("Post new reply"), IrreversibleKind.SEND),
        (_button("NEW Subscribe"), IrreversibleKind.PAY),
        (_button("New: delete account"), IrreversibleKind.DELETE),
        (_button("New: delete post"), IrreversibleKind.DELETE),
        (_button("New submit request"), IrreversibleKind.SUBMIT),
        (_link("New request", "post"), IrreversibleKind.SUBMIT),
        (
            element("New request", tag="button", input_type="submit", form=form(substantial=False)),
            IrreversibleKind.SUBMIT,
        ),
    ],
)
def test_new_excuses_no_label_that_commits(target: PageElement, kind: IrreversibleKind) -> None:
    assert _click(target) is kind


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Book now", IrreversibleKind.SUBMIT),
        ("Confirm", IrreversibleKind.SUBMIT),
        ("Accept terms", IrreversibleKind.AGREE),
    ],
)
def test_a_link_is_gated_for_every_kind(label: str, kind: IrreversibleKind) -> None:
    assert _click(_link(label)) is kind


@pytest.mark.parametrize("method", ["post", "delete"])
def test_a_link_that_posts_is_a_submit_unless_its_label_moves_on(method: str) -> None:
    assert _click(_link("Yes", method)) is IrreversibleKind.SUBMIT
    assert _click(_link("Log out", method)) is None


def test_clicking_into_a_field_commits_nothing_whatever_it_is_called() -> None:
    assert _click(element("Send to", form=form(substantial=True))) is None
    assert _click(_editable("Message")) is None


@pytest.mark.parametrize(
    "field",
    [
        FormField(type="text", autocomplete="cc-number"),
        FormField(type="email", autocomplete=""),
        FormField(type="textarea", autocomplete=""),
    ],
)
def test_one_weighty_or_card_field_makes_a_short_form_substantial(field: FormField) -> None:
    owner = PageForm(fields=(field,), frames=0, default_button=None, toggle_texts=())
    assert (
        _click(element("Done", tag="button", input_type="", form=owner)) is IrreversibleKind.SUBMIT
    )


def test_a_short_checkout_with_a_card_frame_is_substantial() -> None:
    owner = PageForm(
        fields=(FormField(type="text", autocomplete=""),),
        frames=1,
        default_button=None,
        toggle_texts=(),
    )
    assert (
        _click(element("Done", tag="button", input_type="", form=owner)) is IrreversibleKind.SUBMIT
    )


def test_three_fields_beside_hidden_ones_and_buttons_are_still_a_light_form() -> None:
    fields = tuple(
        FormField(type=kind, autocomplete="")
        for kind in ("hidden", "submit", "button", "text", "text", "text")
    )
    owner = PageForm(fields=fields, frames=0, default_button=None, toggle_texts=())
    assert _click(element("Done", tag="button", input_type="", form=owner)) is None


class TestEnter:
    def test_a_field_in_a_form_presses_its_default_button(self) -> None:
        pay = element(
            "Place order", tag="button", input_type="submit", form=form(substantial=False)
        )
        field = element("Address", form=form(substantial=False, button=pay))
        assert _enter(field) is IrreversibleKind.PAY

    def test_a_search_field_whose_form_button_moves_on_is_not_final(self) -> None:
        go = element("Search", tag="button", input_type="submit", form=form(substantial=True))
        assert _enter(element("Query", form=form(substantial=True, button=go))) is None

    @pytest.mark.parametrize(
        "field",
        [
            element("Email", input_type="email"),
            element("Message", tag="textarea", input_type="", form=form(substantial=False)),
            element("Note", form=form(substantial=True)),
            _editable("Write a message"),
            element("", tag="iframe", input_type=""),
        ],
    )
    def test_a_field_whose_page_script_handles_enter_is_a_submit(self, field: PageElement) -> None:
        assert _enter(field) is IrreversibleKind.SUBMIT

    @pytest.mark.parametrize("owner", [None, form(substantial=False)])
    def test_enter_in_a_one_line_field_with_no_button_is_left_to_the_judge(
        self, owner: PageForm | None
    ) -> None:
        """Regression: a job site's "Enter location" search box asked the user for approval."""
        field = element("Enter location", form=owner)

        assert _enter(field) is None
        assert not plainly_harmless(field, Gesture.ENTER)

    @pytest.mark.parametrize(
        ("label", "kind"),
        [
            ("Post a comment", IrreversibleKind.SEND),
            ("Confirm code", IrreversibleKind.SUBMIT),
            ("Comment", IrreversibleKind.SUBMIT),
            ("Type a message...", IrreversibleKind.SUBMIT),
        ],
    )
    def test_a_one_line_field_labelled_with_a_kind_is_that_kind(
        self, label: str, kind: IrreversibleKind
    ) -> None:
        assert _enter(element(label)) is kind

    def test_such_a_field_labelled_with_a_kind_is_that_kind(self) -> None:
        assert _enter(element("Reply", tag="textarea", input_type="")) is IrreversibleKind.SEND

    @pytest.mark.parametrize("label", ["Search", "Search flights", "Filter results"])
    def test_such_a_field_labelled_as_a_search_is_not_final(self, label: str) -> None:
        assert _enter(element(label)) is None

    def test_a_focused_control_presses_itself(self) -> None:
        assert _enter(element("Pay now", tag="button", input_type="button")) is IrreversibleKind.PAY
        assert _enter(element("Confirm", tag="a", input_type="")) is IrreversibleKind.SUBMIT
        assert (
            _enter(element("Next", tag="div", input_type="").model_copy(update={"role": "button"}))
            is None
        )


_ENTER, _CLICK = Gesture.ENTER, Gesture.CLICK


def test_the_first_gesture_that_commits_names_the_kind() -> None:
    pay = element("Place order", tag="button", input_type="button")
    assert final_kind(pay, Gesture.ENTER, Gesture.CLICK) is IrreversibleKind.PAY
    assert final_kind(element("Name"), Gesture.CLICK) is None
    assert final_kind(pay) is None


_SIGN_IN_WORDS = (
    "Login",
    "Log in",
    "Log In to Your Account",
    "Sign in",
    "Sign on",
    "Continue with Google",
    "Continue with Apple",
    "Next",
    "Verify",
    "Verify code",
)


def _sign_in_form(button: PageElement | None = None) -> PageForm:
    """Return a sign-in form heavy enough to be substantial: email, password, a code, a remember-me box."""
    fields = (
        FormField(type="email", autocomplete="username"),
        FormField(type="password", autocomplete="current-password"),
        FormField(type="text", autocomplete="one-time-code"),
        FormField(type="checkbox", autocomplete=""),
    )
    return PageForm(fields=fields, frames=0, default_button=button, toggle_texts=())


@pytest.mark.parametrize("label", _SIGN_IN_WORDS)
def test_signing_in_is_never_final_even_on_a_substantial_form(label: str) -> None:
    sign_in = element(label, tag="button", input_type="submit", form=_sign_in_form())
    assert _click(sign_in) is None


@pytest.mark.parametrize("label", _SIGN_IN_WORDS)
def test_enter_in_a_password_field_signs_in_and_is_never_final(label: str) -> None:
    button = element(label, tag="button", input_type="submit", form=_sign_in_form())
    password = element("Password", input_type="password", form=_sign_in_form(button))
    assert _enter(password) is None


@pytest.mark.parametrize(
    ("fields", "signs_in_form"),
    [
        ((FormField(type="password", autocomplete=""),), True),
        ((FormField(type="text", autocomplete="one-time-code"),), True),
        ((FormField(type="text", autocomplete="current-password"),), True),
        ((FormField(type="text", autocomplete="name"),), False),
        ((), False),
    ],
)
def test_a_form_signs_in_by_a_password_field_or_by_a_sign_in_autocomplete(
    fields: tuple[FormField, ...], signs_in_form: bool
) -> None:
    owner = PageForm(fields=fields, frames=0, default_button=None, toggle_texts=())
    assert signs_in(owner) is signs_in_form


def test_a_form_that_is_not_there_does_not_sign_in() -> None:
    assert signs_in(None) is False


def test_a_verify_button_that_confirms_is_safe_only_on_a_sign_in_form() -> None:
    on_sign_in = element(
        "Verify and confirm", tag="button", input_type="submit", form=_sign_in_form()
    )
    off_sign_in = element(
        "Verify and confirm", tag="button", input_type="submit", form=form(substantial=True)
    )

    assert _click(on_sign_in) is None
    assert _click(off_sign_in) is IrreversibleKind.SUBMIT


def test_enter_in_a_sign_in_forms_field_labelled_verify_is_safe_without_a_default_button() -> None:
    code = element("Verify and confirm", form=_sign_in_form())
    plain = element("Verify and confirm", form=form(substantial=True))

    assert _enter(code) is None
    assert _enter(plain) is IrreversibleKind.SUBMIT


def test_verify_off_a_sign_in_form_is_still_judged_by_its_words() -> None:
    assert _click(_button("Verify and submit", substantial=True)) is IrreversibleKind.SUBMIT


@pytest.mark.parametrize("label", ["Continue and agree to the terms", "Next: accept terms"])
def test_a_consent_label_behind_a_safe_prefix_is_agree(label: str) -> None:
    assert _click(_button(label)) is IrreversibleKind.AGREE


@pytest.mark.parametrize(
    "target",
    [
        pytest.param(_link("Acheter").model_copy(update={"href": "https://a.test/b"}), id="link"),
        pytest.param(_button("詳細", "button").model_copy(update={"opens": True}), id="menu"),
        pytest.param(_button("Avis", "button").model_copy(update={"role": "tab"}), id="tab"),
        pytest.param(element("Nom"), id="field"),
        pytest.param(_checkbox("Cadeau"), id="checkbox"),
        pytest.param(element("", tag="body", input_type=""), id="blank page"),
    ],
)
def test_what_an_element_is_clears_its_press_in_any_language(target: PageElement) -> None:
    assert plainly_harmless(target, _CLICK)


@pytest.mark.parametrize(
    "label", ["Next", "Cancel", "Search", "Suivant", "Acheter", "Place bid", ""]
)
def test_no_word_ever_clears_a_button(label: str) -> None:
    assert not plainly_harmless(_button(label, "button"), _CLICK)
    assert not plainly_harmless(_link(label), _CLICK)


def test_a_link_that_sends_is_not_cleared_by_its_address() -> None:
    sends = _link("Retirer", "delete").model_copy(update={"href": "https://a.test/items/4"})

    assert not plainly_harmless(sends, _CLICK)


@pytest.mark.parametrize(
    ("types", "cleared"),
    [(("search", "hidden"), True), (("search", "email"), False), (("text",), False), ((), False)],
)
def test_a_form_s_button_is_cleared_only_when_all_it_takes_is_a_search(
    types: tuple[str, ...], cleared: bool
) -> None:
    fields = tuple(FormField(type=kind, autocomplete="") for kind in types)
    owner = PageForm(fields=fields, frames=0, default_button=None, toggle_texts=())
    button = element("Rechercher", tag="button", input_type="submit", form=owner)

    assert plainly_harmless(button, _CLICK) is cleared


def test_enter_is_cleared_in_a_search_field_alone() -> None:
    assert plainly_harmless(element("Chercher", input_type="search"), Gesture.ENTER)
    assert not plainly_harmless(element("Montant"), Gesture.ENTER)


def test_a_search_form_holding_an_unreadable_frame_is_not_only_a_search() -> None:
    search = (FormField(type="search", autocomplete=""),)
    owner = PageForm(fields=search, frames=1, default_button=None, toggle_texts=())
    button = element("Rechercher", tag="button", input_type="submit", form=owner)

    assert not plainly_harmless(button, _CLICK)
    assert not plainly_harmless(button.model_copy(update={"form": None}), _CLICK)


def test_enter_on_a_focused_link_is_as_harmless_as_clicking_it() -> None:
    link = _link("Acheter").model_copy(update={"href": "https://a.test/b"})

    assert plainly_harmless(link, Gesture.ENTER)
