"""Which writes are preceded by who acts and why: each one a timeline trigger can fire on, and no other.

Telling Postgres costs a round trip, and a chat turn writes mostly rows nobody records.
"""

import pytest
from sqlalchemy import Executable, delete, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.tables.billing import SubscriptionRow
from app.db.tables.conversations import ConversationEntryRow, ConversationRow
from app.db.tables.productivity import ReminderRow, TodoRow
from app.db.timeline_rules import reaches_timeline

_CHAT = update(ConversationRow).where(ConversationRow.source == "web")
_ENTRY = insert(ConversationEntryRow).values(id="e")


@pytest.mark.parametrize(
    "statement",
    [
        insert(ReminderRow).values(id="r"),
        pg_insert(TodoRow)
        .values(id="t")
        .on_conflict_do_update(index_elements=["id"], set_={"title": "x"}),
        update(TodoRow).values(title="new"),
        update(TodoRow).values(updated_at=func.now(), title="new"),
        delete(ReminderRow),
        # It cascades to tables it does not name.
        delete(ConversationRow),
        _ENTRY.add_cte(update(TodoRow).values(title="new").cte("renamed")),
        text("INSERT INTO reminders (id) VALUES ('r')"),
        text("WITH due AS (SELECT 1) UPDATE todos SET title = 'x'"),
    ],
    ids=str,
)
def test_a_write_the_timeline_records_says_who_and_why(statement: Executable) -> None:
    assert reaches_timeline(statement)


@pytest.mark.parametrize(
    "statement",
    [
        select(TodoRow.id).with_for_update(),
        _ENTRY,
        # A turn moves the head of its chat several times; none of these columns is recorded.
        _CHAT.values(log_head=ConversationRow.log_head + 1, activity_at=func.now()),
        update(TodoRow).values(updated_at=func.now()),
        delete(ConversationEntryRow),
        delete(ConversationEntryRow).where(ConversationEntryRow.id.in_(select(TodoRow.id))),
        # It reads a recorded table and writes one that is not.
        insert(ConversationEntryRow).from_select(["id"], select(TodoRow.id)),
        text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"),
        text("SELECT id FROM todos"),
        text("INSERT INTO llm_calls (id) VALUES ('x')"),
    ],
    ids=str,
)
def test_a_statement_no_trigger_listens_to_costs_no_extra_trip(statement: Executable) -> None:
    assert not reaches_timeline(statement)


def test_a_status_that_ends_a_piece_of_work_is_a_recorded_write() -> None:
    assert reaches_timeline(update(SubscriptionRow).values(status="cancelled"))
