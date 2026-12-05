from typing import Literal

from pydantic import TypeAdapter, ValidationError
import pytest

from app.schemas.browser import BrowserAction
from app.services.browser.steps import (
    STEP_BY_KIND,
    BrowserStep,
    StepKind,
    Tense,
    caption,
    guessed_value,
    step_index,
)

_STEP: TypeAdapter[BrowserStep] = TypeAdapter(BrowserStep)


def _step(**fields: object) -> BrowserStep:
    return _STEP.validate_python(fields)


@pytest.mark.parametrize("seconds", [0, 11])
def test_a_wait_outside_one_to_ten_seconds_is_refused(seconds: int) -> None:
    with pytest.raises(ValidationError):
        _step(action="wait", seconds=seconds)


@pytest.mark.parametrize("seconds", [1, 10])
def test_a_wait_at_either_bound_is_taken(seconds: int) -> None:
    assert _step(action="wait", seconds=seconds).inputs() == {"seconds": seconds}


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
    "url", ["http://localhost:8765/form", "https://www.amazon.com/dp/B0", None, "/checkout"]
)
def test_opening_a_page_never_repeats_its_host(url: str | None) -> None:
    """Regression: a run on a page the user gave showed "Opened localhost" on Telegram."""
    assert _now(_act("navigate", url=url)) == "Opening the page"
    assert caption([_act("navigate", url=url)], Tense.PAST) == "Opened the page"


def test_a_step_filling_several_fields_names_them_once_without_their_values() -> None:
    shown = _now(
        _act("type", "Name", text="Aryan"),
        _act("type", "Phone", text="+91 98200 12345"),
        _act("type", "Role", text="Founder"),
    )

    assert shown == "Filling Name, Phone and Role"
    assert "98200" not in shown


@pytest.mark.parametrize(
    ("target", "shown"), [("Search", "Filling Search"), (None, "Filling a field")]
)
def test_a_step_filling_one_field_names_it_without_its_value(
    target: str | None, shown: str
) -> None:
    assert _now(_act("type", target, text="blue shoes")) == shown


def test_a_long_form_names_the_first_fields_and_counts_the_rest() -> None:
    fields = [_act("type", label, text="x") for label in ("A", "B", "C", "D", "E")]

    assert _now(*fields) == "Filling A, B, C and 2 more"


def test_a_field_label_spread_over_lines_reads_as_one_line() -> None:
    assert _now(_act("type", "Message\n  box", text="hi")) == "Filling Message box"


@pytest.mark.parametrize("target", ["Next", "next page"])
def test_clicking_next_reads_as_moving_on(target: str) -> None:
    assert _now(_act("click", target)) == "Moving to the next page"


def test_a_step_of_several_kinds_reads_as_one_sentence_in_the_order_they_ran() -> None:
    shown = _now(_act("click", "Menu"), _act("navigate", url="https://x.test"))

    assert shown == 'Clicking "Menu", opening the page'


def test_a_burst_reads_in_the_past_naming_fields_options_and_the_move_on() -> None:
    shown = caption(
        [
            _act("type", "Name", text="Aryan"),
            _act("type", "Email", text="a@x.test"),
            _act("select", option="AI / ML"),
            _act("click", "Next"),
        ],
        Tense.PAST,
    )

    assert shown == 'Filled Name and Email, chose "AI / ML", moved to the next page'


@pytest.mark.parametrize(("tense", "shown"), [(Tense.PRESENT, "Clicking"), (Tense.PAST, "Clicked")])
def test_a_click_with_no_name_reads_as_the_bare_verb(tense: Tense, shown: str) -> None:
    assert caption([_act("click")], tense) == shown


@pytest.mark.parametrize(
    ("tense", "shown"),
    [(Tense.PRESENT, "Filling 2 fields"), (Tense.PAST, "Filled 2 fields")],
)
def test_unnamed_fields_are_counted(tense: Tense, shown: str) -> None:
    actions = [_act("type", text="a"), _act("type", text="b")]

    assert caption(actions, tense) == shown


@pytest.mark.parametrize(
    ("tense", "actions", "shown"),
    [
        (Tense.PRESENT, [_act("select")], "Choosing an option"),
        (Tense.PAST, [_act("select")], "Chose an option"),
        (Tense.PRESENT, [_act("select"), _act("select")], "Choosing 2 options"),
        (Tense.PAST, [_act("select", option="  ")], "Chose an option"),
        (Tense.PAST, [_act("select", option=3)], "Chose an option"),
        (Tense.PAST, [_act("select", option="AI")], 'Chose "AI"'),
    ],
)
def test_options_are_named_when_known_and_counted_otherwise(
    tense: Tense, actions: list[BrowserAction], shown: str
) -> None:
    assert caption(actions, tense) == shown


@pytest.mark.parametrize(
    ("tense", "actions", "shown"),
    [
        (Tense.PRESENT, [_act("press", keys="Enter")], "Pressing Enter"),
        (Tense.PAST, [_act("press", keys=" Tab ")], "Pressed Tab"),
        (
            Tense.PRESENT,
            [_act("press", keys="Tab"), _act("press", keys="Enter")],
            "Pressing Tab and Enter",
        ),
        (Tense.PRESENT, [_act("press")], "Pressing a key"),
        (Tense.PAST, [_act("press")], "Pressed a key"),
        (Tense.PRESENT, [_act("press"), _act("press")], "Pressing 2 keys"),
        (Tense.PRESENT, [_act("press", keys="  ")], "Pressing a key"),
        (Tense.PRESENT, [_act("press", keys=7)], "Pressing a key"),
    ],
)
def test_keys_are_named_when_known_and_counted_otherwise(
    tense: Tense, actions: list[BrowserAction], shown: str
) -> None:
    assert caption(actions, tense) == shown


def test_a_step_with_no_actions_has_no_caption() -> None:
    assert _now() == ""


@pytest.mark.parametrize("kind", list(StepKind))
def test_every_step_kind_names_the_class_that_validates_it(kind: StepKind) -> None:
    step = STEP_BY_KIND[kind]
    assert step.model_fields["action"].annotation == Literal[kind]
