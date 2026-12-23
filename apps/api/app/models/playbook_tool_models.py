"""What the playbook tools return to the agent.

TypedDicts, not models: LangChain json.dumps a tool's return into the ToolMessage
the LLM reads, and a BaseModel would fall back to its repr.
"""

from typing import Generic, Literal, NotRequired, TypedDict, TypeVar

DataT = TypeVar("DataT")


class PlaybookToolError(TypedDict):
    success: Literal[False]
    error: str
    message: str


class PlaybookToolSuccess(TypedDict, Generic[DataT]):
    success: Literal[True]
    data: DataT
    message: NotRequired[str]


def error_response(error_code: str, message: str) -> PlaybookToolError:
    """Refuse, naming the reason for code and saying it for the agent."""
    return {"success": False, "error": error_code, "message": message}


def success_response(data: DataT, message: str | None = None) -> PlaybookToolSuccess[DataT]:
    """Answer with data, and with what to do next when there is something to say."""
    response: PlaybookToolSuccess[DataT] = {"success": True, "data": data}
    if message:
        response["message"] = message
    return response
