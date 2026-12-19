"""A mail-thread todo expires a week after its last email unless a reply is owed or awaited."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.constants.todos import (
    ACTION_NEEDED_LABEL,
    NEEDS_REPLY_LABEL,
    WAITING_FOR_REPLY_LABEL,
    TodoActivityEvent,
)
from app.db.repositories.todos import todo_repository
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument, TodoUpdate
from app.services.todos import thread_expiry
from app.services.todos.thread_expiry import has_expired, restart_quiet_week

NOW = datetime(2026, 12, 14, 9, tzinfo=UTC)
TODO_ID = "6b1f4706d77ef15ba9812073"


def _thread(*labels: str, **fields: object) -> TodoDocument:
    return TodoDocument.model_validate(
        {
            "id": TODO_ID,
            "user_id": "u1",
            "title": "Letterboxd account settings changed",
            "labels": list(labels),
            "external_ref": ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t1"),
        }
        | fields
    )


@pytest.mark.parametrize(
    ("todo", "expired"),
    [
        (_thread(ACTION_NEEDED_LABEL, created_at=NOW - timedelta(days=7)), True),
        (_thread(ACTION_NEEDED_LABEL, created_at=NOW - timedelta(days=6, hours=23)), False),
        (_thread(created_at=NOW - timedelta(days=8)), True),
        (
            _thread(
                ACTION_NEEDED_LABEL,
                created_at=NOW - timedelta(days=30),
                expires_at=NOW + timedelta(hours=1),
            ),
            False,
        ),
        (_thread(NEEDS_REPLY_LABEL, created_at=NOW - timedelta(days=90), expires_at=NOW), False),
        (_thread(WAITING_FOR_REPLY_LABEL, created_at=NOW - timedelta(days=90)), False),
    ],
    ids=["quiet-a-week", "inside-the-week", "unlabelled", "mail-moved-it", "reply-owed", "awaited"],
)
def test_a_thread_expires_a_quiet_week_after_its_last_email_unless_a_reply_is_pending(
    todo: TodoDocument, expired: bool
) -> None:
    assert has_expired(todo, NOW) is expired


def test_any_other_todo_expires_at_its_own_expiry() -> None:
    other = TodoDocument(id=TODO_ID, user_id="u1", title="Renew passport", expires_at=NOW)

    assert has_expired(other, NOW) is True
    assert has_expired(other.model_copy(update={"expires_at": None}), NOW) is False


async def test_new_mail_moves_the_threads_expiry_a_week_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = AsyncMock()
    activity = AsyncMock()
    monkeypatch.setattr(todo_repository, "update", update)
    monkeypatch.setattr(thread_expiry, "record_todo_activity", activity)

    await restart_quiet_week(_thread(ACTION_NEEDED_LABEL), NOW, because="new mail on the thread")
    await restart_quiet_week(
        TodoDocument(id=TODO_ID, user_id="u1", title="Not a thread"), NOW, because="reopened"
    )

    update.assert_awaited_once_with(
        TODO_ID, user_id="u1", update=TodoUpdate(expires_at=NOW + timedelta(days=7))
    )
    activity.assert_awaited_once_with(
        TODO_ID,
        "u1",
        TodoActivityEvent.EXPIRY_CHANGED,
        f"new mail on the thread: expires {(NOW + timedelta(days=7)).isoformat()} unless a reply is owed",
    )
