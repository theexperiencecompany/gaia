"""Contract tests for ApprovalLedgerRepository reads against real Mongo."""

from datetime import UTC, datetime, timedelta

from motor.motor_asyncio import AsyncIOMotorCollection
import pytest

from app.db.repositories.approval_ledger import ApprovalLedgerRepository
from app.models.hil_models import ApprovalLedgerDocument
from shared.py.approvals import ActionResult, ApprovalOutcome

EPOCH = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def repo(raw_collection: AsyncIOMotorCollection) -> ApprovalLedgerRepository:
    return ApprovalLedgerRepository()


def _ask(
    approval_id: str,
    *,
    minutes: int,
    fingerprint: str = "fp-1",
    conversation_id: str = "c-1",
    outcome: ApprovalOutcome | None = None,
    action: ActionResult | None = None,
) -> ApprovalLedgerDocument:
    return ApprovalLedgerDocument(
        approval_id=approval_id,
        conversation_id=conversation_id,
        user_id="u-1",
        fingerprint=fingerprint,
        tool_name="create_todo",
        outcome=outcome,
        action=action,
        created_at=EPOCH + timedelta(minutes=minutes),
    )


async def _store(coll: AsyncIOMotorCollection, *asks: ApprovalLedgerDocument) -> None:
    await coll.insert_many([ask.model_dump(exclude={"id"}) for ask in asks])


REFUSING = (ApprovalOutcome.DENIED, ApprovalOutcome.EXPIRED)


class TestFindLatestEnded:
    async def test_the_newest_ask_that_ended_in_a_named_outcome_answers(
        self, repo: ApprovalLedgerRepository, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _store(
            raw_collection,
            _ask("ap-denied", minutes=0, outcome=ApprovalOutcome.DENIED),
            _ask("ap-expired", minutes=2, outcome=ApprovalOutcome.EXPIRED),
            _ask(
                "ap-ran", minutes=5, outcome=ApprovalOutcome.APPROVED, action=ActionResult.EXECUTED
            ),
            _ask("ap-withdrawn", minutes=6, outcome=ApprovalOutcome.WITHDRAWN),
            _ask("ap-pending", minutes=7),
        )

        latest = await repo.find_latest_ended("fp-1", "c-1", REFUSING)

        assert latest is not None and latest.approval_id == "ap-expired"

    async def test_only_the_named_outcomes_answer(
        self, repo: ApprovalLedgerRepository, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _store(
            raw_collection,
            _ask("ap-denied", minutes=0, outcome=ApprovalOutcome.DENIED),
            _ask("ap-expired", minutes=2, outcome=ApprovalOutcome.EXPIRED),
        )

        latest = await repo.find_latest_ended("fp-1", "c-1", (ApprovalOutcome.DENIED,))

        assert latest is not None and latest.approval_id == "ap-denied"

    async def test_asks_of_other_calls_and_other_chats_never_answer(
        self, repo: ApprovalLedgerRepository, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _store(
            raw_collection,
            _ask("ap-mine", minutes=0, outcome=ApprovalOutcome.DENIED),
            _ask("ap-other-call", minutes=5, fingerprint="fp-2", outcome=ApprovalOutcome.DENIED),
            _ask("ap-other-chat", minutes=5, conversation_id="c-2", outcome=ApprovalOutcome.DENIED),
        )

        latest = await repo.find_latest_ended("fp-1", "c-1", REFUSING)

        assert latest is not None and latest.approval_id == "ap-mine"

    async def test_a_call_whose_asks_never_ended_so_has_none(
        self, repo: ApprovalLedgerRepository, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _store(raw_collection, _ask("ap-pending", minutes=0))

        assert await repo.find_latest_ended("fp-1", "c-1", REFUSING) is None
