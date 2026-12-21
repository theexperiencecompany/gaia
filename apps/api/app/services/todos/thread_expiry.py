"""When a mail-thread todo expires: a week after the thread's last email, unless a reply is still owed or awaited.

Every new email on the thread moves the todo's expires_at a week out; a thread no email reached
since it opened counts its week from when it opened. A thread the user owes a reply on, or one
that waits on the other side's reply, never expires. One closes as expired by GAIA's housekeeping,
never as done.
"""

from datetime import datetime, timedelta

from app.constants.todos import (
    NEEDS_REPLY_LABEL,
    THREAD_QUIET_DAYS,
    WAITING_FOR_REPLY_LABEL,
    TodoActivityEvent,
)
from app.db.repositories.todos import todo_repository
from app.models.todo_models import ExternalRefSource, TodoDocument, TodoUpdate
from app.services.todo_activity import record_todo_activity

#: Labels meaning a reply is still owed or awaited on the thread: it never expires.
_PENDING_LABELS = frozenset({NEEDS_REPLY_LABEL, WAITING_FOR_REPLY_LABEL})


def is_mail_thread(todo: TodoDocument) -> bool:
    """Whether the todo follows a Gmail thread."""
    ref = todo.external_ref
    return ref is not None and ref.source is ExternalRefSource.GMAIL_THREAD


def is_pending(todo: TodoDocument) -> bool:
    """Whether a reply is owed or awaited on the todo's thread."""
    return bool(_PENDING_LABELS & set(todo.labels))


def _past_quiet_week(todo: TodoDocument, now: datetime) -> bool:
    deadline = todo.expires_at or todo.created_at + timedelta(days=THREAD_QUIET_DAYS)
    return deadline <= now


def has_expired(todo: TodoDocument, now: datetime) -> bool:
    """Whether the todo is past its expiry: for a mail thread, a quiet week with nothing pending."""
    if not is_mail_thread(todo):
        return todo.expires_at is not None and todo.expires_at <= now
    return not is_pending(todo) and _past_quiet_week(todo, now)


def held_open(todo: TodoDocument, now: datetime) -> bool:
    """Whether a mail thread is past its quiet week only because a reply is pending: no health check."""
    return is_mail_thread(todo) and is_pending(todo) and _past_quiet_week(todo, now)


async def quiet_threads(threads: list[TodoDocument], now: datetime) -> list[TodoDocument]:
    """Return the mail threads to close as expired: quiet a week, with no reply pending on them or a sub-todo."""
    expired = [t for t in threads if is_mail_thread(t) and has_expired(t, now)]
    pending_parents: set[str] = set()
    for owner in {t.user_id for t in expired}:
        parents = [t.id for t in expired if t.user_id == owner]
        children = await todo_repository.find_sub_todos(owner, parents)
        pending_parents |= {
            c.parent_todo_id
            for c in children
            if not c.completed and is_pending(c) and c.parent_todo_id
        }
    return [t for t in expired if t.id not in pending_parents]


async def restart_quiet_week(todo: TodoDocument, now: datetime, *, because: str) -> None:
    """Move a mail-thread todo's expiry a week out from now: new mail reached it, or it reopened."""
    if not is_mail_thread(todo):
        return
    expires_at = now + timedelta(days=THREAD_QUIET_DAYS)
    await todo_repository.update(
        todo.id, user_id=todo.user_id, update=TodoUpdate(expires_at=expires_at)
    )
    await record_todo_activity(
        todo.id,
        todo.user_id,
        TodoActivityEvent.EXPIRY_CHANGED,
        {"because": because, "expires_at": expires_at.isoformat()},
    )
