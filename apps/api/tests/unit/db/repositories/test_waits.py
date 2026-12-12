"""Hermetic unit tests for WaitsRepository: the exact writes and filters it hands the driver.

The real-Mongo proof lives in tests/contracts/test_waits_repository.py. The driver is mocked at
app.db.repositories.base.get_async_collection, the seam every read and write goes through.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
from pymongo.errors import DuplicateKeyError
import pytest
import time_machine

from app.constants.waits import ASK_CLAIM_LEASE, QUESTION_TTL, WaitCondition, WaiterKind
from app.db.repositories.waits import WaitsRepository
from app.models.wait_models import WaitKey, WaitUpdate

USER = "6812f0b3c9a14e2b7d5a91cc"
JOB = "job-1"
WAIT_ID = "6812f0b3c9a14e2b7d5a91ff"
NOW = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
OLDEST_LIVE = NOW - timedelta(days=7)
LEASE_CLEARED = {"claimed_by": "", "claimed_at": ""}
KEY = WaitKey(
    user_id=USER,
    condition=WaitCondition.INTEGRATION_CONNECTED,
    subject_id="gmail",
    waiter=WaiterKind.CHAT,
    waiter_id="conv-1",
)
KEY_FILTER = {
    "user_id": USER,
    "condition": "integration_connected",
    "subject_id": "gmail",
    "waiter": "chat",
    "waiter_id": "conv-1",
}


def _raw() -> dict[str, object]:
    return {
        "_id": ObjectId(WAIT_ID),
        **KEY_FILTER,
        "subject_name": "Gmail",
        "stream_id": "stream-1",
        "created_at": NOW,
    }


@pytest.fixture
def collection() -> Iterator[MagicMock]:
    mock = MagicMock()
    mock.find_one_and_update = AsyncMock(return_value=_raw())
    mock.delete_one = AsyncMock()
    mock.update_one = AsyncMock()
    cursor = MagicMock()
    cursor.to_list = AsyncMock(return_value=[_raw()])
    cursor.sort = MagicMock(return_value=cursor)
    mock.find = MagicMock(return_value=cursor)
    with (
        time_machine.travel(NOW, tick=False),
        patch("app.db.repositories.base.get_async_collection", return_value=mock),
    ):
        yield mock


class TestKeep:
    async def test_an_ask_upserts_the_waiter_with_its_run_and_a_fresh_seven_days(
        self, collection: MagicMock
    ) -> None:
        await WaitsRepository().keep(KEY, WaitUpdate(subject_name="Gmail", stream_id="stream-1"))

        collection.find_one_and_update.assert_awaited_once_with(
            KEY_FILTER,
            {
                "$set": {"subject_name": "Gmail", "stream_id": "stream-1", "created_at": NOW},
                "$unset": LEASE_CLEARED,
            },
            array_filters=None,
            return_document=True,
            upsert=True,
        )

    async def test_the_loser_of_two_first_asks_retries_onto_the_winner(
        self, collection: MagicMock
    ) -> None:
        collection.find_one_and_update.side_effect = [DuplicateKeyError("dup"), _raw()]

        await WaitsRepository().keep(KEY, WaitUpdate(subject_name="Gmail", stream_id=None))

        assert collection.find_one_and_update.await_count == 2
        retry = collection.find_one_and_update.await_args_list[1]
        assert retry.args[0] == KEY_FILTER
        assert retry.kwargs["upsert"] is True


class TestFindMet:
    async def test_reads_only_live_waits_on_the_subject(self, collection: MagicMock) -> None:
        waits = await WaitsRepository().find_met(USER, WaitCondition.INTEGRATION_CONNECTED, "gmail")

        collection.find.assert_called_once_with(
            {
                "user_id": USER,
                "condition": "integration_connected",
                "subject_id": "gmail",
                "created_at": {"$gte": OLDEST_LIVE},
            }
        )
        assert [w.id for w in waits] == [WAIT_ID]


class TestFindQuestions:
    async def test_a_waiters_questions_are_read_newest_first(self, collection: MagicMock) -> None:
        await WaitsRepository().find_waiting(
            USER, WaitCondition.QUESTION_ANSWERED, WaiterKind.TODO, "todo-1"
        )

        collection.find.assert_called_once_with(
            {
                "user_id": USER,
                "condition": "question_answered",
                "waiter": "todo",
                "waiter_id": "todo-1",
                "created_at": {"$gte": NOW - QUESTION_TTL},
            }
        )
        collection.find.return_value.sort.assert_called_once_with([("created_at", -1)])

    async def test_open_questions_are_read_oldest_first_narrowed_only_when_asked(
        self, collection: MagicMock
    ) -> None:
        repo = WaitsRepository()
        await repo.find_open(USER, WaitCondition.QUESTION_ANSWERED)
        await repo.find_open(
            USER, WaitCondition.QUESTION_ANSWERED, waiter=WaiterKind.TODO, reply_to="telegram:u"
        )

        live = {"created_at": {"$gte": NOW - QUESTION_TTL}}
        everything, narrowed = (c.args[0] for c in collection.find.call_args_list)
        assert everything == {"user_id": USER, "condition": "question_answered", **live}
        assert narrowed == {
            "user_id": USER,
            "condition": "question_answered",
            "waiter": "todo",
            "reply_to": "telegram:u",
            **live,
        }
        assert [c.args for c in collection.find.return_value.sort.call_args_list] == [
            ([("created_at", 1)],)
        ] * 2

    async def test_a_question_is_addressed_to_the_chat_it_was_sent_to(
        self, collection: MagicMock
    ) -> None:
        await WaitsRepository().address(WAIT_ID, reply_to="telegram:u")

        collection.update_one.assert_awaited_once_with(
            {"_id": ObjectId(WAIT_ID)}, {"$set": {"reply_to": "telegram:u"}}
        )

    async def test_a_queued_ask_is_claimed_for_the_batch_by_one_atomic_write_each(
        self, collection: MagicMock
    ) -> None:
        collection.find_one_and_update = AsyncMock(side_effect=[_raw(), None])

        taken = await WaitsRepository().claim_announcements(USER, "batch-1")

        assert [w.id for w in taken] == [WAIT_ID]
        [(filter_, update), _end] = (c.args for c in collection.find_one_and_update.await_args_list)
        assert filter_["user_id"] == USER
        assert filter_["_id"] == {"$nin": []}
        pending, rerun, lapsed = filter_["$and"][1]["$or"]
        assert pending == {"announcement": "pending"}
        assert rerun == {"announcement": "claimed", "announcement_claimed_by": "batch-1"}
        assert lapsed["announcement"] == "claimed"
        assert lapsed["announcement_claimed_at"]["$lt"] == NOW - ASK_CLAIM_LEASE
        assert update["$set"]["announcement"] == "claimed"
        assert update["$set"]["announcement_claimed_by"] == "batch-1"
        assert update["$set"]["announcement_claimed_at"] == NOW

    async def test_a_claim_never_takes_the_same_ask_twice_in_one_batch(
        self, collection: MagicMock
    ) -> None:
        """Its own claim matches the rerun clause, so each take must exclude what was taken."""
        collection.find_one_and_update = AsyncMock(side_effect=[_raw(), None])

        await WaitsRepository().claim_announcements(USER, "batch-1")

        _first, second = (c.args[0] for c in collection.find_one_and_update.await_args_list)
        assert second["_id"] == {"$nin": [ObjectId(WAIT_ID)]}

    async def test_asks_the_user_was_told_are_marked_sent(self, collection: MagicMock) -> None:
        collection.update_many = AsyncMock()

        await WaitsRepository().mark_announced([WAIT_ID])

        collection.update_many.assert_awaited_once_with(
            {"_id": {"$in": [ObjectId(WAIT_ID)]}}, {"$set": {"announcement": "sent"}}
        )

    async def test_asks_a_failed_batch_took_are_queued_again(self, collection: MagicMock) -> None:
        collection.update_many = AsyncMock()

        await WaitsRepository().release_announcements([WAIT_ID])

        collection.update_many.assert_awaited_once_with(
            {"_id": {"$in": [ObjectId(WAIT_ID)]}}, {"$set": {"announcement": "pending"}}
        )


class TestClaim:
    async def test_leases_the_users_live_wait_to_the_job(self, collection: MagicMock) -> None:
        wait = await WaitsRepository().claim(WAIT_ID, user_id=USER, job_id=JOB)

        collection.find_one_and_update.assert_awaited_once_with(
            {
                "_id": ObjectId(WAIT_ID),
                "user_id": USER,
                "$and": [
                    # Each condition lives its own time: a question three days, an ask to act seven.
                    {
                        "$or": [
                            {
                                "condition": "integration_connected",
                                "created_at": {"$gte": OLDEST_LIVE},
                            },
                            {
                                "condition": "workflow_trigger_configured",
                                "created_at": {"$gte": OLDEST_LIVE},
                            },
                            {
                                "condition": "question_answered",
                                "created_at": {"$gte": NOW - timedelta(days=3)},
                            },
                        ]
                    },
                    {
                        "$or": [
                            {"claimed_by": None},
                            {"claimed_by": JOB},
                            {"claimed_at": {"$lt": NOW - timedelta(hours=1)}},
                        ]
                    },
                ],
            },
            {"$set": {"claimed_by": JOB, "claimed_at": NOW}},
            array_filters=None,
            return_document=True,
            upsert=False,
        )
        assert wait is not None
        assert (wait.id, wait.waiter_id) == (WAIT_ID, "conv-1")

    async def test_a_wait_another_job_holds_claims_nothing(self, collection: MagicMock) -> None:
        collection.find_one_and_update.return_value = None

        assert await WaitsRepository().claim(WAIT_ID, user_id=USER, job_id=JOB) is None


class TestSettleAndRelease:
    async def test_settling_drops_only_the_wait_the_job_still_holds(
        self, collection: MagicMock
    ) -> None:
        await WaitsRepository().settle(WAIT_ID, job_id=JOB)

        collection.delete_one.assert_awaited_once_with(
            {"_id": ObjectId(WAIT_ID), "claimed_by": JOB}
        )

    async def test_releasing_clears_only_the_jobs_own_lease(self, collection: MagicMock) -> None:
        await WaitsRepository().release(WAIT_ID, job_id=JOB)

        collection.update_one.assert_awaited_once_with(
            {"_id": ObjectId(WAIT_ID), "claimed_by": JOB}, {"$unset": LEASE_CLEARED}
        )
