"""What the user says to do when a task needs an app they would rather not connect or sign in to again."""

from datetime import UTC, datetime

from app.db.repositories.task_events import task_event_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_ask_models import LinkAnswer
from app.models.task_models import TaskAnswer
from app.models.typed_answer import TypedAnswer
from app.schemas.tasks import TaskAskResponse
from app.services.hil.prompts import WITHOUT_APP_NOTE
from app.services.tasks.answered import keep_last_answer
from app.services.tasks.engine.pausing import FOR_AN_APP, resume_one
from app.services.tasks.keeping_up import state_changed
from app.services.tasks.reading import require_task


@unit_of_work
async def go_on_without(
    user_id: str, task_id: str, shown: TaskAskResponse, words: str, timezone: str
) -> None:
    """Have GAIA change a task to what the user wrote in place of the app it asked for.

    One switched off over that app is switched on again, or their words would wait for the app too.
    """
    task = await require_task(user_id, task_id)
    now = datetime.now(UTC)
    if task.pause_reason in FOR_AN_APP:
        await resume_one(task, timezone, now)
    asked = " ".join(part for part in (shown.happened, shown.prompt) if part is not None)
    await task_event_repository.answer(
        user_id,
        task_id,
        f"without_app:{now.isoformat()}",
        TaskAnswer(
            note=WITHOUT_APP_NOTE.format(asked=asked, words=words),
            answered=TypedAnswer(question=asked, words=words),
        ),
        now,
    )
    await keep_last_answer(user_id, task_id, LinkAnswer.SAY, [task_id], words)
    state_changed(user_id)
