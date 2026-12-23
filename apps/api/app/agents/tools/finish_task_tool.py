"""Finish task tool: how a subagent, and the executor, end a run.

The tool name MUST match `FINISH_TASK_NAME` in `app.constants.general` —
the bigtool router and subagent runner key off that constant.
"""

from typing import Annotated

from langchain_core.tools import tool

from app.constants.agents import OutcomeState
from app.constants.general import FINISH_TASK_NAME
from app.models.task_record_models import RunRecord

_DESCRIPTION = (
    "Finish the task and return the final result to the parent. `result` must "
    "contain the ACTUAL deliverable in full, not a description of what you did. "
    "If the task asked for a list, records, or data, include every item with its "
    "details (do not return a count, a few highlights, or a 'successfully "
    "retrieved X' summary in place of the data). The data itself is the result; "
    "the parent only sees what you put here."
)


@tool(FINISH_TASK_NAME, description=_DESCRIPTION)
async def finish_task(result: str) -> str:
    """End a subagent's run."""
    return result


@tool(FINISH_TASK_NAME, description=_DESCRIPTION)
async def finish_executor_run(
    result: str,
    outcome: Annotated[
        OutcomeState | None,
        "Always set it. done: met by tool calls in this run. schedule: GAIA is woken later, by a "
        "task set in this run, the task whose brief says so, the record's check_again or a browser "
        "task started here (a reminder only pings the user and does not count). subscribe: a "
        "trigger watch set in this run wakes it. For what only the user can give, ask_user instead.",
    ] = None,
    nothing_for_user: Annotated[
        bool,
        "Only when this run's own instructions say when to set it: it found nothing to tell the "
        "user, so result is kept and no message is sent",
    ] = False,  # pragma: no mutate — the tool schema reads the unmutated signature; a test pins it
    record: Annotated[
        RunRecord | None,
        "Always in a run of a task, never in another: what its next run knows of this one",
    ] = None,
) -> str:
    """End the executor's run."""
    # All three are read off the tool call by the run's outcome review, not returned.
    del outcome, nothing_for_user, record
    return result
