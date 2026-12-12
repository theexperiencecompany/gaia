"""An entry stored as a row reads back as the entry it was; a page names the openers it lacks."""

from collections.abc import Mapping
from datetime import UTC, datetime

import pytest
from sqlalchemy import Null

from app.constants.chat import ConversationSource
from app.db.repositories.conversation_entries import (
    EMPTY_LOG_STATE,
    current_state,
    entry_values,
    logged_from_row,
    openers_outside,
)
from app.models.conversation_log_models import (
    ApprovalDecided,
    ConversationState,
    Entry,
    LoggedEntry,
    Notice,
    Reply,
    ReplySettled,
    UserMessage,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
)
from app.utils.errors import ConversationStoreError
from shared.py.approvals import ApprovalDecider, ApprovalOutcome
from shared.py.conversation_wire import ReplyOutcome
from tests.unit.services.conversation.log_helpers import asked

_AT = datetime(2026, 1, 2, tzinfo=UTC)


def _as_read(values: Mapping[str, object]) -> dict[str, object]:
    """Return the row a stored entry's insert values read back as: SQL NULL comes back None."""
    return {key: None if isinstance(value, Null) else value for key, value in values.items()}


@pytest.mark.parametrize(
    "entry",
    [
        UserMessage(id="m1", text="hi", surface=ConversationSource.WEB, pinned=True, revision=2),
        UserMessage(id="m2", text="", surface=ConversationSource.WEB, file_ids=("f1",)),
        Notice(id="n2", text="", origin="reminder"),
        Reply(id="o-r1", reply_id="r1", attempt_id="a1", text="hello", follow_up_actions=("go",)),
        Notice(
            id="n1",
            text="done",
            origin="reminder",
            tool_data=({"tool_name": "search", "data": {"ok": True}},),
        ),
        WorkFinished(id="work:t1:finished", task_id="t1", outcome=WorkOutcome.DONE, report="ok"),
        asked("approval:p1", "t1", "p1"),
    ],
)
def test_an_entry_reads_back_from_its_row_exactly(entry: Entry) -> None:
    logged = LoggedEntry(seq=4, at=_AT, entry=entry)

    values = entry_values("c1", "u1", logged)

    assert (values["conversation_id"], values["user_id"], values["seq"]) == ("c1", "u1", 4)
    assert values["entry_id"] == entry.id
    assert logged_from_row(_as_read(values)) == logged


def test_an_entry_with_no_cards_stores_null_cards() -> None:
    logged = LoggedEntry(seq=1, at=_AT, entry=Reply(id="o-r1", reply_id="r1", attempt_id="a1"))

    assert isinstance(entry_values("c1", "u1", logged)["tool_data"], Null)


def test_a_row_of_a_kind_this_build_does_not_read_is_refused() -> None:
    values = entry_values(
        "c1", "u1", LoggedEntry(seq=1, at=_AT, entry=Reply(id="o", reply_id="r", attempt_id="a"))
    )

    with pytest.raises(ConversationStoreError):
        logged_from_row(_as_read({**values, "kind": "message"}))


def _page(*entries: Entry) -> list[LoggedEntry]:
    return [LoggedEntry(seq=n, at=_AT, entry=entry) for n, entry in enumerate(entries, 10)]


def _settle(reply_id: str) -> ReplySettled:
    return ReplySettled(
        id=f"settle:{reply_id}",
        reply_id=reply_id,
        outcome=ReplyOutcome.ANSWERED,
        answers=("m1",),
        through=1,
        quote_target=None,
    )


def test_a_page_names_the_opener_of_everything_it_completes() -> None:
    page = _page(
        _settle("r1"),
        WorkFinished(id="work:t1:finished", task_id="t1", outcome=WorkOutcome.DONE, report=""),
        asked("approval:p1", "t2", "p1"),
        ApprovalDecided(
            id="approval:p2:decided",
            approval_id="p2",
            outcome=ApprovalOutcome.APPROVED,
            decider=ApprovalDecider.USER,
        ),
        WorkStarted(id="work:t3", task_id="t3", cause_through=1, joins="t4"),
    )

    assert openers_outside(page) == {
        "reply_id": ["r1"],
        "task_id": ["t1", "t2", "t4"],
        "approval_id": ["p2"],
    }


def test_a_page_holding_its_openers_names_none() -> None:
    page = _page(
        Reply(id="o-r1", reply_id="r1", attempt_id="a1"),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1),
        asked("approval:p1", "t1", "p1"),
        ApprovalDecided(
            id="approval:p1:decided",
            approval_id="p1",
            outcome=ApprovalOutcome.DENIED,
            decider=ApprovalDecider.USER,
        ),
        WorkFinished(id="work:t1:finished", task_id="t1", outcome=WorkOutcome.DONE, report=""),
        _settle("r1"),
    )

    assert openers_outside(page) == {}


def test_the_current_state_is_the_stored_fold_at_the_log_head() -> None:
    folded = EMPTY_LOG_STATE.model_copy(update={"stopped_through": 3})
    assert current_state(folded, 7) == folded.model_copy(update={"head": 7})
    assert current_state(None, 0) == EMPTY_LOG_STATE


def test_a_state_stored_with_the_retired_amended_approvals_still_reads() -> None:
    stored = {
        **EMPTY_LOG_STATE.model_dump(mode="json"),
        "stopped_through": 3,
        "amended_approvals": [{"seq": 2, "approval_id": "ap1"}],
    }

    state = current_state(ConversationState.model_validate(stored), 4)

    assert state == EMPTY_LOG_STATE.model_copy(update={"head": 4, "stopped_through": 3})
    assert "amended_approvals" not in state.model_dump(mode="json")


def test_an_entry_with_no_text_is_stored_with_null_text_not_an_empty_string() -> None:
    """Regression: a tool-only reply stored "" where other entries stored NULL for no text."""
    reply = Reply(id="o-r1", reply_id="r1", attempt_id="a1", text="")

    values = entry_values("c1", "u1", LoggedEntry(seq=1, at=_AT, entry=reply))

    assert isinstance(values["text"], Null)
