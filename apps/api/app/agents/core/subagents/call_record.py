"""Compact record of the tool calls a subagent actually ran.

A workflow run's executor writes playbooks from what it can see, but a handoff
only ever shows it the subagent's final text — so it guessed tool names and
argument shapes and burned write_playbook attempts on inventions. Workflow
handoffs append this record to the result so the executor transcribes the
subagent's real calls instead.
"""

from collections.abc import Sequence
import json
import re

from langchain_core.messages import AnyMessage, ToolCall, ToolMessage

from app.agents.llm.multimodal import extract_text_content
from app.agents.tools.core.shown_args import shown_tool_args
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.general import RUN_ENDING_TOOLS
from app.models.workflow_execution_models import ToolResultEnvelope, carries_no_data, parse_result

#: Longest serialized form a single recorded arg value may take; anything past
#: it is cut with the marker so the record's token cost stays bounded.
MAX_RECORDED_ARG_CHARS = 200
ARG_TRUNCATION_MARKER = "…[truncated]"
#: Appended to a recorded call whose result carried no items, so the executor
#: can see the empty step before it freezes the call.
EMPTY_RESULT_SUFFIX = " -> returned no items"

#: How GAIA's own tools, and many MCP servers, word a failure they answer as plain text:
#: "Error: file not found" or "Error writing file: ...".
_ERROR_TEXT = re.compile(r"\s*Error(?: (?:in|[a-z]+ing) [^\n:]{1,60})?: ")

CALL_RECORD_LEAD_IN = (
    "Calls this subagent ran (successful only, in order). When writing a "
    "playbook, this handoff step's nested steps are the calls below that did "
    "the work, with these exact tool names and args. Leave out discovery "
    "(reading a skill file, a search that found nothing) the same way you "
    "leave out your own."
)


def _compact_json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)


def _truncated_arg(value: object) -> object:
    """Return the value itself when small, else its serialized form cut to the cap."""
    rendered = value if isinstance(value, str) else _compact_json(value)
    if len(rendered) <= MAX_RECORDED_ARG_CHARS:
        return value
    return rendered[:MAX_RECORDED_ARG_CHARS] + ARG_TRUNCATION_MARKER


def parsed_result(message: ToolMessage) -> object | None:
    """Return the tool result parsed as the record parses it; None for block content."""
    content = message.content
    return parse_result(content) if isinstance(content, str) else None


def reports_failure(result: object) -> bool:
    """Return whether this is a "successful" tool message whose body says the call failed.

    Many tools answer with {"success": false, ...}, Composio's {"successful": false, ...},
    {"error": "..."} or the text "Error: ..." under a normal status, so status alone does
    not say the call worked.
    """
    if isinstance(result, str):
        return _ERROR_TEXT.match(result) is not None
    return isinstance(result, dict) and ToolResultEnvelope.model_validate(result).failed


def tool_call_failed(message: ToolMessage) -> bool:
    """Return whether this tool message reports a failed call, by its status or by its body."""
    # A failure answered with an image beside its text is read by that text.
    return message.status == "error" or reports_failure(
        parse_result(extract_text_content(message.content))
    )


def successful_call_lines(messages: Sequence[AnyMessage]) -> list[str]:
    """Return one TOOL_NAME({"arg":value}) line per successful call, in call order.

    A call counts as successful only when a non-error ToolMessage answers its
    id and its body is not an error envelope. finish_task is dropped even on
    success. A result with no items is kept but marked.
    """
    results: dict[str, object | None] = {}
    for message in messages:
        if (
            isinstance(message, ToolMessage)
            and message.tool_call_id
            and not tool_call_failed(message)
        ):
            results[message.tool_call_id] = parsed_result(message)
    lines: list[str] = []
    call: ToolCall
    for message in messages:
        for call in getattr(message, "tool_calls", None) or []:
            name = str(call.get("name") or "")
            call_id = call.get("id")
            # Read once: past the guard, call_id is a key of results, and every
            # key there is a non-empty tool_call_id, so the second read never
            # needed a fallback for a missing id.
            if not name or name in RUN_ENDING_TOOLS or call_id not in results:
                continue
            shown = shown_tool_args(name, call.get("args") or {})
            args = {key: _truncated_arg(value) for key, value in shown.items()}
            line = f"{name}({_compact_json(args)})"
            # ``parsed_result`` answers None for content that is not JSON, which
            # means "cannot say", not "returned nothing" — a tool that replies
            # with prose has no emptiness to report.
            recorded = results[call_id]
            if recorded is not None and carries_no_data(recorded):
                line += EMPTY_RESULT_SUFFIX
            lines.append(line)
    return lines


def append_call_record(text: str, messages: Sequence[AnyMessage]) -> str:
    """Return text with the run's call record appended, unchanged when there is nothing to record."""
    lines = successful_call_lines(messages)
    if not lines:
        return text
    record = wrap_agent_payload(
        AgentTag.SUBAGENT_CALL_RECORD, "\n".join([CALL_RECORD_LEAD_IN, *lines])
    )
    return f"{text}\n\n{record}"
