"""A tool output holding a NUL is stored with the replacement character, not refused.

Regression for the cutover rehearsal on production data: 18 entries' tool outputs carried a
NUL, which Postgres refuses in JSONB, so appending such a reply failed. Real seam: Postgres.
"""

from datetime import UTC, datetime
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.chat import TOOL_CALLS_CARD
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import ConversationRepository
from app.models.conversation_log_models import Reply
from app.models.conversation_models import ConversationDocument
from app.services.conversation.log_store import ConversationLogStore
from shared.py.conversation_wire import ToolDataEntry
from shared.py.ids import new_object_id


async def test_a_reply_whose_tool_output_holds_a_nul_is_stored(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    doc = ConversationDocument.model_validate(
        {
            "user_id": await make_user(new_object_id()),
            "conversation_id": f"c-{uuid.uuid4().hex}",
            "source": "web",
            "createdAt": datetime.now(UTC).isoformat(),
        }
    )
    await ConversationRepository().create(doc)
    card: ToolDataEntry = {
        "tool_name": TOOL_CALLS_CARD,
        "data": [{"tool_name": "read_file", "tool_call_id": "tc-1", "output": "PK\x00\x03 zip"}],
    }
    reply_id = f"r-{uuid.uuid4().hex}"

    await ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC)).append(
        doc.conversation_id,
        doc.user_id,
        Reply(
            id=f"o-{reply_id}", reply_id=reply_id, attempt_id="a1", text="done", tool_data=(card,)
        ),
    )

    async with pg_engine.connect() as connection:
        stored = (
            await connection.execute(
                text(
                    "SELECT tool_data -> 0 -> 'data' -> 0 ->> 'output' FROM conversation_entries"
                    " WHERE conversation_id = :c AND kind = 'reply'"
                ),
                {"c": doc.conversation_id},
            )
        ).scalar_one()
    assert stored == "PK�\x03 zip"
