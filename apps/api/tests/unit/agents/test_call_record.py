"""Whether a tool call's answer says it failed, however the tool said so."""

import json

from langchain_core.messages import ToolMessage
import pytest

from app.agents.core.subagents.call_record import parsed_result, tool_call_failed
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


def test_a_result_reads_as_the_document_it_starts_with() -> None:
    noted = _answer({"todos": []}, f"{TOOL_RESULT_NOTE_SEPARATOR}[Loop guard: called twice.]")
    assert parsed_result(noted) == {"todos": []}
    assert parsed_result(ToolMessage(content="plain words", tool_call_id="c1")) == "plain words"
