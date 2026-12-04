"""Captions a user reads on a browser step: what each action did, in plain words, never what was typed."""

import pytest

from app.schemas.browser import BrowserAction
from app.services.browser.captions import Tense, caption


def _act(name: str, target: str | None = None, **inputs: object) -> BrowserAction:
    return BrowserAction(name=name, inputs=inputs, target=target)


def _now(*actions: BrowserAction) -> str:
    return caption(list(actions), Tense.PRESENT)


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("https://www.amazon.com/dp/B0", "Opening amazon.com"),
        ("https://news.ycombinator.com/item?id=1", "Opening news.ycombinator.com"),
        (None, "Opening the page"),
        ("", "Opening the page"),
        # A relative or schemeless URL carries no host to name.
        ("/checkout", "Opening the page"),
    ],
)
def test_opening_a_page_names_its_host_or_falls_back_to_the_page(
    url: str | None, shown: str
) -> None:
    assert _now(_act("navigate", url=url)) == shown


def test_a_step_filling_several_fields_names_them_once_without_their_values() -> None:
    shown = _now(
        _act("input", "Name", text="Aryan"),
        _act("input", "Phone", text="+91 98200 12345"),
        _act("input", "Role", text="Founder"),
    )

    assert shown == "Filling Name, Phone and Role"
    assert "98200" not in shown


@pytest.mark.parametrize(
    ("target", "shown"), [("Search", "Filling Search"), (None, "Filling a field")]
)
def test_a_step_filling_one_field_names_it_without_its_value(
    target: str | None, shown: str
) -> None:
    assert _now(_act("input", target, text="blue shoes")) == shown


def test_a_long_form_names_the_first_fields_and_counts_the_rest() -> None:
    fields = [_act("input", label, text="x") for label in ("A", "B", "C", "D", "E")]

    assert _now(*fields) == "Filling A, B, C and 2 more"


def test_a_field_label_spread_over_lines_reads_as_one_line() -> None:
    assert _now(_act("input", "Message\n  box", text="hi")) == "Filling Message box"


@pytest.mark.parametrize(
    "internal",
    ["evaluate", "write_file", "replace_file", "read_file", "save_as_pdf", "extract", "new_one"],
)
def test_an_internal_or_unknown_action_is_never_named_to_the_user(internal: str) -> None:
    assert _now(_act(internal, code="document.title")) == "Checking the page"


@pytest.mark.parametrize("target", ["Next", "next page"])
def test_clicking_next_reads_as_moving_on(target: str) -> None:
    assert _now(_act("click", target)) == "Moving to the next page"


def test_a_click_with_no_element_names_the_point_it_hit() -> None:
    assert _now(_act("click", coordinate_x=10, coordinate_y=20)) == "Clicking at 10, 20"


def test_a_finishing_step_never_carries_the_agents_own_note() -> None:
    assert _now(_act("done", text="Task complete - report to user")) == "Finished"


def test_a_step_of_several_kinds_reads_as_one_sentence_in_the_order_they_ran() -> None:
    shown = _now(_act("click", "Menu"), _act("navigate", url="https://x.test"))

    assert shown == 'Clicking "Menu", opening x.test'


def test_a_burst_reads_in_the_past_naming_fields_options_and_the_move_on() -> None:
    shown = caption(
        [
            _act("input", "Name", text="Aryan"),
            _act("input", "Email", text="a@x.test"),
            _act("select_dropdown", text="AI / ML"),
            _act("click", "Next"),
        ],
        Tense.PAST,
    )

    assert shown == 'Filled Name and Email, chose "AI / ML", moved to the next page'


def test_a_step_with_no_actions_has_no_caption() -> None:
    assert _now() == ""


def test_unnamed_fields_are_counted() -> None:
    assert _now(_act("input", text="a"), _act("input", text="b")) == "Filling 2 fields"


@pytest.mark.parametrize(
    ("options", "tense", "shown"),
    [
        (["AI / ML"], Tense.PRESENT, 'Choosing "AI / ML"'),
        ([None], Tense.PRESENT, "Choosing an option"),
        # A blank option text names nothing, so it is counted like a missing one.
        (["  ", None], Tense.PRESENT, "Choosing 2 options"),
        ([None, None], Tense.PAST, "Chose 2 options"),
    ],
)
def test_choosing_names_the_options_or_counts_them(
    options: list[str | None], tense: Tense, shown: str
) -> None:
    assert caption([_act("select_dropdown", text=text) for text in options], tense) == shown


def test_a_click_with_only_half_a_point_names_no_point() -> None:
    assert _now(_act("click", coordinate_x=10)) == "Clicking"


@pytest.mark.parametrize(
    ("success", "shown"),
    [(True, "Finished"), (False, "Could not find a way forward on this page")],
)
def test_a_finishing_step_says_whether_it_got_there(success: bool, shown: str) -> None:
    assert _now(_act("done", success=success)) == shown


@pytest.mark.parametrize(
    ("name", "tense", "shown"),
    [("scroll", Tense.PRESENT, "Scrolling"), ("go_back", Tense.PAST, "Went back")],
)
def test_a_fixed_action_reads_its_own_phrase(name: str, tense: Tense, shown: str) -> None:
    assert caption([_act(name)], tense) == shown
