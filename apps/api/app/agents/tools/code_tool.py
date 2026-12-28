"""The tool GAIA reads its own released code with, to explain what the timeline shows."""

from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.constants.log_tags import LogTag
from app.decorators import with_doc
from app.services.code_map import CodeMapUnavailableError, explore_code
from app.templates.docstrings.code_tool_docs import READ_OWN_CODE
from shared.py.wide_events import log


@tool
@with_doc(READ_OWN_CODE)
async def read_own_code(
    config: RunnableConfig,  # noqa: ARG001 -- the tool contract passes it to every tool
    query: Annotated[
        str, "Function, class, table or file names, or a few exact words of an error or a message"
    ],
) -> str:
    log.set(tool={"name": "read_own_code"})
    try:
        found = await explore_code(query)
    except CodeMapUnavailableError as error:
        cause = error.__cause__ or error
        log.warning(
            f"{LogTag.TOOL} code map unavailable", error=str(cause), error_type=type(cause).__name__
        )
        return f"Error: {error}"
    return f"GAIA's code at release {found.release}:\n{found.text}"


tools = [read_own_code]
