"""Log a connect message in a chat conversation, which the conversation's bot delivers like any Notice."""

from app.models.conversation_log_models import Notice
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports

NOTICE_ORIGIN = "connector_connect"


async def log_notice(conversation_id: str, user_id: str, notice_id: str, text: str) -> int:
    """Log text as a Notice, once per notice_id, and return its seq."""
    accepted = await accept(
        runtime_ports(),
        conversation_id,
        user_id,
        Notice(id=notice_id, text=text, origin=NOTICE_ORIGIN),
    )
    return accepted.appended.logged.seq
