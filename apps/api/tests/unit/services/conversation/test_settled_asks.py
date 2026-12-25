"""Which settled approvals a reply accounts for when the work it reports continues earlier runs."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest

from app.models.conversation_log_models import Entry, FinishedWork, LoggedEntry
from app.services.conversation.settled_asks import settled_asks
from shared.py.approvals import ApprovalOutcome
from tests.unit.services.conversation.log_helpers import asked, logged, started
from tests.unit.services.conversation.test_comms_turn import _ledger_row

pytestmark = pytest.mark.unit

MODULE = "app.services.conversation.settled_asks"
#: ap1 and ap2 were asked by t1, ap3 by t2, which continues t1; t3 continues t2 and asked ap4.
LOG: list[Entry] = [
    started("w1", "t1", 1),
    asked("a1", "t1", "ap1"),
    asked("a2", "t1", "ap2"),
    started("w2", "t2", 1).model_copy(update={"continues": "t1"}),
    asked("a3", "t2", "ap3"),
    started("w3", "t3", 1).model_copy(update={"continues": "t2"}),
    asked("a4", "t3", "ap4"),
]
OUTCOMES = {
    "ap1": ApprovalOutcome.EXPIRED,
    "ap2": ApprovalOutcome.APPROVED,
    "ap3": ApprovalOutcome.DENIED,
    "ap4": ApprovalOutcome.WITHDRAWN,
}


@pytest.fixture(autouse=True)
def reads() -> Iterator[AsyncMock]:
    async def of_tasks(
        conversation_id: str, *, user_id: str, through_seq: int, task_ids: list[str]
    ) -> list[LoggedEntry]:
        assert (conversation_id, user_id) == ("c1", "u1")
        numbered = [logged(seq, entry) for seq, entry in enumerate(LOG, start=1)]
        return [
            e
            for e in numbered
            if e.seq <= through_seq and getattr(e.entry, "task_id", None) in task_ids
        ]

    rows = {name: _ledger_row(name, name, outcome) for name, outcome in OUTCOMES.items()}
    with (
        patch(f"{MODULE}.conversation_log_repository") as log,
        patch(f"{MODULE}.approval_ledger_repository") as ledger,
    ):
        log.read_task_entries = AsyncMock(side_effect=of_tasks)
        ledger.get_by_approval_id = AsyncMock(side_effect=rows.get)
        yield log.read_task_entries


def _finished(task_id: str, *decided: str, seq: int = 9) -> FinishedWork:
    return FinishedWork(
        seq=seq, task_id=task_id, cause_through=1, answers=(), decided_approvals=decided
    )


async def _ids(*finished: FinishedWork) -> list[str]:
    return [row.approval_id for row in await settled_asks("c1", "u1", finished)]


async def test_what_every_earlier_run_skipped_is_accounted_for_and_what_it_was_allowed_is_not() -> (
    None
):
    assert await _ids(_finished("t3")) == ["ap3", "ap1"]


async def test_work_that_continues_nothing_accounts_for_its_own_decisions_alone() -> None:
    assert await _ids(_finished("t1", "ap1", "ap2")) == ["ap1", "ap2"]


async def test_a_decision_is_named_once_when_two_finished_runs_share_it() -> None:
    assert await _ids(_finished("t1", "ap1"), _finished("t2")) == ["ap1"]


async def test_a_run_reads_no_further_than_its_own_finish(reads: AsyncMock) -> None:
    await _ids(_finished("t2", seq=5))

    assert [call.kwargs["through_seq"] for call in reads.await_args_list] == [5, 5]


async def test_a_conversation_deleted_meanwhile_accounts_for_nothing(reads: AsyncMock) -> None:
    reads.side_effect = None
    reads.return_value = None

    assert await _ids(_finished("t3")) == []
