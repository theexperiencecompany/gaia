"""The one writer of what GAIA keeps on a task: its notes from a record, and its Standing rules."""

from datetime import datetime

from app.constants.task_work import (
    CANVAS_CURRENT_STATE_SECTION,
    CANVAS_KEY_DETAILS_SECTION,
    CANVAS_LEARNINGS_SECTION,
    CANVAS_STANDING_RULES_SECTION,
    STANDING_RULES_MAX_CHARS,
)
from app.constants.tasks import TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import TaskDocument
from app.models.task_record_models import TaskRecord
from app.services.canvas_markdown import (
    CANVAS_TEMPLATE,
    section_body,
    with_line_added,
    with_named_lines,
    with_section_replaced,
)
from app.services.tasks.errors import rule_broken
from app.services.tasks.keeping_up import words_changed
from app.services.tasks.notes import add_to_activity, note_of
from app.utils.timezone import Timezone


@unit_of_work
async def keep_record(task: TaskDocument, record: TaskRecord, now: datetime) -> None:
    """Write a record into the task's canvas and activity log."""
    if await task_repository.lock(task.id, user_id=task.user_id) is None:
        return
    canvas = await _canvas_of(task)
    if record.now_true is not None:
        canvas = with_section_replaced(canvas, CANVAS_CURRENT_STATE_SECTION, record.now_true)
    canvas = with_named_lines(canvas, CANVAS_KEY_DETAILS_SECTION, record.details)
    if record.learned is not None:
        canvas = with_line_added(canvas, CANVAS_LEARNINGS_SECTION, record.learned)
    await task_repository.write_note(task.id, TaskDocumentKind.CANVAS, canvas)
    line = " ".join(record.log.split())
    await add_to_activity(task.user_id, task.id, f"- {now.isoformat(timespec='seconds')} {line}")


@unit_of_work
async def change_rules(
    task: TaskDocument, timezone: str, now: datetime, *, add: str | None, drop: str | None
) -> None:
    """Add a Standing rule in the user's words, dated on their clock, and drop one they took back."""
    if await task_repository.lock(task.id, user_id=task.user_id) is None:
        return
    canvas = await _canvas_of(task)
    if drop is not None:
        canvas = _without_rule(canvas, drop)
    if add is not None:
        day = now.astimezone(Timezone.parse_strict(timezone).tzinfo).date()
        canvas = with_line_added(canvas, CANVAS_STANDING_RULES_SECTION, f"{day}: {add}")
    if len(section_body(canvas, CANVAS_STANDING_RULES_SECTION) or "") > STANDING_RULES_MAX_CHARS:
        raise rule_broken(
            f"Its Standing rules may hold {STANDING_RULES_MAX_CHARS} characters. Drop one that "
            "this one covers, or say it shorter"
        )
    await task_repository.write_note(task.id, TaskDocumentKind.CANVAS, canvas)
    words_changed(task.user_id, task.id)


async def _canvas_of(task: TaskDocument) -> str:
    note = await note_of(task.id, TaskDocumentKind.CANVAS)
    return note.body if note is not None else CANVAS_TEMPLATE.format(title=task.title)


def _without_rule(canvas: str, rule: str) -> str:
    """Drop the one Standing rule that holds these words."""
    rules = (section_body(canvas, CANVAS_STANDING_RULES_SECTION) or "").splitlines()
    held = [line for line in rules if rule.strip().casefold() in line.casefold()]
    if len(held) != 1:
        raise rule_broken(
            f"{len(held)} of its Standing rules hold '{rule}'. Copy the words of the one to drop "
            f"from:\n{chr(10).join(rules) or '(it has none)'}"
        )
    return with_section_replaced(
        canvas,
        CANVAS_STANDING_RULES_SECTION,
        "\n".join(line for line in rules if line != held[0]),
    )
