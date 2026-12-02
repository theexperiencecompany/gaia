"""Captions a user reads on a browser step: the action's real target, never a bare verb."""

import pytest

from app.schemas.browser import BrowserAction
from app.services.browser.captions import burst_caption, caption_from_action_list, describe_action


@pytest.mark.parametrize(
    ("url", "caption"),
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
    url: str | None, caption: str
) -> None:
    assert describe_action("navigate", {"url": url}) == caption


@pytest.mark.parametrize(
    ("text", "target", "caption"),
    [
        ("blue shoes", "Search", 'Typing "blue shoes" into "Search"'),
        ("blue shoes", None, 'Typing "blue shoes"'),
        (None, "Search", 'Typing into "Search"'),
        ("   ", "Search", 'Typing into "Search"'),
        (None, None, "Typing"),
    ],
)
def test_typing_names_what_is_typed_and_where_whichever_of_them_is_known(
    text: str | None, target: str | None, caption: str
) -> None:
    assert describe_action("input", {"text": text}, target) == caption


def test_typing_collapses_multiline_text_and_target_onto_one_line() -> None:
    caption = describe_action("input", {"text": "line one\n  line two"}, "Message\nbox")

    assert caption == 'Typing "line one line two" into "Message box"'


def test_an_action_with_a_fixed_verb_uses_its_caption() -> None:
    assert describe_action("scroll", {"down": True}) == "Scrolling"
    assert describe_action("extract", {}) == "Checking the page"


@pytest.mark.parametrize(
    "internal",
    ["evaluate", "write_file", "replace_file", "read_file", "save_as_pdf", "screenshot", "new_one"],
)
def test_an_internal_or_unknown_action_is_never_named_to_the_user(internal: str) -> None:
    assert describe_action(internal, {"code": "document.title"}) == "Checking the page"


@pytest.mark.parametrize("target", ["Next", "next page"])
def test_clicking_next_reads_as_moving_on(target: str) -> None:
    assert describe_action("click", {}, target) == "Moving to the next page"


def _act(name: str, target: str | None = None, **inputs: object) -> BrowserAction:
    return BrowserAction(name=name, inputs=inputs, target=target)


def test_a_step_filling_several_fields_names_them_once_without_their_values() -> None:
    caption = caption_from_action_list(
        [
            _act("input", "Name", text="Aryan"),
            _act("input", "Email", text="a@x.test"),
            _act("input", "Role", text="Founder"),
        ]
    )

    assert caption == "Filling Name, Email and Role"


@pytest.mark.parametrize(
    ("target", "caption"), [("Search", "Filling Search"), (None, "Filling a field")]
)
def test_a_step_filling_one_field_names_it_without_its_value(
    target: str | None, caption: str
) -> None:
    assert caption_from_action_list([_act("input", target, text="blue shoes")]) == caption


def test_a_finishing_step_never_carries_the_agents_own_note() -> None:
    assert caption_from_action_list([_act("done", text="Task complete - report to user")]) == (
        "Finished"
    )


def test_a_burst_names_the_fields_it_filled_and_the_option_it_chose() -> None:
    caption = burst_caption(
        [
            _act("input", "Name", text="Aryan"),
            _act("input", "Email", text="a@x.test"),
            _act("select_dropdown", text="AI / ML"),
            _act("click", "Next"),
        ]
    )

    assert caption == 'Filled Name and Email, chose "AI / ML", moved to the next page'
