from pydantic import TypeAdapter, ValidationError
import pytest

from app.schemas.browser import BrowserAction
from app.services.browser.native.steps import (
    BrowserStep,
    Tense,
    caption,
    guessed_value,
    step_index,
)

_STEP: TypeAdapter[BrowserStep] = TypeAdapter(BrowserStep)


def _step(**fields: object) -> BrowserStep:
    return _STEP.validate_python(fields)


@pytest.mark.parametrize(
    ("fields", "action", "params"),
    [
        ({"action": "click", "index": 3}, "click", {"index": 3}),
        (
            {"action": "type", "index": 2, "text": "Ada"},
            "input",
            {"index": 2, "text": "Ada", "clear": True},
        ),
        (
            {"action": "select", "index": 4, "option": "Blue", "guessed": True},
            "select_dropdown",
            {"index": 4, "text": "Blue"},
        ),
        ({"action": "list_options", "index": 4}, "dropdown_options", {"index": 4}),
        ({"action": "press", "keys": "Enter"}, "send_keys", {"keys": "Enter"}),
        ({"action": "scroll"}, "scroll", {"down": True, "pages": 1.0, "index": None}),
        ({"action": "go_back"}, "go_back", {}),
        (
            {"action": "navigate", "url": "https://a.test"},
            "navigate",
            {"url": "https://a.test", "new_tab": False},
        ),
        ({"action": "switch_tab", "tab_id": "AB12"}, "switch", {"tab_id": "AB12"}),
        ({"action": "close_tab", "tab_id": "AB12"}, "close", {"tab_id": "AB12"}),
        ({"action": "wait"}, "wait", {"seconds": 2}),
    ],
)
def test_each_step_runs_as_its_browser_use_action_with_only_that_actions_params(
    fields: dict[str, object], action: str, params: dict[str, object]
) -> None:
    step = _step(**fields)
    assert step.browser_use == action
    assert step.browser_use_params() == params


@pytest.mark.parametrize("seconds", [0, 11])
def test_a_wait_outside_one_to_ten_seconds_is_refused(seconds: int) -> None:
    with pytest.raises(ValidationError):
        _step(action="wait", seconds=seconds)


@pytest.mark.parametrize("seconds", [1, 10])
def test_a_wait_at_either_bound_is_taken(seconds: int) -> None:
    assert _step(action="wait", seconds=seconds).browser_use_params() == {"seconds": seconds}


@pytest.mark.parametrize(
    ("fields", "index"),
    [
        ({"action": "click", "index": 3}, 3),
        ({"action": "type", "index": 5, "text": "x"}, 5),
        ({"action": "scroll", "index": 7}, None),
        ({"action": "press", "keys": "Tab"}, None),
    ],
)
def test_step_index_is_the_element_an_element_step_acts_on(
    fields: dict[str, object], index: int | None
) -> None:
    assert step_index(_step(**fields)) == index


@pytest.mark.parametrize(
    ("fields", "guess"),
    [
        ({"action": "type", "index": 1, "text": "Ada", "guessed": True}, "Ada"),
        ({"action": "type", "index": 1, "text": "Ada"}, None),
        ({"action": "select", "index": 1, "option": "Blue", "guessed": True}, "Blue"),
        ({"action": "select", "index": 1, "option": "Blue"}, None),
        ({"action": "click", "index": 1}, None),
    ],
)
def test_guessed_value_is_the_value_only_when_the_executor_marked_it(
    fields: dict[str, object], guess: str | None
) -> None:
    assert guessed_value(_step(**fields)) == guess


# --- captions: what each step did, in plain words, never what was typed ---------------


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


@pytest.mark.parametrize("target", ["Next", "next page"])
def test_clicking_next_reads_as_moving_on(target: str) -> None:
    assert _now(_act("click", target)) == "Moving to the next page"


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
