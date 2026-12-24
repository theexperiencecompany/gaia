"""GAIA's own files about a task, written whole or added to."""

from collections.abc import Sequence

from app.constants.task_work import (
    CANVAS_DONE_WHEN_SECTION,
    CANVAS_EVIDENCE_SECTION,
)
from app.constants.tasks import TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import TaskNote
from app.services.canvas_markdown import (
    CANVAS_TEMPLATE,
    canvas_problems,
    normalize_canvas,
    with_section_appended,
)
from app.services.tasks.errors import rule_broken
from app.services.tasks.keeping_up import words_changed


async def note_of(task_id: str, kind: TaskDocumentKind) -> TaskNote | None:
    """Return one of a task's files, or None when GAIA has not written it."""
    return next((n for n in await task_repository.notes(task_id) if n.kind is kind), None)


@unit_of_work
async def replace_note(
    user_id: str, task_id: str, read: TaskNote | None, kind: TaskDocumentKind, body: str
) -> bool:
    """Replace a file as it was read; False when something else wrote it meanwhile."""
    if not await task_repository.replace_note(task_id, read, kind, body):
        return False
    words_changed(user_id, task_id)
    return True


@unit_of_work
async def add_to_activity(user_id: str, task_id: str, entry: str) -> None:
    """Add one entry at the end of a task's activity log."""
    if await task_repository.lock(task_id, user_id=user_id) is None:
        return
    log_so_far = await note_of(task_id, TaskDocumentKind.ACTIVITY)
    body = entry if log_so_far is None else f"{log_so_far.body.rstrip()}\n{entry}"
    await task_repository.write_note(task_id, TaskDocumentKind.ACTIVITY, body)
    words_changed(user_id, task_id)


def their_note(
    details: str | None, notes: str | None, done_when: Sequence[str], evidence: str | None
) -> str | None:
    """Put everything to keep on a task of the user's own in its one note, which they see and edit."""
    lasting = [f"Done when: {line.strip()}" for line in done_when if line.strip()]
    if evidence and evidence.strip():
        lasting.append(f"Evidence: {evidence.strip()}")
    said = [text.strip() for text in (details, notes) if text and text.strip()]
    return "\n\n".join([*said, *lasting]) or None


def first_canvas(
    title: str, notes: str | None, done_when: Sequence[str], evidence: str | None
) -> str:
    """Write the canvas a task starts with: the template, with what is known already in its place."""
    canvas, _ = normalize_canvas(notes or CANVAS_TEMPLATE.format(title=title))
    if conditions := [line.strip() for line in done_when if line.strip()]:
        canvas = with_section_appended(
            canvas, CANVAS_DONE_WHEN_SECTION, "\n".join(f"- {line}" for line in conditions)
        )
    if evidence and evidence.strip():
        canvas = with_section_appended(canvas, CANVAS_EVIDENCE_SECTION, evidence.strip())
    if problems := canvas_problems(canvas):
        raise rule_broken(f"The notes can't be saved: {'; '.join(problems)}")
    return canvas
