"""Each executor step runs as one Browser-Use registry action, with only that action's parameters."""

from pydantic import TypeAdapter
import pytest

from app.services.browser.native.driver.vocabulary import step_call
from app.services.browser.native.steps import BrowserStep

_STEP: TypeAdapter[BrowserStep] = TypeAdapter(BrowserStep)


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
    call = step_call(_STEP.validate_python(fields))
    assert (call.name, call.params) == (action, params)
