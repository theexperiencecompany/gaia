"""What the user says to do about the mails of a task that reached nobody: where they should go, or to leave them out."""

from collections.abc import Sequence
from datetime import UTC, datetime

from app.constants.task_work import TaskCompleter
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.hil_models import ApprovalLedgerDocument
from app.models.task_ask_models import LinkAnswer
from app.models.task_models import TaskAnswer
from app.models.typed_answer import TypedAnswer
from app.services.hil.prompts import MAIL_AGAIN_ASK, MAIL_AGAIN_NOTE
from app.services.tasks.answered import keep_last_answer
from app.services.tasks.engine.closing import close
from app.services.tasks.errors import nothing_asked
from app.services.tasks.keeping_up import count, state_changed
from app.services.tasks.state import has_nothing_left
from shared.py.analytics.catalog.tasks import TaskUndeliveredAnswered


@unit_of_work
async def go_on_as_they_say(user_id: str, task_id: str, words: str) -> None:
    """Have GAIA do what the user wrote about the mails that reached nobody; raise when there are none."""
    rows = await approval_ledger_repository.undelivered_of_task(user_id, task_id)
    if not rows:
        raise nothing_asked()
    action = "; ".join(row.summary for row in rows)
    now = datetime.now(UTC)
    await task_event_repository.answer(
        user_id,
        task_id,
        f"undelivered:{now.isoformat()}",
        TaskAnswer(
            note=MAIL_AGAIN_NOTE.format(action=action, words=words),
            conversation_id=rows[-1].conversation_id,
            answered=TypedAnswer(question=MAIL_AGAIN_ASK.format(action=action), words=words),
        ),
        now,
    )
    await keep_last_answer(user_id, task_id, LinkAnswer.SAY, [task_id], words)
    await _settle(user_id, rows, is_left_out=False)


@unit_of_work
async def leave_out(user_id: str, task_id: str) -> None:
    """Leave out the mails that reached nobody, which finishes a task that had nothing else left; raise when there are none."""
    task = await task_repository.lock(task_id, user_id=user_id)
    rows = await approval_ledger_repository.undelivered_of_task(user_id, task_id)
    if task is None or not rows:
        raise nothing_asked()
    await keep_last_answer(user_id, task_id, LinkAnswer.NO, [task_id])
    await _settle(user_id, rows, is_left_out=True)
    triggers = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    is_idle = await task_run_repository.live(task_id) is None
    if (
        task.is_live
        and is_idle
        and has_nothing_left(triggers)
        and not await task_event_repository.is_anything_waiting(task_id)
    ):
        await close(task, TaskCompleter.GAIA, datetime.now(UTC))


async def _settle(
    user_id: str, rows: Sequence[ApprovalLedgerDocument], *, is_left_out: bool
) -> None:
    """Stop asking about these mails, now that the user has said what to do with them."""
    await approval_ledger_repository.settle_undelivered([row.approval_id for row in rows])
    count(user_id, TaskUndeliveredAnswered(is_left_out=is_left_out))
    state_changed(user_id)
