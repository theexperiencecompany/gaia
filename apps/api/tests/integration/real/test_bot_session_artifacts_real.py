"""A bot conversation recreated after its document is deleted must not re-send the session's old files.

The session keeps its conversation id and its artifacts/ dir when the document is
deleted from the web UI (or lost to a race). Recreating the document with an empty
registry would let the next finished work card every file on disk, which the reply
then sends — files from months ago, on an unrelated request.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.conversations import conversation_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from app.services import bot_service
from app.services.bot_service import BotService
from app.services.conversation.work_artifacts import reconcile_artifacts
from app.services.storage.sessions import artifacts as artifacts_module
from tests.factories import make_authenticated_user
from tests.helpers import delete_bot_sessions

pytestmark = pytest.mark.service

PLATFORM = "telegram"
PLATFORM_USER_ID = "tg-artifacts-1"
OID = ObjectId("6acc0dac0cc0a00000000201")


@pytest.fixture(autouse=True)
async def _user(mongo_db: AsyncIOMotorDatabase, pg_engine: AsyncEngine) -> AsyncIterator[None]:
    await user_repository.delete(str(OID))
    await delete_bot_sessions(PLATFORM_USER_ID)
    await mongo_db["conversations"].delete_many({"user_id": str(OID)})
    await mongo_db["conversation_entries"].delete_many({"user_id": str(OID)})
    await user_repository.create(UserDocument(id=str(OID), email="artifacts@gaia.local"))
    yield
    await user_repository.delete(str(OID))
    await delete_bot_sessions(PLATFORM_USER_ID)
    await mongo_db["conversations"].delete_many({"user_id": str(OID)})
    await mongo_db["conversation_entries"].delete_many({"user_id": str(OID)})


@pytest.fixture
def artifacts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point every session's artifacts/ at a temp dir."""
    (tmp_path / "artifacts").mkdir()

    def session_base(_user_id: str, _conversation_id: str) -> Path:
        return tmp_path

    monkeypatch.setattr(artifacts_module, "session_base", session_base)
    return tmp_path / "artifacts"


@pytest.mark.regression
async def test_a_recreated_bot_doc_does_not_resend_the_sessions_old_files(
    mongo_db: AsyncIOMotorDatabase, artifacts_dir: Path
) -> None:
    user = make_authenticated_user(user_id=str(OID))
    conversation_id = await BotService.get_or_create_session(PLATFORM, PLATFORM_USER_ID, None, user)
    (artifacts_dir / "old-report.csv").write_text("a,b")

    # The document goes away (deleted from the web UI, or lost to a race); the
    # session row and the file on disk survive.
    await mongo_db["conversations"].delete_many({"conversation_id": conversation_id})

    recreated = await BotService.get_or_create_session(PLATFORM, PLATFORM_USER_ID, None, user)

    assert recreated == conversation_id
    registry = await conversation_repository.list_artifacts(conversation_id, user_id=user.user_id)
    assert [entry["path"] for entry in registry] == ["old-report.csv"]
    assert await reconcile_artifacts(user.user_id, conversation_id, []) == ()


async def test_a_recreation_that_never_adopts_seeds_before_the_next_card(
    mongo_db: AsyncIOMotorDatabase,
    artifacts_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker dying between the recreation and the adoption must not card the old files."""
    user = make_authenticated_user(user_id=str(OID))
    conversation_id = await BotService.get_or_create_session(PLATFORM, PLATFORM_USER_ID, None, user)
    (artifacts_dir / "old-report.csv").write_text("a,b")
    await mongo_db["conversations"].delete_many({"conversation_id": conversation_id})

    def died(_user_id: str, _conversation_id: str) -> int:
        raise RuntimeError("worker stopped before adoption")

    monkeypatch.setattr(bot_service, "adopt_existing_artifacts", died)
    with pytest.raises(RuntimeError):
        await BotService.get_or_create_session(PLATFORM, PLATFORM_USER_ID, None, user)

    # The recreated doc owes its seed, so the next finished work seeds silently.
    assert await conversation_repository.artifacts_state(conversation_id, user_id=user.user_id) == (
        [],
        True,
    )
    assert await reconcile_artifacts(user.user_id, conversation_id, []) == ()
    entries, unseeded = await conversation_repository.artifacts_state(
        conversation_id, user_id=user.user_id
    )
    assert [entry["path"] for entry in entries] == ["old-report.csv"]
    assert unseeded is False
