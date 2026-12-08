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


class TestFindLatest:
    async def test_the_newest_ask_of_the_call_answers_whatever_its_state(
        self, repo: ApprovalLedgerRepository, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _store(
            raw_collection,
            _ask("ap-old", minutes=0, outcome=ApprovalOutcome.DENIED),
            _ask(
                "ap-new", minutes=5, outcome=ApprovalOutcome.APPROVED, action=ActionResult.EXECUTED
            ),
            _ask("ap-mid", minutes=2),
        )

        latest = await repo.find_latest("fp-1", "c-1")

        assert latest is not None
        assert (latest.approval_id, latest.outcome, latest.action) == (
            "ap-new",
            ApprovalOutcome.APPROVED,
            ActionResult.EXECUTED,
        )

    async def test_asks_of_other_calls_and_other_chats_never_answer(
        self, repo: ApprovalLedgerRepository, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _store(
            raw_collection,
            _ask("ap-mine", minutes=0),
            _ask("ap-other-call", minutes=5, fingerprint="fp-2"),
            _ask("ap-other-chat", minutes=5, conversation_id="c-2"),
        )

        latest = await repo.find_latest("fp-1", "c-1")

        assert latest is not None and latest.approval_id == "ap-mine"

    async def test_a_call_never_asked_has_no_ask(
        self, repo: ApprovalLedgerRepository, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _store(raw_collection, _ask("ap-other-call", minutes=0, fingerprint="fp-2"))

        assert await repo.find_latest("fp-1", "c-1") is None
