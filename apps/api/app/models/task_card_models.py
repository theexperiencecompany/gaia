"""The task_data card: the tasks a chat turn made, changed or looked up."""

from enum import StrEnum

from app.schemas.common import ResponseModel
from app.schemas.tasks import TaskResponse


class TaskCardAction(StrEnum):
    """What was done, which picks the card's heading."""

    CREATED = "created"
    UPDATED = "updated"
    FINISHED = "finished"
    DELETED = "deleted"
    STARTED = "started"
    LISTED = "listed"


class TaskCardData(ResponseModel):
    """The card's tasks; a deleted one is left as it was."""

    action: TaskCardAction
    tasks: list[TaskResponse]
