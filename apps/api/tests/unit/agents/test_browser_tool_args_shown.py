"""A browser call's credentials never reach what renders its arguments: the tool card, the run record."""

from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, AnyMessage, ToolCall, ToolMessage
import pytest

from app.agents.core.agent_utils import format_tool_call_entry
from app.agents.core.subagents.call_record import successful_call_lines
from app.agents.tools.core.shown_args import shown_args, shown_tool_args
from app.constants.browser import SECRET_MASK, BrowserTool
from app.constants.execute import EXECUTE_TOOL_NAME

PASSWORD = "hunter2-Correct-Horse"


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


def _python_call() -> dict[str, object]:
    return {
        "name": BrowserTool.PYTHON,
        "id": "tc-python",
        "args": {"code": "type_secret('github_password')", "goal": "Signing in"},
    }


def _registry() -> MagicMock:
    registry = MagicMock()
    registry.get_category_of_tool.return_value = "browser"
    registry.get_all_tools_for_search.return_value = []
    return registry


@pytest.mark.unit
async def test_a_browser_calls_card_carries_no_credential() -> None:
    with patch(
        "app.agents.core.agent_utils.get_tool_registry",
        new_callable=AsyncMock,
        return_value=_registry(),
    ):
        entry = await format_tool_call_entry(cast(ToolCall, _open_call()))

    assert entry is not None
    assert PASSWORD not in str(entry["data"]["inputs"])


@pytest.mark.unit
async def test_the_card_keeps_what_is_not_a_credential() -> None:
    with patch(
        "app.agents.core.agent_utils.get_tool_registry",
        new_callable=AsyncMock,
        return_value=_registry(),
    ):
        opened = await format_tool_call_entry(cast(ToolCall, _open_call()))
        ran = await format_tool_call_entry(cast(ToolCall, _python_call()))

    assert opened is not None and ran is not None
    inputs = opened["data"]["inputs"]
    assert (inputs["url"], inputs["secrets"]["github_password"]["site"]) == (
        "https://github.com/login",
        "github.com",
    )
    assert ran["data"]["inputs"]["code"] == "type_secret('github_password')"


@pytest.mark.unit
def test_the_run_record_carries_no_credential() -> None:
    messages: list[AnyMessage] = [
        AIMessage(content="", tool_calls=[_open_call(), _python_call()]),
        ToolMessage(content="ok", tool_call_id="tc-open"),
        ToolMessage(content="ok", tool_call_id="tc-python"),
    ]

    recorded = "\n".join(successful_call_lines(messages))

    assert "github.com/login" in recorded
    assert PASSWORD not in recorded


_SECRETS = {"github_password": {"value": PASSWORD, "site": "github.com"}}
_OTHER = "s3cret-for-another-site"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        (BrowserTool.OPEN, {"url": f"https://github.com/?p={PASSWORD}", "secrets": _SECRETS}),
        (BrowserTool.OPEN, {"task": f"Sign in with {PASSWORD}", "url": "https://github.com"}),
    ],
    ids=["url", "task"],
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
            "tool_name": BrowserTool.OPEN,
            "data": {"task": f"Sign in with {PASSWORD}", "secrets": _SECRETS},
        },
    }
    messages: list[AnyMessage] = [
        AIMessage(content="", tool_calls=[proxied]),
        ToolMessage(content="ok", tool_call_id="tc-exec"),
    ]

    recorded = "\n".join(successful_call_lines(messages))

    assert "github.com" in recorded
    assert PASSWORD not in recorded


@pytest.mark.unit
def test_what_is_not_a_secret_map_is_shown_as_it_is() -> None:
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
        "task": f"use {PASSWORD} then {_OTHER}",
        "secrets": {"a": {"value": PASSWORD, "site": "github.com"}},
        "more": {"b": {"value": _OTHER, "site": "example.com"}},
    }

    shown = str(shown_tool_args(BrowserTool.OPEN, args))

    assert PASSWORD not in shown
    assert _OTHER not in shown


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


def test_a_map_that_is_no_secret_map_is_kept_only_once_the_args_are_validated() -> None:
    args = {"fields": {"priority": {"value": "High"}}}

    assert shown_args(args, validated=True) == args
    assert shown_args(args) == {"fields": SECRET_MASK}
