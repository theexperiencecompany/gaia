"""Hermetic unit tests for ApprovalLedgerRepository.

Real-Mongo proof belongs in the contracts tier; this tier pins the exact
filters and update documents handed to the driver — especially the CAS filters
(still pending, still executing), which are the whole safety story, and the live-only
dedup scope (terminal fingerprints must re-register fresh).
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from pymongo.errors import DuplicateKeyError
import pytest
import time_machine

from app.db.repositories.approval_ledger import (
    ApprovalLedgerRepository,
    approval_ledger_repository,
    new_approval_id,
)
from app.db.repositories.errors import AlreadyExistsError
from app.models.hil_models import ApprovalProposal
from shared.py.approvals import ActionResult, ApprovalOutcome

_PROPOSAL = ApprovalProposal(
    conversation_id="c1", fingerprint="fp", tool_name="T", args={}, summary="s"
)


def _doc(
    outcome: str | None = None,
    action: str | None = None,
    approval_id: str = "ap_1",
    fingerprint: str = "fp",
) -> dict[str, Any]:
    return {
        "_id": "oid",
        "approval_id": approval_id,
        "conversation_id": "c1",
        "fingerprint": fingerprint,
        "tool_name": "T",
        "args": {},
        "summary": "s",
        "rationale": "",
        "preview": "",
        "owner_agent": "executor",
        "blocked_by": [],
        "outcome": outcome,
        "action": action,
        "v": 0,
    }


@pytest.fixture
def collection() -> Iterator[MagicMock]:
    mock = MagicMock()
    mock.insert_one = AsyncMock(return_value=MagicMock(inserted_id="oid"))
    mock.update_one = AsyncMock(return_value=MagicMock(modified_count=1))
    mock.find_one = AsyncMock(return_value=_doc())
    cursor = MagicMock()
    cursor.sort = MagicMock(return_value=cursor)
    cursor.to_list = AsyncMock(return_value=[])
    mock.find = MagicMock(return_value=cursor)
    with patch("app.db.repositories.base.get_async_collection", return_value=mock):
        yield mock


@pytest.fixture
def repo() -> ApprovalLedgerRepository:
    return ApprovalLedgerRepository()


def _find_returns(collection: MagicMock, *pages: list[dict[str, Any]]) -> MagicMock:
    """Make each successive find() yield the next page; returns the shared cursor."""
    cursor = MagicMock()
    cursor.sort = MagicMock(return_value=cursor)
    cursor.to_list = AsyncMock(side_effect=list(pages))
    collection.find = MagicMock(return_value=cursor)
    return cursor


_LIVE = {
    "$or": [
        {"outcome": {"$type": "null"}},
        {"outcome": "approved", "action": {"$type": "null"}},
    ]
}


@pytest.mark.unit
class TestRegister:
    async def test_inserts_pending_and_returns_new_id(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        ap_id = await repo.register(_PROPOSAL, new_approval_id())

        assert re.fullmatch(r"ap_[0-9a-f]{12}", ap_id)
        inserted = collection.insert_one.await_args.args[0]
        # Explicit nulls, not missing fields: the live unique index matches on them.
        assert ("outcome", None) in inserted.items()
        assert ("action", None) in inserted.items()
        assert inserted["approval_id"] == ap_id

    @time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
    async def test_the_row_is_stamped_now_and_leaves_its_id_to_mongo(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        await repo.register(_PROPOSAL, new_approval_id())

        inserted = collection.insert_one.await_args.args[0]
        assert inserted["created_at"] == datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
        assert inserted["created_at"].tzinfo is UTC
        assert "id" not in inserted

    async def test_live_duplicate_returns_existing_id_without_insert(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = MagicMock()
        cursor.sort = MagicMock(return_value=cursor)
        cursor.to_list = AsyncMock(return_value=[_doc(outcome="approved")])
        collection.find = MagicMock(return_value=cursor)

        ap_id = await repo.register(_PROPOSAL, new_approval_id())

        assert ap_id == "ap_1"
        collection.insert_one.assert_not_awaited()
        assert collection.find.call_args.args[0] == {
            "fingerprint": "fp",
            "conversation_id": "c1",
            **_LIVE,
        }

    async def test_lost_insert_race_returns_the_winners_id(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        _find_returns(collection, [], [_doc(approval_id="ap_winner")])
        collection.insert_one = AsyncMock(side_effect=DuplicateKeyError("dup"))

        ap_id = await repo.register(_PROPOSAL, new_approval_id())

        assert ap_id == "ap_winner"
        lookups = [c.args[0] for c in collection.find.call_args_list]
        assert [(f["fingerprint"], f["conversation_id"]) for f in lookups] == [
            ("fp", "c1"),
            ("fp", "c1"),
        ]

    async def test_lost_insert_race_with_no_live_winner_reraises(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        _find_returns(collection, [], [])
        collection.insert_one = AsyncMock(side_effect=DuplicateKeyError("dup"))

        with pytest.raises(AlreadyExistsError):
            await repo.register(_PROPOSAL, new_approval_id())

    async def test_terminal_fingerprint_registers_fresh(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = MagicMock()
        cursor.sort = MagicMock(return_value=cursor)
        cursor.to_list = AsyncMock(return_value=[_doc(outcome="withdrawn")])
        collection.find = MagicMock(return_value=cursor)

        ap_id = await repo.register(_PROPOSAL, new_approval_id())

        assert ap_id != "ap_1"
        collection.insert_one.assert_awaited_once()


@pytest.mark.unit
class TestSettle:
    async def test_a_pending_row_takes_its_outcome_and_bumps_version(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        assert await repo.settle("ap_1", ApprovalOutcome.APPROVED) is True

        flt, update = collection.update_one.await_args.args
        assert flt == {"approval_id": "ap_1", "outcome": {"$type": "null"}}
        assert update["$set"] == {"outcome": "approved"}
        assert update["$inc"] == {"v": 1}

    async def test_an_already_ended_row_is_a_quiet_false(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        collection.update_one = AsyncMock(return_value=MagicMock(modified_count=0))

        assert await repo.settle("ap_1", ApprovalOutcome.DENIED) is False

    async def test_decision_stamp_rides_in_the_same_write(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        assert (
            await repo.settle(
                "ap_1",
                ApprovalOutcome.DENIED,
                decided_by="u1",
                feedback="nope",
            )
            is True
        )

        _, update = collection.update_one.await_args.args
        assert update["$set"]["outcome"] == "denied"
        assert update["$set"]["decided_by"] == "u1"
        assert update["$set"]["feedback"] == "nope"
        decided_at = update["$set"]["decided_at"]
        assert isinstance(decided_at, datetime)
        assert decided_at.tzinfo is UTC

    @pytest.mark.parametrize(
        "stamp", [{"decided_by": "u1"}, {"feedback": "nope"}], ids=["decider", "feedback"]
    )
    async def test_either_stamp_alone_still_records_decided_at(
        self, repo: ApprovalLedgerRepository, collection: MagicMock, stamp: dict[str, str]
    ) -> None:
        await repo.settle("ap_1", ApprovalOutcome.DENIED, **stamp)

        _, update = collection.update_one.await_args.args
        assert update["$set"]["decided_at"].tzinfo is UTC


@pytest.mark.unit
class TestFinishAction:
    async def test_an_executing_action_takes_its_result_and_bumps_version(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        assert await repo.finish_action("ap_1", ActionResult.FAILED) is True

        flt, update = collection.update_one.await_args.args
        assert flt == {"approval_id": "ap_1", "action": "executing"}
        assert update == {"$set": {"action": "failed"}, "$inc": {"v": 1}}

    async def test_an_action_that_already_finished_is_a_quiet_false(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        collection.update_one = AsyncMock(return_value=MagicMock(modified_count=0))

        assert await repo.finish_action("ap_1", ActionResult.UNKNOWN) is False


@pytest.mark.unit
class TestClaims:
    async def test_claim_executing_moves_approved_to_executing_with_a_stamp(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        assert await repo.claim_executing("ap_1") is True

        flt, update = collection.update_one.await_args.args
        assert flt == {"approval_id": "ap_1", "outcome": "approved", "action": {"$type": "null"}}
        assert update["$set"]["action"] == "executing"
        assert update["$set"]["executing_started_at"].tzinfo is UTC
        assert update["$inc"] == {"v": 1}

    async def test_claim_executing_loser_gets_false(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        collection.update_one = AsyncMock(return_value=MagicMock(modified_count=0))

        assert await repo.claim_executing("ap_1") is False


@pytest.mark.unit
class TestReads:
    async def test_list_pending_for_user_reads_the_users_pending_rows_oldest_first(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = MagicMock()
        cursor.sort = MagicMock(return_value=cursor)
        cursor.to_list = AsyncMock(return_value=[_doc()])
        collection.find = MagicMock(return_value=cursor)

        docs = await repo.list_pending_for_user("u1")

        collection.find.assert_called_once_with({"user_id": "u1", "outcome": {"$type": "null"}})
        cursor.sort.assert_called_once_with("created_at", 1)
        cursor.to_list.assert_awaited_once_with(length=200)
        assert [d.approval_id for d in docs] == ["ap_1"]

    async def test_list_pending_for_tool_reads_every_users_pending_rows_of_that_tool(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = MagicMock()
        cursor.sort = MagicMock(return_value=cursor)
        cursor.to_list = AsyncMock(return_value=[_doc()])
        collection.find = MagicMock(return_value=cursor)

        docs = await repo.list_pending_for_tool("browser_task")

        collection.find.assert_called_once_with(
            {"tool_name": "browser_task", "outcome": {"$type": "null"}}
        )
        cursor.sort.assert_called_once_with("created_at", 1)
        cursor.to_list.assert_awaited_once_with(length=None)
        assert [d.approval_id for d in docs] == ["ap_1"]

    async def test_list_pending_for_owner_reads_only_that_owners_pending_rows_of_the_user(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = _find_returns(collection, [_doc()])

        docs = await repo.list_pending_for_owner("u1", "connected_app", "grant-1")

        collection.find.assert_called_once_with(
            {
                "owner_run_type": "connected_app",
                "owner_id": "grant-1",
                "user_id": "u1",
                "outcome": {"$type": "null"},
            }
        )
        cursor.sort.assert_called_once_with("created_at", 1)
        cursor.to_list.assert_awaited_once_with(length=None)
        assert [d.approval_id for d in docs] == ["ap_1"]

    async def test_find_live_queries_live_rows_newest_first(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = _find_returns(collection, [_doc(outcome="approved")])

        doc = await repo.find_live("fp", "c1")

        assert collection.find.call_args.args[0] == {
            "fingerprint": "fp",
            "conversation_id": "c1",
            **_LIVE,
        }
        cursor.sort.assert_called_once_with("created_at", -1)
        cursor.to_list.assert_awaited_once_with(length=50)
        assert doc is not None and doc.approval_id == "ap_1"

    async def test_find_live_skips_a_terminal_row_and_returns_none(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        _find_returns(collection, [_doc(outcome="withdrawn")])

        assert await repo.find_live("fp", "c1") is None

    async def test_get_by_approval_id_reads_one_row_or_none(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        found = await repo.get_by_approval_id("ap_1")
        collection.find_one = AsyncMock(return_value=None)
        missing = await repo.get_by_approval_id("ap_2")

        assert found is not None and found.approval_id == "ap_1"
        assert missing is None
        assert collection.find_one.await_args.args[0] == {"approval_id": "ap_2"}

    async def test_list_stalled_executing_scopes_to_the_conversation_oldest_first(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = _find_returns(collection, [_doc(outcome="approved", action="executing")])
        cutoff = datetime(2026, 1, 1, tzinfo=UTC)

        docs = await repo.list_stalled_executing(cutoff, conversation_id="c1")

        assert collection.find.call_args.args[0] == {
            "action": "executing",
            "executing_started_at": {"$lt": cutoff},
            "conversation_id": "c1",
        }
        cursor.sort.assert_called_once_with("executing_started_at", 1)
        cursor.to_list.assert_awaited_once_with(length=200)
        assert [d.action for d in docs] == [ActionResult.EXECUTING]

    async def test_list_stalled_executing_without_conversation_scans_all(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        _find_returns(collection, [])

        await repo.list_stalled_executing(datetime(2026, 1, 1, tzinfo=UTC))

        assert "conversation_id" not in collection.find.call_args.args[0]

    async def test_recent_tool_outcomes_reads_decided_rows_newest_first(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = _find_returns(collection, [_doc(outcome="approved")])
        expected_cutoff = datetime.now(UTC) - timedelta(days=7)

        docs = await repo.recent_tool_outcomes("u1", "T", limit=3, since_days=7)

        flt = collection.find.call_args.args[0]
        assert (flt["user_id"], flt["tool_name"]) == ("u1", "T")
        assert abs(flt["decided_at"]["$gte"] - expected_cutoff) < timedelta(seconds=5)
        cursor.sort.assert_called_once_with("decided_at", -1)
        cursor.to_list.assert_awaited_once_with(length=3)
        assert len(docs) == 1

    async def test_recent_tool_outcomes_defaults_to_ten_votes_over_thirty_days(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        cursor = _find_returns(collection, [])
        expected_cutoff = datetime.now(UTC) - timedelta(days=30)

        await repo.recent_tool_outcomes("u1", "T")

        cutoff = collection.find.call_args.args[0]["decided_at"]["$gte"]
        assert abs(cutoff - expected_cutoff) < timedelta(seconds=5)
        cursor.to_list.assert_awaited_once_with(length=10)

    async def test_find_latest_ended_queries_the_named_outcomes_newest_first(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        collection.find_one = AsyncMock(return_value=_doc(outcome="denied"))

        doc = await repo.find_latest_ended(
            "fp", "c1", [ApprovalOutcome.DENIED, ApprovalOutcome.EXPIRED]
        )

        flt = collection.find_one.await_args.args[0]
        assert flt == {
            "fingerprint": "fp",
            "conversation_id": "c1",
            "outcome": {"$in": ["denied", "expired"]},
        }
        assert collection.find_one.await_args.kwargs == {"sort": [("created_at", -1)]}
        assert doc is not None and doc.outcome == ApprovalOutcome.DENIED

    @pytest.mark.parametrize(
        ("outcome", "feedback", "action", "found"),
        [
            ("approved", "make it high priority", None, True),
            ("approved", None, None, False),
            ("approved", "make it high priority", "executed", False),
            ("denied", "not that one", None, False),
            (None, None, None, False),
        ],
    )
    async def test_find_amended_is_the_named_row_only_when_approved_with_a_change(
        self,
        repo: ApprovalLedgerRepository,
        collection: MagicMock,
        outcome: str | None,
        feedback: str | None,
        action: str | None,
        found: bool,
    ) -> None:
        collection.find_one = AsyncMock(
            return_value={**_doc(outcome=outcome, action=action), "feedback": feedback}
        )

        doc = await repo.find_amended("ap_before", "c1")

        flt = collection.find_one.await_args.args[0]
        assert flt == {"approval_id": "ap_before", "conversation_id": "c1"}
        assert (doc is not None) is found

    async def test_singleton_exists(self) -> None:
        assert isinstance(approval_ledger_repository, ApprovalLedgerRepository)

    async def test_list_by_owners_batches_one_query(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        """List views read one page, not one row per todo."""
        cursor = MagicMock()
        cursor.sort = MagicMock(return_value=cursor)
        cursor.to_list = AsyncMock(return_value=[_doc()])
        collection.find = MagicMock(return_value=cursor)

        since = datetime(2026, 1, 1, tzinfo=UTC)

        docs = await repo.list_by_owners("todo", ["todo-1", "todo-2"], created_since=since)

        flt = collection.find.call_args.args[0]
        assert flt == {
            "owner_run_type": "todo",
            "owner_id": {"$in": ["todo-1", "todo-2"]},
            "created_at": {"$gte": since},
        }
        cursor.sort.assert_called_once_with("created_at", 1)
        cursor.to_list.assert_awaited_once_with(length=200)
        assert len(docs) == 1

    async def test_list_by_owners_empty_means_no_query(
        self, repo: ApprovalLedgerRepository, collection: MagicMock
    ) -> None:
        since = datetime(2026, 1, 1, tzinfo=UTC)
        assert await repo.list_by_owners("todo", [], created_since=since) == []
        assert await repo.list_by_owners("", ["todo-1"], created_since=since) == []
        collection.find.assert_not_called()
