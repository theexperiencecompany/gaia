"""A yes confirms an irreversible action only as a plain, fresh answer to GAIA's question."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.constants.waits import IRREVERSIBLE_CONFIRM_WINDOW, WaitCondition, WaiterKind
from app.models.wait_models import WaitDocument
from app.services.hil.question_reply import confirms_irreversible
from tests.factories import stable_object_id

USER = "6812f0b3c9a14e2b7d5a91cc"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _question(todo_id: str = "todo-1", text: str = "Which database?") -> WaitDocument:
    return WaitDocument(
        id=stable_object_id(f"q-{todo_id}"),
        user_id=USER,
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id=f"chat-{todo_id}",
        subject_name=text,
        waiter=WaiterKind.TODO,
        waiter_id=todo_id,
        created_at=NOW - timedelta(minutes=5),
    )


class TestAnIrreversibleConfirmation:
    def test_a_fresh_standalone_yes_confirms_up_to_the_end_of_the_window(self) -> None:
        assert confirms_irreversible(_question(), "yes", NOW) is True
        last = _question().created_at + IRREVERSIBLE_CONFIRM_WINDOW
        assert confirms_irreversible(_question(), "yes", last) is True

    @pytest.mark.parametrize(
        ("message", "at"),
        [
            ("yes", NOW + IRREVERSIBLE_CONFIRM_WINDOW),
            ("yes, and the archive too", NOW),
            ("yes 2", NOW),
            ("no", NOW),
        ],
        ids=["late", "not-standalone", "names-another", "a-no"],
    )
    def test_anything_else_is_refused(self, message: str, at: datetime) -> None:
        """The old gate honoured any dispatch within an hour; the yes must be plain and fresh."""
        assert confirms_irreversible(_question(), message, at) is False
