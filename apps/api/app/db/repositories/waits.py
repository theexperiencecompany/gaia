"""Repository for the waits collection: who to pick back up once the user does what GAIA asked.

Keyed by (user_id, condition, subject_id, waiter, waiter_id) under a unique index. A wait is
live for its condition's WAIT_TTL from the latest ask; a TTL index on created_at removes it
once the longest of those has passed.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

from pymongo.errors import DuplicateKeyError

from app.constants.waits import (
    ASK_CLAIM_LEASE,
    RESUME_WAITER_LEASE,
    WAIT_TTL,
    AskAnnouncement,
    WaitCondition,
    WaiterKind,
)
from app.db.repositories.base import UserScopedRepository
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate


class WaitsRepository(UserScopedRepository[WaitDocument, WaitUpdate]):
    collection_name = "waits"
    document_model = WaitDocument
    update_model = WaitUpdate
    uses_object_id = True

    async def keep(self, key: WaitKey, update: WaitUpdate) -> WaitDocument | None:
        """Keep the waiter on the condition; a repeat ask restarts its time to live.

        Two first asks can both miss and insert; the unique index rejects the loser,
        and its retry overwrites the winner.
        """
        write = {
            "$set": {**update.model_dump(exclude_unset=True), "created_at": datetime.now(UTC)},
            # A fresh ask outlives the resume holding the old one: that job's settle won't match.
            "$unset": _LEASE_CLEARED,
        }
        try:
            return await self._apply_raw_update(key.model_dump(), write, upsert=True)
        except DuplicateKeyError:
            return await self._apply_raw_update(key.model_dump(), write, upsert=True)

    async def find_met(
        self, user_id: str, condition: WaitCondition, subject_id: str
    ) -> list[WaitDocument]:
        """Return the live waits on the subject without taking them; claim() hands each one out."""
        return await self._find(
            {
                "user_id": user_id,
                "condition": condition.value,
                "subject_id": subject_id,
                **_live(condition),
            }
        )

    async def find_waiting(
        self, user_id: str, condition: WaitCondition, waiter: WaiterKind, waiter_id: str
    ) -> list[WaitDocument]:
        """Return the waiter's live waits on the condition, newest ask first."""
        return await self._find(
            {
                "user_id": user_id,
                "condition": condition.value,
                "waiter": waiter.value,
                "waiter_id": waiter_id,
                **_live(condition),
            },
            sort=[("created_at", -1)],
        )

    async def find_open(
        self,
        user_id: str,
        condition: WaitCondition,
        *,
        waiter: WaiterKind | None = None,
        reply_to: str | None = None,
    ) -> list[WaitDocument]:
        """Return the user's live waits on the condition, of one kind of waiter or sent to one chat when given, oldest first."""
        narrowed = {
            key: value
            for key, value in (("waiter", waiter and waiter.value), ("reply_to", reply_to))
            if value is not None
        }
        return await self._find(
            {"user_id": user_id, "condition": condition.value, **narrowed, **_live(condition)},
            sort=[("created_at", 1)],
        )

    async def address(self, wait_id: str, *, reply_to: str) -> None:
        """Record the bot chat a question was sent to, where a reply answers it."""
        await self._raw_collection().update_one(
            self._identity_filter(wait_id), {"$set": {"reply_to": reply_to}}
        )

    async def queue_announcement(self, wait: WaitDocument) -> bool:
        """Queue a question to be told to the user; False when it was queued or told already."""
        queued = await self._apply_raw_update(
            {
                **self._identity_filter(wait.id),
                "user_id": wait.user_id,
                "announcement": None,
            },
            {"$set": {"announcement": AskAnnouncement.PENDING.value}},
        )
        return queued is not None

    async def claim_announcements(self, user_id: str, batch_id: str) -> list[WaitDocument]:
        """Take every live ask queued for the user, oldest first, for the batch to tell.

        One document at a time, each by its own atomic write: an ask queued while the rest
        are taken stays queued for the next batch. A claim past ASK_CLAIM_LEASE is up for
        taking again, so a batch that died holding asks loses none.
        """
        claimed: list[WaitDocument] = []
        while (
            wait := await self._apply_raw_update(
                {
                    "user_id": user_id,
                    "_id": {"$nin": [self._id_value(wait.id) for wait in claimed]},
                    "$and": [
                        {"$or": _live_by_condition()},
                        {
                            "$or": [
                                {"announcement": AskAnnouncement.PENDING.value},
                                # A job ARQ reran after a restart takes back what it held.
                                {
                                    "announcement": AskAnnouncement.CLAIMED.value,
                                    "announcement_claimed_by": batch_id,
                                },
                                {
                                    "announcement": AskAnnouncement.CLAIMED.value,
                                    "announcement_claimed_at": {
                                        "$lt": datetime.now(UTC) - ASK_CLAIM_LEASE
                                    },
                                },
                            ]
                        },
                    ],
                },
                {
                    "$set": {
                        "announcement": AskAnnouncement.CLAIMED.value,
                        "announcement_claimed_by": batch_id,
                        "announcement_claimed_at": datetime.now(UTC),
                    }
                },
            )
        ) is not None:
            claimed.append(wait)
        return sorted(claimed, key=lambda wait: wait.created_at)

    async def mark_announced(self, wait_ids: Sequence[str]) -> None:
        """Record that the user was told these asks, or that the brief carries them."""
        await self._raw_collection().update_many(
            {"_id": {"$in": [self._id_value(wait_id) for wait_id in wait_ids]}},
            {"$set": {"announcement": AskAnnouncement.SENT.value}},
        )

    async def release_announcements(self, wait_ids: Sequence[str]) -> None:
        """Queue claimed asks again after the batch that took them failed to tell the user."""
        await self._raw_collection().update_many(
            {"_id": {"$in": [self._id_value(wait_id) for wait_id in wait_ids]}},
            {"$set": {"announcement": AskAnnouncement.PENDING.value}},
        )

    async def claim(self, wait_id: str, *, user_id: str, job_id: str) -> WaitDocument | None:
        """Lease the live wait to the job; None when another job holds it or it expired.

        The wait stays on file until settle(), so a worker that dies mid-resume loses nothing:
        ARQ reruns the same job id, which takes the lease again. A lease past
        RESUME_WAITER_LEASE goes to whichever job asks next.
        """
        now = datetime.now(UTC)
        return await self._apply_raw_update(
            {
                **self._identity_filter(wait_id),
                "user_id": user_id,
                "$and": [
                    {"$or": _live_by_condition()},
                    {
                        "$or": [
                            {"claimed_by": None},
                            {"claimed_by": job_id},
                            {"claimed_at": {"$lt": now - RESUME_WAITER_LEASE}},
                        ]
                    },
                ],
            },
            {"$set": {"claimed_by": job_id, "claimed_at": now}},
        )

    async def take(self, wait: WaitDocument) -> WaitDocument | None:
        """Remove this ask of the wait while live and return it; None when another taker, its expiry or a newer ask came first."""
        raw = await self._raw_collection().find_one_and_delete(
            {
                **self._identity_filter(wait.id),
                "user_id": wait.user_id,
                # A repeat ask refreshes created_at; taking the older one must leave it.
                "created_at": wait.created_at,
                "$or": _live_by_condition(),
            }
        )
        return None if raw is None else self._to_model(raw)

    async def settle(self, wait_id: str, *, job_id: str) -> None:
        """Drop the wait the job resumed; a newer ask on the same waiter cleared the lease and stays."""
        await self._raw_collection().delete_one(
            {**self._identity_filter(wait_id), "claimed_by": job_id}
        )

    async def release(self, wait_id: str, *, job_id: str) -> None:
        """Give up the job's lease, so the next report of the condition can resume the waiter."""
        await self._raw_collection().update_one(
            {**self._identity_filter(wait_id), "claimed_by": job_id},
            {"$unset": _LEASE_CLEARED},
        )

    async def drop_subject(self, user_id: str, condition: WaitCondition, subject_id: str) -> None:
        """Remove every wait on the subject, live or not: what it waited on is gone."""
        await self._raw_collection().delete_many(
            {"user_id": user_id, "condition": condition.value, "subject_id": subject_id}
        )


_LEASE_CLEARED: dict[str, object] = {"claimed_by": "", "claimed_at": ""}


def _live(condition: WaitCondition) -> dict[str, object]:
    # Read here, not left to the TTL index: the index keeps a wait past its condition's
    # life, and its monitor sweeps only about once a minute.
    return {"created_at": {"$gte": datetime.now(UTC) - WAIT_TTL[condition]}}


def _live_by_condition() -> list[dict[str, object]]:
    return [{"condition": condition.value, **_live(condition)} for condition in WaitCondition]


wait_repository = WaitsRepository()
