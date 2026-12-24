"""Write the review chats' messages through the API's own conversation log.

Only the runtime writes messages, so seed.mjs runs this inside the API environment:
uv run --group backend python seed_messages.py <user_id> <seeded_at_iso> < chats.json
The input is a list of {conversation_id, messages: [{type, text, id, tool_data?, follow_up_actions?}]}.
"""

import asyncio
from datetime import datetime, timedelta
from itertools import count
import json
import sys
from typing import Any

from app.constants.chat import ConversationSource
from app.db.postgresql import run_with_postgres
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import Notice, UserMessage
from app.services.conversation.log_store import ConversationLogStore

ORIGIN = "visual-review"


def entry(message: dict[str, Any]) -> UserMessage | Notice:
    """Build the log entry one seeded message is."""
    if message["type"] == "user":
        # Imported, so GAIA does not start answering the review's own questions.
        return UserMessage(
            id=message["id"], text=message["text"], surface=ConversationSource.WEB, imported=True
        )
    return Notice.model_validate(
        {
            "id": message["id"],
            "text": message["text"],
            "origin": ORIGIN,
            "tool_data": message.get("tool_data", []),
            "follow_up_actions": message.get("follow_up_actions", []),
        }
    )


async def seed(user_id: str, seeded_at: datetime, chats: list[dict[str, Any]]) -> None:
    """Append every chat's messages in order, a minute apart, the last of them before the seed."""
    minutes = count(-1 - sum(len(chat["messages"]) for chat in chats))
    store = ConversationLogStore(
        conversation_log_repository, lambda: seeded_at + timedelta(minutes=next(minutes))
    )
    for chat in chats:
        for message in chat["messages"]:
            await store.append(chat["conversation_id"], user_id, entry(message))
    print(f"seeded {sum(len(chat['messages']) for chat in chats)} messages in {len(chats)} chats")


if __name__ == "__main__":
    asyncio.run(
        run_with_postgres(
            seed(sys.argv[1], datetime.fromisoformat(sys.argv[2]), json.load(sys.stdin))
        )
    )
