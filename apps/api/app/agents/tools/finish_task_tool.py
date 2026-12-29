"""Finish task tool: how a subagent, and the executor, end a run.

The tool name MUST match `FINISH_TASK_NAME` in `app.constants.general` —
the bigtool router and subagent runner key off that constant.
"""

from typing import Annotated

from langchain_core.tools import tool

from app.constants.agents import OUTCOMES_EXPLAINED, OutcomeState
from app.constants.general import FINISH_TASK_NAME


@tool(
    description=(
        "Finish and return the deliverable in result (actual data, never a summary; "
        "preserve any requested exact format or closing line verbatim)."
    )
)
async def finish_task(
    result: str,
    outcome: Annotated[
        OutcomeState | None,
        f"Outcome ({OUTCOMES_EXPLAINED}). Executor always sets it; use ask_user if blocked on user.",
    ] = None,
    nothing_for_user: Annotated[
        bool,
        "False unless run instructions allow silent record-only completion.",
    ] = False,  # pragma: no mutate — the tool schema reads the unmutated signature; a test pins it
) -> str:
    # Both are read off the tool call by the run's outcome review, not returned.
    del outcome, nothing_for_user
    return result


# Import-time guarantee that a rename doesn't silently break the
# finish_task → END short-circuit.
# nosec B101 — intentional invariant, not security-sensitive.
assert finish_task.name == FINISH_TASK_NAME, (  # nosec B101
    f"finish_task tool name mismatch: tool exposes {finish_task.name!r} but "
    f"FINISH_TASK_NAME is {FINISH_TASK_NAME!r}"
)
