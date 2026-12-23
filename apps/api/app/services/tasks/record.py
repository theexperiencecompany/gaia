"""What a run leaves in a task's notes: where it stands now, and one line in its log."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.constants.task_work import CANVAS_CURRENT_STATE_SECTION
from app.constants.tasks import TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import TaskDocument
from app.services.canvas_markdown import CANVAS_TEMPLATE, with_section_replaced
from app.services.tasks.keeping_up import words_changed
from app.services.tasks.notes import add_to_activity, note_of


class TaskRecord(BaseModel):
    """What one run has to say for the next one."""

    model_config = ConfigDict(frozen=True)

    #: Where the task stands; it replaces what the last run said.
    now_true: str
    #: What this run found or did, in a line.
    log: str


@unit_of_work
async def keep_record(task: TaskDocument, record: TaskRecord, now: datetime) -> None:
    """Write a run's record into the canvas and the activity log."""
    note = await note_of(task.id, TaskDocumentKind.CANVAS)
    canvas = note.body if note is not None else CANVAS_TEMPLATE.format(title=task.title)
    await task_repository.write_note(
        task.id,
        TaskDocumentKind.CANVAS,
        with_section_replaced(canvas, CANVAS_CURRENT_STATE_SECTION, record.now_true),
    )
    line = " ".join(record.log.split())
    await add_to_activity(task.user_id, task.id, f"- {now.isoformat(timespec='seconds')} {line}")
    words_changed(task.user_id, task.id)
