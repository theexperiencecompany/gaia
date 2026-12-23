"""Every built-in task's declared behaviour, by system_workflow_key, as the engine reads it."""

from app.services.system_workflows.behaviour import (
    USER_WORKFLOW_BEHAVIOUR,
    RunAhead,
    SystemWorkflowBehaviour,
)
from app.services.system_workflows.definitions.briefing import BRIEFING_BEHAVIOURS

_BEHAVIOURS: dict[str, SystemWorkflowBehaviour] = {**BRIEFING_BEHAVIOURS}

#: The work each starts ahead of its time, by key.
RUNS_AHEAD: dict[str, RunAhead] = {
    key: b.run_ahead for key, b in _BEHAVIOURS.items() if b.run_ahead is not None
}


def behaviour_of(system_workflow_key: str | None) -> SystemWorkflowBehaviour:
    """Return how the engine treats the task under system_workflow_key; a user's for None."""
    if system_workflow_key is None:
        return USER_WORKFLOW_BEHAVIOUR
    return _BEHAVIOURS.get(system_workflow_key, USER_WORKFLOW_BEHAVIOUR)
