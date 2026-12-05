"""The repair script retires exactly the sessions whose account no longer belongs to the conversation's owner."""

from __future__ import annotations

import argparse
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from bson import ObjectId
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from app.scripts.retire_unlinked_bot_sessions import Verdict, _plan, _run
from tests.helpers import ensure_postgres_conversation, pg_advisory_lock

pytestmark = pytest.mark.service

HEALTHY_OID = ObjectId("6acc0dac0cc0a00000000201")
FOREIGN_OID = ObjectId("6acc0dac0cc0a00000000202")
PREVIOUS_OID = ObjectId("6acc0dac0cc0a00000000204")
RESTARTING_OID = ObjectId("6acc0dac0cc0a00000000205")
OIDS = (HEALTHY_OID, FOREIGN_OID, PREVIOUS_OID, RESTARTING_OID)
PREVIOUS = str(PREVIOUS_OID)
BOT_SESSIONS_LOCK_ID = 743_002_001


async def _user(oid: ObjectId, telegram_id: str | None) -> None:
    await user_repository.create(UserDocument(id=str(oid), email=f"{oid}@gaia.local"))
    if telegram_id is not None:
        await user_repository.link_platform(
            str(oid), "telegram", {"id": telegram_id}, datetime.now(UTC)
        )


async def _session(
    engine: AsyncEngine, platform_user_id: str, conversation_id: str, owner: str
) -> None:
    # The session's key to its conversation is checked at commit, so the conversation goes first.
    await ensure_postgres_conversation(engine, conversation_id, owner)
    await bot_session_repository.claim_session(
        session_key=f"telegram:{platform_user_id}:{platform_user_id}",
        platform="telegram",
        platform_user_id=platform_user_id,
        channel_id=None,
        candidate_conversation_id=conversation_id,
        timestamp=datetime.now(UTC),
    )


async def _wipe() -> None:
    # Deleting a user takes its conversations; their sessions outlive them.
    for oid in OIDS:
        await user_repository.delete(str(oid))
    for session in await bot_session_repository.list_sessions():
        await bot_session_repository.delete_by_session_key(session.session_key)


@pytest.fixture(autouse=True)
async def _seed(
    pg_engine: AsyncEngine, real_redis: object, postgres_url: str
) -> AsyncIterator[None]:
    # The repair reads every session, so the test holds the table alone.
    async with pg_advisory_lock(postgres_url, BOT_SESSIONS_LOCK_ID):
        await _wipe()
        await _user(HEALTHY_OID, "tg-healthy")
        await _user(FOREIGN_OID, "tg-foreign")
        await _user(PREVIOUS_OID, None)
        await _user(RESTARTING_OID, "tg-restarting")
        await _session(pg_engine, "tg-healthy", "c-healthy", str(HEALTHY_OID))
        await _session(pg_engine, "tg-unlinked", "c-unlinked", PREVIOUS)
        await _session(pg_engine, "tg-foreign", "c-foreign", PREVIOUS)
        # Its chat was deleted: the session stays, and its next message starts a fresh one.
        await _session(pg_engine, "tg-restarting", "c-deleted", str(RESTARTING_OID))
        assert await conversation_repository.delete("c-deleted", user_id=str(RESTARTING_OID))
        yield
        await _wipe()


async def test_plan_judges_each_session() -> None:
    plan = {r.session.platform_user_id: r.verdict for r in await _plan(None)}

    assert plan == {"tg-unlinked": Verdict.UNLINKED, "tg-foreign": Verdict.FOREIGN}


async def test_dry_run_writes_nothing_and_apply_keeps_only_the_healthy_sessions() -> None:
    assert await _run(argparse.Namespace(apply=False, platform=None)) == 0
    assert len(await bot_session_repository.list_sessions()) == 4

    assert await _run(argparse.Namespace(apply=True, platform=None)) == 0

    left = sorted(s.platform_user_id for s in await bot_session_repository.list_sessions())
    assert left == ["tg-healthy", "tg-restarting"]
    # Conversations are never touched.
    kept = await conversation_repository.owners_of(["c-healthy", "c-unlinked", "c-foreign"])
    assert sorted(kept) == ["c-foreign", "c-healthy", "c-unlinked"]
