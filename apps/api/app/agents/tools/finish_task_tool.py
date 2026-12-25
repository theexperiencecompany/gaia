"""How a run ends: finish_task for a subagent, finish_run for the executor.

Both are FINISH_TASK_NAME to their model: the bigtool router and the subagent runner key off that
name. Only the executor's run is held to an outcome, so only its version asks for one.
"""

from typing import Annotated

from langchain_core.tools import tool

from app.constants.agents import OUTCOMES_EXPLAINED, OutcomeState
from app.constants.general import FINISH_TASK_NAME

_FINISHES_WITH_THE_DELIVERABLE = (
    "Finish the task and return the final result to the parent. `result` must "
    "contain the ACTUAL deliverable in full, not a description of what you did. "
    "If the task asked for a list, records, or data, include every item with its "
    "details (do not return a count, a few highlights, or a 'successfully "
    "retrieved X' summary in place of the data). The data itself is the result; "
    "the parent only sees what you put here."
)


@tool(FINISH_TASK_NAME, description=_FINISHES_WITH_THE_DELIVERABLE)
async def finish_task(result: str) -> str:
    return result


@tool(FINISH_TASK_NAME, description=_FINISHES_WITH_THE_DELIVERABLE)
async def finish_run(
    result: str,
    outcome: Annotated[
        OutcomeState,
        f"Where the request stands. {OUTCOMES_EXPLAINED} "
        "When the run needs something only the user can give, call ask_user instead.",
    ],
    nothing_for_user: Annotated[
        bool,
        "Leave false unless this run's own instructions say when to set it. true: the run "
        "found nothing to tell the user, so result is kept as the run's record and no "
        "message is sent.",
    ] = False,  # pragma: no mutate — the tool schema reads the unmutated signature; a test pins it
) -> str:
    # Both are read off the tool call by the run's outcome review, not returned.
    del outcome, nothing_for_user
    return result
