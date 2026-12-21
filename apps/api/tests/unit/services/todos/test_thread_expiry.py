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
from app.services.todos.thread_expiry import (
    has_expired,
    held_open,
    quiet_threads,
    restart_quiet_week,
)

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
        {"because": "new mail on the thread", "expires_at": (NOW + timedelta(days=7)).isoformat()},
    )


@pytest.mark.parametrize(
    ("todo", "held"),
    [
        (_thread(NEEDS_REPLY_LABEL, created_at=NOW - timedelta(days=8)), True),
        (_thread(NEEDS_REPLY_LABEL, created_at=NOW - timedelta(days=1)), False),
        (_thread(ACTION_NEEDED_LABEL, created_at=NOW - timedelta(days=8)), False),
        (_thread(created_at=NOW - timedelta(days=1)), False),
    ],
    ids=["pending-past-the-week", "pending-inside-it", "quiet-not-pending", "neither"],
)
def test_a_thread_is_held_open_only_when_a_pending_reply_is_all_that_keeps_it_past_its_week(
    todo: TodoDocument, held: bool
) -> None:
    assert held_open(todo, NOW) is held


def test_a_pending_todo_that_is_no_mail_thread_is_never_held_open() -> None:
    other = TodoDocument(
        id=TODO_ID,
        user_id="u1",
        title="Renew passport",
        labels=[NEEDS_REPLY_LABEL],
        expires_at=NOW - timedelta(days=30),
    )

    assert held_open(other, NOW) is False


def _quiet(todo_id: str, user_id: str) -> TodoDocument:
    return _thread(
        ACTION_NEEDED_LABEL, id=todo_id, user_id=user_id, created_at=NOW - timedelta(days=8)
    )


def _sub(parent_id: str, *labels: str, completed: bool = False) -> TodoDocument:
    return TodoDocument(
        id="b" * 24,
        user_id="u1",
        title="Reply to Dana",
        labels=list(labels),
        completed=completed,
        completed_at=NOW if completed else None,
        parent_todo_id=parent_id,
    )


class TestQuietThreads:
    @pytest.fixture
    def sub_todos(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, list[TodoDocument]]:
        by_owner: dict[str, list[TodoDocument]] = {}

        async def find(user_id: str, parent_ids: list[str]) -> list[TodoDocument]:
            return [c for c in by_owner.get(user_id, []) if c.parent_todo_id in parent_ids]

        monkeypatch.setattr(todo_repository, "find_sub_todos", find)
        return by_owner

    async def test_a_quiet_thread_with_nothing_pending_is_closed(
        self, sub_todos: dict[str, list[TodoDocument]]
    ) -> None:
        threads = [_quiet("a" * 24, "u1")]

        assert await quiet_threads(threads, NOW) == threads

    async def test_a_thread_still_inside_its_week_or_no_mail_thread_is_left_alone(
        self, sub_todos: dict[str, list[TodoDocument]]
    ) -> None:
        fresh = _thread(ACTION_NEEDED_LABEL, id="c" * 24, created_at=NOW - timedelta(days=1))
        other = TodoDocument(id="d" * 24, user_id="u1", title="Renew", expires_at=NOW)

        assert await quiet_threads([fresh, other], NOW) == []

    @pytest.mark.parametrize(
        ("child", "closed"),
        [
            (_sub("a" * 24, NEEDS_REPLY_LABEL), False),
            (_sub("a" * 24, NEEDS_REPLY_LABEL, completed=True), True),
            (_sub("a" * 24, ACTION_NEEDED_LABEL), True),
        ],
        ids=["open-and-pending", "pending-but-done", "open-but-nothing-pending"],
    )
    async def test_a_reply_pending_on_a_sub_todo_keeps_its_thread_open(
        self, sub_todos: dict[str, list[TodoDocument]], child: TodoDocument, closed: bool
    ) -> None:
        sub_todos["u1"] = [child]
        thread = _quiet("a" * 24, "u1")

        assert (await quiet_threads([thread], NOW) == [thread]) is closed

    async def test_every_owners_pending_sub_todos_keep_their_threads_open(
        self, sub_todos: dict[str, list[TodoDocument]]
    ) -> None:
        first, second = _quiet("a" * 24, "u1"), _quiet("e" * 24, "u2")
        sub_todos["u1"] = [_sub("a" * 24, NEEDS_REPLY_LABEL)]
        sub_todos["u2"] = [_sub("e" * 24, NEEDS_REPLY_LABEL)]

        assert await quiet_threads([first, second], NOW) == []
