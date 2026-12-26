"""A mail that comes back: the task that sent it is open again, and looks for another address."""

from datetime import datetime

from app.constants.notifications import ProactiveMessageClass
from app.constants.tasks import (
    EVENT_QUIET,
    MAIL_COMES_BACK_WITHIN,
    NO_SUCH_ADDRESS,
    MailTrouble,
)
from app.constants.triggers import GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.app_event_models import AppEvent
from app.models.outbox_models import Owed, TaskMessage
from app.models.task_models import TaskAnswer, TaskUpdate
from app.models.workflow_models import TriggerType
from app.services.hil.prompts import MAIL_UNDELIVERED_NOTE
from app.services.mail.trouble import ReturnedMail, returned_mail
from app.services.tasks.keeping_up import count, state_changed
from app.services.tasks.undelivered import asks_about_mails
from shared.py.analytics.catalog.tasks import TaskMailReturned
from shared.py.wide_events import log


async def hear_a_return(event: AppEvent, now: datetime) -> bool:
    """Read new mail as the notice that a mail of a task's reached nobody; False when it is any other."""
    if event.trigger_name != GMAIL_NEW_MESSAGE_TRIGGER_NAME or event.user_id is None:
        return False
    returned = returned_mail(event.payload)
    if returned is None:
        return False
    is_known = await _take_back(event.user_id, returned, now)
    log.set_ns("task_event", mail_returned=returned.why or "unknown", return_is_known=is_known)
    return is_known


@unit_of_work
async def _say_so(user_id: str, task_id: str, approval_id: str) -> None:
    """Owe the user word of a mail that came back where no other address helps, so no run tells them."""
    ask = (await asks_about_mails(user_id, {}))[task_id]
    said = " ".join(part for part in (ask.happened, ask.because, ask.prompt) if part)
    message = TaskMessage(
        user_id=user_id,
        task_id=task_id,
        about=f"returned:{approval_id}",
        message=said,
        message_class=ProactiveMessageClass.ROUTINE,
        trigger_type=TriggerType.TODO_TRIGGER,
    )
    await outbox_repository.add(
        [Owed(payload=message, key=f"{task_id}:{message.about}")], user_id=user_id
    )


@unit_of_work
async def _take_back(user_id: str, returned: ReturnedMail, now: datetime) -> bool:
    """Mark the mail undelivered and open its task again; a notice sent twice does it once."""
    row = await approval_ledger_repository.came_back(
        user_id,
        thread_id=returned.thread_id,
        address=returned.address,
        since=now - MAIL_COMES_BACK_WITHIN,
        why=returned.why,
    )
    if row is None:
        return False
    task_id = await conversation_repository.get_task_id(row.conversation_id, user_id=user_id)
    task = await task_repository.lock(task_id, user_id=user_id) if task_id is not None else None
    if task is None:
        # It was sent from a chat, which has no list to show it on.
        return False
    if task.completed_at is not None:
        await task_repository.update(
            task.id, user_id=user_id, update=TaskUpdate(completed_at=None, completed_by=None)
        )
    if returned.why in (MailTrouble.NO_SUCH_ADDRESS, None):
        why = NO_SUCH_ADDRESS if returned.why is not None else "It came back."
        await task_event_repository.answer(
            user_id,
            task.id,
            f"returned:{row.approval_id}",
            TaskAnswer(
                note=MAIL_UNDELIVERED_NOTE.format(action=row.summary, why=why),
                conversation_id=row.conversation_id,
            ),
            now,
            # Several to addresses that are wrong come back within seconds of each other.
            wait=EVENT_QUIET,
        )
    else:
        await _say_so(user_id, task.id, row.approval_id)
    count(user_id, TaskMailReturned(why=returned.why.value if returned.why else "unknown"))
    state_changed(user_id)
    return True
