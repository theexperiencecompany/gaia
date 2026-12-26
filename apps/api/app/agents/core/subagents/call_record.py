"""What a tool call's answer says of the call: whether it failed."""

import re

from langchain_core.messages import ToolMessage

from app.agents.llm.multimodal import extract_text_content
from app.models.workflow_execution_models import ToolResultEnvelope, parse_result

#: How GAIA's own tools, and many MCP servers, word a failure they answer as plain text:
#: "Error: file not found" or "Error writing file: ...".
_ERROR_TEXT = re.compile(r"\s*Error(?: (?:in|[a-z]+ing) [^\n:]{1,60})?: ")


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
