"""Whether a tool call's answer says it failed, however the tool said so."""

import json

from langchain_core.messages import ToolMessage
import pytest

from app.agents.core.subagents.call_record import reports_failure, tool_call_failed
from app.constants.agents import TOOL_RESULT_NOTE_SEPARATOR


def _answer(payload: object, note: str = "") -> ToolMessage:
    return ToolMessage(content=json.dumps(payload) + note, tool_call_id="c1")


@pytest.mark.parametrize(
    "payload",
    [
        {"success": False, "error": "not found"},
        {"success": False},
        {"error": "quota exceeded", "data": []},
        {"successful": False, "data": {}},
        {"successful": False, "error": "Gmail connection expired", "data": {}},
    ],
)
def test_a_failure_told_in_the_body_is_a_failure(payload: dict[str, object]) -> None:
    assert tool_call_failed(_answer(payload))


@pytest.mark.parametrize(
    "payload",
    [
        {"success": True, "error": None, "data": [{"id": 1}]},
        {"success": True, "error": "", "data": [{"id": 1}]},
        {"successful": True, "error": None, "data": []},
        ["a", "b"],
    ],
)
def test_an_empty_error_field_is_not_a_failure(payload: object) -> None:
    assert not tool_call_failed(_answer(payload))


def test_an_error_status_is_a_failure_whatever_the_body_says() -> None:
    assert tool_call_failed(ToolMessage(content="boom", tool_call_id="c1", status="error"))
    assert not tool_call_failed(ToolMessage(content="ok", tool_call_id="c1"))


def test_a_note_after_the_document_does_not_hide_its_failure() -> None:
    note = f"{TOOL_RESULT_NOTE_SEPARATOR}[Loop guard: called twice.]"
    assert tool_call_failed(_answer({"success": False}, note))
    assert not tool_call_failed(_answer({"todos": []}, note))


@pytest.mark.parametrize(
    ("result", "failed"),
    [
        ("Error: file not found at /workspace/canvas.md", True),
        ("Error editing todo notes: the row is gone", True),
        ("Error in semantic search: timeout", True),
        ("\nError: unknown command 'lst'", True),
        ("Errors: 0, warnings: 3", False),
        ("Error budgets explained: a guide", False),
        ("3 mails, one titled Error: disk full", False),
        ({"error": "no such field"}, True),
        ({"messages": []}, False),
        (None, False),
    ],
)
def test_a_result_that_opens_by_naming_an_error_reports_a_failure(
    result: object, failed: bool
) -> None:
    assert reports_failure(result) is failed


def test_a_plain_text_error_under_a_normal_status_is_a_failed_call() -> None:
    missed = ToolMessage(content="Error: old_string not found in file", tool_call_id="tc1")
    assert tool_call_failed(missed)
    assert not tool_call_failed(ToolMessage(content="ok", tool_call_id="tc1"))


@pytest.mark.parametrize(
    ("text", "failed"), [("Error: the page never loaded", True), ("The page as it is now", False)]
)
def test_a_screenshot_beside_the_text_does_not_hide_what_it_says(text: str, failed: bool) -> None:
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}
    shown = ToolMessage(content=[image, {"type": "text", "text": text}], tool_call_id="tc1")
    assert tool_call_failed(shown) is failed
