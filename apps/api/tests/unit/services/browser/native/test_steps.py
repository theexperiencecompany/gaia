from pydantic import TypeAdapter, ValidationError
import pytest

from app.services.browser.native.steps import BrowserStep, guessed_value, step_index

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
