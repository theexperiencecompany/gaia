"""The repair script retires exactly the sessions whose account no longer belongs to the conversation's owner."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

from bson import ObjectId
import pytest

from app.db.mongodb.indexes import CONVERSATION_ID_UNIQUE_OPTIONS
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from app.scripts.retire_unlinked_bot_sessions import Verdict, _plan, _run
from tests.helpers import pg_advisory_lock

pytestmark = pytest.mark.service

HEALTHY_OID = ObjectId("6acc0dac0cc0a00000000201")
FOREIGN_OID = ObjectId("6acc0dac0cc0a00000000202")
SHARED_OID = ObjectId("6acc0dac0cc0a00000000203")
PREVIOUS_OID = ObjectId("6acc0dac0cc0a00000000204")
OWNERLESS_OID = ObjectId("6acc0dac0cc0a00000000205")
OIDS = (HEALTHY_OID, FOREIGN_OID, SHARED_OID, PREVIOUS_OID, OWNERLESS_OID)
PREVIOUS = str(PREVIOUS_OID)
BOT_SESSIONS_LOCK_ID = 743_002_001


async def _user(oid: ObjectId, telegram_id: str | None) -> None:
    await user_repository.create(UserDocument(id=str(oid), email=f"{oid}@gaia.local"))
    if telegram_id is not None:
        await user_repository.link_platform(
            str(oid), "telegram", {"id": telegram_id}, datetime.now(UTC)
        )


async def _session(platform_user_id: str, conversation_id: str) -> None:
    await bot_session_repository.claim_session(
        session_key=f"telegram:{platform_user_id}:{platform_user_id}",
        platform="telegram",
        platform_user_id=platform_user_id,
        channel_id=None,
        candidate_conversation_id=conversation_id,
        timestamp=datetime.now(UTC),
    )


def _conversation(user_id: str, conversation_id: str) -> dict[str, str]:
    return {"user_id": user_id, "conversation_id": conversation_id, "description": "Telegram Chat"}


async def _wipe(mongo_db) -> None:
    for oid in OIDS:
        await user_repository.delete(str(oid))
    for session in await bot_session_repository.list_sessions():
        await bot_session_repository.delete_by_session_key(session.session_key)
    await mongo_db["conversations"].delete_many({})


@pytest.fixture(autouse=True)
async def _seed(mongo_db, real_redis, postgres_url, pg_engine):
    # The repair reads every session, so the test holds the table alone.
    async with pg_advisory_lock(postgres_url, BOT_SESSIONS_LOCK_ID):
        await _wipe(mongo_db)
        # The repair runs over data from before ids were unique: a shared id is what it finds.
        index = CONVERSATION_ID_UNIQUE_OPTIONS["name"]
        if index in await mongo_db["conversations"].index_information():
            await mongo_db["conversations"].drop_index(index)
        await _user(HEALTHY_OID, "tg-healthy")
        await _user(FOREIGN_OID, "tg-foreign")
        await _user(SHARED_OID, "tg-shared")
        await _user(PREVIOUS_OID, None)
        await _user(OWNERLESS_OID, "tg-ownerless")
        await _session("tg-healthy", "c-healthy")
        await _session("tg-unlinked", "c-unlinked")
        await _session("tg-foreign", "c-foreign")
        await _session("tg-shared", "c-shared")
        await _session("tg-ownerless", "c-deleted")
        await mongo_db["conversations"].insert_many(
            [
                _conversation(str(HEALTHY_OID), "c-healthy"),
                _conversation(PREVIOUS, "c-unlinked"),
                _conversation(PREVIOUS, "c-foreign"),
                _conversation(PREVIOUS, "c-shared"),
                _conversation(str(SHARED_OID), "c-shared"),
            ]
        )
        yield
        await _wipe(mongo_db)


async def test_plan_judges_each_session():
    plan = {r.session.platform_user_id: r.verdict for r in await _plan(None)}

    assert plan == {
        "tg-unlinked": Verdict.UNLINKED,
        "tg-ownerless": Verdict.OWNERLESS,
        "tg-foreign": Verdict.FOREIGN,
        "tg-shared": Verdict.SHARED,
    }


async def test_dry_run_writes_nothing_and_apply_keeps_only_the_healthy_session(mongo_db):
    assert await _run(argparse.Namespace(apply=False, platform=None)) == 0
    assert len(await bot_session_repository.list_sessions()) == 5

    assert await _run(argparse.Namespace(apply=True, platform=None)) == 0

    left = [s.platform_user_id for s in await bot_session_repository.list_sessions()]
    assert left == ["tg-healthy"]
    # Conversations are never touched.
    assert await mongo_db["conversations"].count_documents({}) == 5
