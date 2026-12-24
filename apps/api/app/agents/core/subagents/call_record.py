"""What a tool call's answer says of the call: its result, and whether it failed."""

from langchain_core.messages import ToolMessage

from app.models.workflow_execution_models import ToolResultEnvelope, parse_result


def parsed_result(message: ToolMessage) -> object | None:
    """Return the tool result parsed as the record parses it; None for block content."""
    content = message.content
    return parse_result(content) if isinstance(content, str) else None


def is_error_envelope(result: object) -> bool:
    """Return whether this is a "successful" tool message whose body says the call failed.

    Many tools answer with {"success": false, ...}, Composio's {"successful": false, ...}
    or {"error": "..."} under a normal status, so status alone does not say the call worked.
    """
    return isinstance(result, dict) and ToolResultEnvelope.model_validate(result).failed


def tool_call_failed(message: ToolMessage) -> bool:
    """Return whether this tool message reports a failed call, by its status or by its body."""
    return message.status == "error" or is_error_envelope(parsed_result(message))
