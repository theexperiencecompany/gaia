"""A browser call's credentials never reach what renders its arguments: the tool card, the run record."""

from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, AnyMessage, ToolCall, ToolMessage
import pytest

from app.agents.core.agent_utils import format_tool_call_entry
from app.agents.core.subagents.call_record import successful_call_lines
from app.agents.tools.core.shown_args import shown_tool_args
from app.constants.browser import BrowserTool
from app.constants.execute import EXECUTE_TOOL_NAME

PASSWORD = "hunter2-Correct-Horse"
TYPED_PASSWORD = "s3cret-typed-into-a-password-field"


def _open_call() -> dict[str, object]:
    return {
        "name": BrowserTool.OPEN,
        "id": "tc-open",
        "args": {
            "task": "Sign in to GitHub",
            "url": "https://github.com/login",
            "secrets": {"github_password": {"value": PASSWORD, "site": "github.com"}},
        },
    }


def _act_call() -> dict[str, object]:
    return {
        "name": BrowserTool.ACT,
        "id": "tc-act",
        "args": {
            "steps": [
                {"action": "type", "index": 4, "text": TYPED_PASSWORD},
                {"action": "click", "index": 5},
            ]
        },
    }


def _registry() -> MagicMock:
    registry = MagicMock()
    registry.get_category_of_tool.return_value = "browser"
    registry.get_all_tools_for_search.return_value = []
    return registry


@pytest.mark.unit
@pytest.mark.parametrize("call", [_open_call(), _act_call()], ids=["open", "act"])
async def test_a_browser_calls_card_carries_no_credential(call: dict[str, object]) -> None:
    with patch(
        "app.agents.core.agent_utils.get_tool_registry",
        new_callable=AsyncMock,
        return_value=_registry(),
    ):
        entry = await format_tool_call_entry(cast(ToolCall, call))

    assert entry is not None
    shown = str(entry["data"]["inputs"])
    assert PASSWORD not in shown
    assert TYPED_PASSWORD not in shown


@pytest.mark.unit
async def test_the_card_keeps_what_is_not_a_credential() -> None:
    with patch(
        "app.agents.core.agent_utils.get_tool_registry",
        new_callable=AsyncMock,
        return_value=_registry(),
    ):
        opened = await format_tool_call_entry(cast(ToolCall, _open_call()))
        acted = await format_tool_call_entry(cast(ToolCall, _act_call()))

    assert opened is not None and acted is not None
    inputs = opened["data"]["inputs"]
    assert (inputs["url"], inputs["secrets"]["github_password"]["site"]) == (
        "https://github.com/login",
        "github.com",
    )
    assert acted["data"]["inputs"]["steps"][1] == {"action": "click", "index": 5}


@pytest.mark.unit
def test_the_run_record_carries_no_credential() -> None:
    messages: list[AnyMessage] = [
        AIMessage(content="", tool_calls=[_open_call(), _act_call()]),
        ToolMessage(content="ok", tool_call_id="tc-open"),
        ToolMessage(content="ok", tool_call_id="tc-act"),
    ]

    recorded = "\n".join(successful_call_lines(messages))

    assert "github.com/login" in recorded
    assert PASSWORD not in recorded
    assert TYPED_PASSWORD not in recorded


@pytest.mark.unit
def test_arguments_that_are_not_the_tools_shape_are_masked_whole() -> None:
    malformed = {"steps": [{"action": "type", "text": TYPED_PASSWORD}]}

    assert TYPED_PASSWORD not in str(shown_tool_args(BrowserTool.ACT, malformed))


_SECRETS = {"github_password": {"value": PASSWORD, "site": "github.com"}}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        (BrowserTool.ACT, {"steps": [{"action": "click", "index": 5}], "secrets": _SECRETS}),
        (BrowserTool.OPEN, {"task": f"Sign in with {PASSWORD}", "url": "https://github.com"}),
    ],
    ids=["act", "task"],
)
def test_every_browser_tools_credentials_are_masked(tool: str, args: dict[str, object]) -> None:
    if "secrets" not in args:
        args = {**args, "secrets": _SECRETS}

    assert PASSWORD not in str(shown_tool_args(tool, args))


@pytest.mark.unit
def test_an_execute_proxied_browser_calls_record_carries_no_credential() -> None:
    proxied: ToolCall = {
        "name": EXECUTE_TOOL_NAME,
        "id": "tc-exec",
        "args": {
            "tool_name": BrowserTool.ACT,
            "data": {
                "steps": [{"action": "type", "index": 4, "text": TYPED_PASSWORD}],
                "secrets": _SECRETS,
            },
        },
    }
    messages: list[AnyMessage] = [
        AIMessage(content="", tool_calls=[proxied]),
        ToolMessage(content="ok", tool_call_id="tc-exec"),
    ]

    recorded = "\n".join(successful_call_lines(messages))

    assert "github.com" in recorded
    assert PASSWORD not in recorded
    assert TYPED_PASSWORD not in recorded


@pytest.mark.unit
def test_what_is_not_a_secret_map_or_a_typing_step_list_is_shown_as_it_is() -> None:
    args: dict[str, object] = {
        "task": "Sign in",
        "headers": {"accept": "json"},
        "notes": {"first": "a value the user typed"},
        "empty": {},
        "tags": ["a", "b"],
        "steps": [{"foo": 1}],
    }

    assert shown_tool_args(BrowserTool.OPEN, args) == args


@pytest.mark.unit
def test_every_secret_map_a_call_carries_is_masked_wherever_the_call_repeats_its_values() -> None:
    args: dict[str, object] = {
        "task": f"use {PASSWORD} then {TYPED_PASSWORD}",
        "secrets": {"a": {"value": PASSWORD, "site": "github.com"}},
        "more": {"b": {"value": TYPED_PASSWORD, "site": "example.com"}},
    }

    shown = str(shown_tool_args(BrowserTool.OPEN, args))

    assert PASSWORD not in shown
    assert TYPED_PASSWORD not in shown


@pytest.mark.unit
def test_a_secret_map_that_does_not_parse_does_not_hide_the_one_after_it() -> None:
    args: dict[str, object] = {
        "broken": {"a": {"value": "no-site-given"}},
        "secrets": {"b": {"value": PASSWORD, "site": "github.com"}},
        "task": f"use {PASSWORD}",
    }

    shown = shown_tool_args(BrowserTool.OPEN, args)

    assert PASSWORD not in str(shown)
    assert shown["broken"] == "[hidden]"


@pytest.mark.unit
def test_a_secret_in_any_step_field_is_masked_without_a_typing_step() -> None:
    """A3: a step list with no type step went unmasked, and a url or option never was."""
    args: dict[str, object] = {
        "secrets": {"pw": {"value": PASSWORD, "site": "github.com"}},
        "steps": [
            {"action": "navigate", "url": f"https://github.com/login?p={PASSWORD}"},
            {"action": "select", "index": 3, "option": PASSWORD},
        ],
    }

    shown = shown_tool_args(BrowserTool.ACT, args)

    assert PASSWORD not in str(shown)
    navigate, select = cast(list[dict[str, object]], shown["steps"])
    assert navigate["url"] == "https://github.com/login?p=<secret>pw</secret>"
    assert select["option"] == "<secret>pw</secret>"
