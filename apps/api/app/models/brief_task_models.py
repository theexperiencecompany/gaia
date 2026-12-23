"""One of the user's tasks as a brief reports it: its row, its next time, and what it asks."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.constants.task_work import TaskCompleter, WaitingOn
from app.constants.tasks import TaskFlag, TaskNeed
from app.models.external_ref_models import ExternalRef
from app.models.scheduler_models import DeactivationReason


class BriefTask(BaseModel):
    """A task with everything a brief says of it, read once."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    #: What the user wrote under it; never GAIA's brief to itself.
    details: str | None = None
    #: Whether GAIA does it, or the user.
    is_gaia: bool
    parent_id: str | None = None
    ref: ExternalRef | None = None
    flags: frozenset[TaskFlag] = frozenset()
    #: What GAIA needs from the user before it goes on, and the question when it asked one.
    needs: TaskNeed | None = None
    question: str | None = None
    #: Its last run failed and nothing will start it again.
    has_failed: bool = False
    waiting_on: WaitingOn | None = None
    pause_reason: DeactivationReason | None = None
    #: When it next starts on its own.
    next_at: datetime | None = None
    due_at: datetime | None = None
    completed_at: datetime | None = None
    completed_by: TaskCompleter | None = None
    created_at: datetime
    #: When anyone last acted on it.
    activity_at: datetime
    #: GAIA's notes on it; a finished task's hold what it made.
    canvas: str | None = None
