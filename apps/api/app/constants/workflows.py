"""Workflow constants."""

from enum import StrEnum
from typing import Final


class WorkflowDelivery(StrEnum):
    """How a finished workflow run's result reaches the user.

    Failures always notify, whatever the mode: a broken workflow needs the user
    now. A run whose narration decides there is nothing worth reporting reaches
    nobody in any mode.
    """

    #: Pushed as soon as the run finishes: the user's chat platform plus the
    #: in-app completion notification.
    NOW = "now"
    #: Held as a pending brief item for the user's next brief; nothing is pushed.
    BRIEF = "brief"
    #: Kept in the workflow's conversation only; nothing is pushed.
    SILENT = "silent"


#: The ARQ task every workflow fire runs as, on whichever queue the workflow's fires take.
EXECUTE_WORKFLOW_TASK = "execute_workflow_by_id"

#: The ARQ task that resumes what a dead sign-in paused, queued by every integration connect.
RESUME_PAUSED_WORK_TASK: Final = "resume_paused_work"

# The job that waits on a chat fire whose run outlived its first job, then closes it out.
CONTINUE_WORKFLOW_FIRE_TASK = "continue_workflow_fire"

#: What send_notification tells a workflow run: its delivery setting, not the run, picks where results go.
WORKFLOW_RESULT_ROUTED_BY_DELIVERY: Final = (
    "A workflow run never sends its own notifications: its result reaches the user through "
    "the workflow's delivery setting (now, brief or silent, and the channel it names). Put "
    "the update in your result. If the user wants results somewhere else, that is a change "
    "to the workflow's delivery, made with edit_workflow."
)

#: The always-asked tool that creates a drafted workflow from the draft its approval stores.
CREATE_DRAFTED_WORKFLOW_TOOL: Final = "create_drafted_workflow"
