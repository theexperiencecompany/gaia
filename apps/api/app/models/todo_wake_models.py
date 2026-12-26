"""What woke a task's run, light enough for the pure conversation core to import."""

from pydantic import BaseModel

from app.constants.task_work import TaskWakeKind


class TodoRunWake(BaseModel):
    """What woke one run of a task, shown on the user's side of its chat."""

    kind: TaskWakeKind
    #: Sorted, deduplicated: the events that woke a TRIGGER run, or the watches that ended unmet
    #: for a WATCH_EXPIRED one; empty otherwise.
    trigger_names: list[str]
    #: The call the user approved, for an APPROVAL run; None otherwise.
    approval_summary: str | None
    #: What the user typed or picked, for an ANSWER run.
    answered: str | None = None
